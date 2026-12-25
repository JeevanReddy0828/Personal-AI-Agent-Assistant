from __future__ import annotations

import csv
import heapq
import math
import mimetypes
import os
import re
import shutil
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.terms import collapse_acronyms
from laptop_agent.terms import sentences as prose_sentences
from laptop_agent.tools.base import ToolResult

NL = chr(10)

# One reading of a table and of its cells, shared by `analyze spreadsheet` and `forecast`. Two
# copies had drifted apart: one summed "1,5" as fifteen while the other refused it, and only
# one kept an Excel byte-order mark out of the first column's name.
_NO_SYMBOLS = str.maketrans("", "", "$€£¥ ")
# A comma only as a thousands separator: "1,234.5" is a number, "1,5" is a question.
_THOUSANDS = re.compile(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?")


def parse_number(cell: str) -> float | None:
    """A cell as a finite number, or None. Currency symbols, spaces and a trailing % are
    dropped; a comma counts only as a thousands separator."""
    text = cell.strip().translate(_NO_SYMBOLS).removesuffix("%")
    if "," in text:
        if not _THOUSANDS.fullmatch(text):
            return None
        text = text.replace(",", "")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def read_rows(path: Path, max_rows: int) -> list[list[str]]:
    """The header and up to `max_rows` rows of a CSV or TSV. utf-8-sig: a file saved by Excel
    starts with a byte-order mark, which would otherwise become part of the first column's
    name and stop it from matching."""
    with Path(path).open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t" if Path(path).suffix.lower() == ".tsv" else ",")
        return [row for _, row in zip(range(max_rows + 1), reader, strict=False)]


# `read file` shows what it read: the tool's message used to name the file and nothing else.
PREVIEW_LINES, PREVIEW_CHARS = 60, 3000
_FENCE_LANGUAGE = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".json": "json",
    ".md": "markdown",
    ".html": "html",
    ".css": "css",
    ".sh": "bash",
    ".ps1": "powershell",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
    ".xml": "xml",
    ".ini": "ini",
}


def _preview(text: str, suffix: str) -> str:
    """The start of a file as a fenced block. The fence is longer than any run of backticks in
    the text, so a README's own code blocks cannot close it early."""
    if not text.strip():
        return "_The file is empty._"
    lines = text.splitlines()
    head = NL.join(lines[:PREVIEW_LINES])
    shown = head[:PREVIEW_CHARS]
    fence = "`" * max(3, max((len(run) for run in re.findall(r"`+", shown)), default=0) + 1)
    rest = len(lines) - len(shown.splitlines())
    if rest > 0:
        tail = f"{NL}{NL}_{rest} more line(s) not shown._"
    else:  # one long line cut short leaves no further lines to count (Codex's review)
        tail = f"{NL}{NL}_Cut at {PREVIEW_CHARS} characters._" if len(head) > PREVIEW_CHARS else ""
    return f"{fence}{_FENCE_LANGUAGE.get(suffix.lower(), '')}{NL}{shown}{NL}{fence}{tail}"


TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".tex",
    ".csv",
    ".tsv",
    ".json",
    ".yaml",
    ".yml",
    ".py",
    ".js",
    ".ts",
    ".html",
    ".css",
}

CONVERT_TARGET_EXTENSIONS = {".txt", ".md", ".markdown"}

# Files that hold credentials, never read by any tool here, for the user's own request too: what is
# read goes into the conversation the hosted model sees, and a run told by a page to `read file` a key
# asked nothing (security review). Judged on the resolved path, in lower case for Windows.
_SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker"}
_SECRET_NAMES = {".netrc", "_netrc", ".git-credentials", ".npmrc", ".pypirc", ".pgpass"}
_SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".ppk", ".jks", ".keystore", ".kdbx"}
_SECRET_NAME = re.compile(
    r"\.env(?:\.(?!(?:example|sample|template)$)[^.]+)*|id_(?:rsa|dsa|ecdsa|ed25519)(?:\..+)?"
    r"|(?:credentials|client_secret)[^/\\]*\.json"
)
# The browsers' profile folders: passwords, cookies and tokens, whatever the file is called.
_BROWSER_PROFILES = (("chrome", "user data"), ("chromium", "user data"), ("edge", "user data"))
_BROWSER_PROFILES += (("bravesoftware", "user data"), ("firefox", "profiles"))
# The app's own stores of password hashes, sessions and tokens, and its window's browser profile.
_APP_SECRET_STORES = {"accounts.json", "sessions.json", "email_tokens.json", "jobright_session.json", "webview"}


def _app_data_dir() -> Path:
    """Where `config.load_config` keeps the app's data, read the same way at each check."""
    return Path(os.environ.get("LAPTOP_AGENT_DATA_DIR", ".agent_data")).resolve()


def looks_like_credential(target: Path) -> bool:
    """Whether a resolved path is a credential file this module refuses to read."""
    parts = [part.lower() for part in target.parts]
    name = parts[-1] if parts else ""
    if _SECRET_DIRS.intersection(parts[:-1]) or name in _SECRET_NAMES or target.suffix.lower() in _SECRET_SUFFIXES:
        return True
    if _SECRET_NAME.fullmatch(name):
        return True
    for vendor, folder in _BROWSER_PROFILES:
        if vendor in parts and folder in parts[parts.index(vendor) + 1 : -1]:
            return True
    try:
        inside = target.relative_to(_app_data_dir())
    except ValueError:
        return False
    return bool(inside.parts) and inside.parts[0].lower() in _APP_SECRET_STORES


def _credential_refusal(target: Path) -> ToolResult:
    return ToolResult.failure(
        f"{target.name} looks like a credential (a key, token, password or session store), so I don't read it. "
        "Open it yourself if you need what is in it.",
        path=str(target),
        reason="credential",
    )


CATEGORY_BY_EXTENSION = {
    "documents": {".pdf", ".docx", ".doc", ".txt", ".md", ".markdown", ".tex", ".rtf", ".odt"},
    "spreadsheets": {".csv", ".tsv", ".xlsx", ".xls", ".ods"},
    "images": {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg", ".webp", ".tiff", ".heic"},
    "audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"},
    "video": {".mp4", ".mkv", ".mov", ".avi", ".webm"},
    "archives": {".zip", ".tar", ".gz", ".tgz", ".7z", ".rar"},
    "code": {".py", ".js", ".ts", ".html", ".css", ".json", ".yaml", ".yml", ".sh", ".ps1", ".java", ".c", ".cpp"},
}

STOPWORDS = {
    "the",
    "and",
    "for",
    "are",
    "but",
    "not",
    "you",
    "all",
    "any",
    "can",
    "had",
    "her",
    "was",
    "one",
    "our",
    "out",
    "day",
    "get",
    "has",
    "him",
    "his",
    "how",
    "man",
    "new",
    "now",
    "old",
    "see",
    "two",
    "way",
    "who",
    "boy",
    "did",
    "its",
    "let",
    "put",
    "say",
    "she",
    "too",
    "use",
    "that",
    "this",
    "with",
    "have",
    "from",
    "they",
    "will",
    "would",
    "there",
    "their",
    "what",
    "about",
    "which",
    "when",
    "make",
    "like",
    "time",
    "just",
    "into",
    "than",
    "them",
    "then",
    "your",
    "some",
    "could",
    "other",
    "been",
    "were",
    "also",
    "more",
    "very",
    "such",
    "only",
    "over",
    "most",
    "after",
    "where",
    "these",
    "those",
    "being",
    "while",
    "should",
    "shall",
}


@dataclass(frozen=True)
class FileSummary:
    path: str
    size_bytes: int
    mime_type: str


# Counting a tree is cheap; counting an unbounded one is not. Past this many entries the
# scan reports that it stopped rather than pretending the number is the total.
_SCAN_WALK_CEILING = 50_000


def _readable_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} GB"


def _describe_matches(matches: list[dict[str, object]], query: str, base: Path, capped: bool = False) -> str:
    """Show what was found. "Found 50 matches." left the matches in `data`, where the
    chat page never renders them - the user saw a number and nothing else."""
    if not matches:
        return f"No matches for {query!r} under {base}."
    shown = matches[:12]
    lines = [f"**{len(matches)}{'+' if capped else ''} match(es) for `{query}`**", ""]
    for entry in shown:
        try:
            where = Path(str(entry["path"])).relative_to(base)
        except (ValueError, TypeError):
            where = Path(str(entry.get("path", ""))).name
        lines.append(f"- `{where}:{entry.get('line')}` — {str(entry.get('text', '')).strip()[:120]}")
    if len(matches) > len(shown):
        lines.append(f"- …and {len(matches) - len(shown)} more")
    return NL.join(lines)


class FileTool:
    def __init__(self, approval_gate: ApprovalGate | None = None) -> None:
        self.approval_gate = approval_gate or ApprovalGate()

    def scan(self, root: str, limit: int = 200, by_size: bool = False, by_date: bool = False) -> ToolResult:
        base = Path(root).expanduser().resolve()
        if not base.exists():
            return ToolResult.failure(f"Path does not exist: {base}")
        if base.is_file():
            return ToolResult.success("Scanned one file.", files=[self._summarize(base).__dict__])

        # The cap used to be invisible: "Scanned 200 files." for a tree of thousands read
        # as the total, to the user and to the autonomous agent alike. Walk the whole tree
        # to count and tally by type, and return only `limit` summaries — so a question
        # like "how many python files are in src" is answerable from a fact rather than by
        # counting the handful of names that survived truncation. The agent answered that
        # one 27, then 6, against a true 65.
        files: list[dict[str, object]] = []
        # (size, path) for every file when listing largest first: the first `limit` found
        # are not the largest, and "what are the largest files in my downloads" was answered
        # with the first 200 of 1214 in name order.
        sized: list[tuple[int, str]] = []
        # (modified, path, size) when listing newest first: "what did i download today".
        dated: list[tuple[float, str, int]] = []
        by_extension: dict[str, int] = {}
        total = 0
        walked_all = True
        for path in base.rglob("*"):
            if total >= _SCAN_WALK_CEILING:
                walked_all = False
                break
            try:
                if not path.is_file():
                    continue
            except OSError as exc:  # a vanished or unreadable entry must not end the scan
                record_failure("files/scan", exc, path=str(path)[:120])
                continue
            total += 1
            suffix = path.suffix.lower() or "(no extension)"
            by_extension[suffix] = by_extension.get(suffix, 0) + 1
            if by_size or by_date:
                try:
                    stat = path.stat()
                except OSError as exc:
                    record_failure("files/scan", exc, path=str(path)[:120])
                    continue
                if by_size:
                    sized.append((stat.st_size, str(path)))
                else:
                    dated.append((stat.st_mtime, str(path), stat.st_size))
            elif len(files) < limit:
                files.append(self._summarize(path).__dict__)
        if by_size:
            files = [
                FileSummary(
                    path=name, size_bytes=size, mime_type=mimetypes.guess_type(name)[0] or "application/octet-stream"
                ).__dict__
                for size, name in heapq.nlargest(limit, sized)
            ]
        if by_date:
            files = [
                {
                    **FileSummary(
                        path=name,
                        size_bytes=size,
                        mime_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
                    ).__dict__,
                    "modified": datetime.fromtimestamp(modified).astimezone().isoformat(),
                }
                for modified, name, size in heapq.nlargest(limit, dated)
            ]
        shown = len(files)
        if by_date:
            top = ", ".join(Path(str(entry["path"])).name for entry in files[:5])
            counted = f"stopped counting at {total} (the tree is very large)" if not walked_all else f"{total} files"
            message = f"Scanned {counted}, newest first: {top}." if top else f"Scanned {counted}."
        elif by_size:
            # The agent reads only this message, so it names the largest rather than counting them.
            top = ", ".join(
                f"{Path(str(entry['path'])).name} ({_readable_size(int(entry['size_bytes']))})" for entry in files[:5]
            )
            counted = f"stopped counting at {total} (the tree is very large)" if not walked_all else f"{total} files"
            message = f"Scanned {counted}, largest first: {top}." if top else f"Scanned {counted}."
        elif not walked_all:
            message = f"Scanned {shown} files; stopped counting at {total} (the tree is very large)."
        elif shown < total:
            message = f"Scanned {total} files, listing the first {shown}."
        else:
            message = f"Scanned {total} files."
        return ToolResult.success(
            message,
            files=files,
            root=str(base),
            total_files=total,
            listed=shown,
            complete=walked_all and shown == total,
            by_extension=dict(sorted(by_extension.items(), key=lambda item: -item[1])),
            **({"order": "size"} if by_size else {"order": "date"} if by_date else {}),
        )

    def read_text(self, path: str, max_chars: int = 12000) -> ToolResult:
        target = Path(path).expanduser().resolve()
        text, error, meta = self._load_text(target)
        if error is not None:
            return error
        return ToolResult.success(
            f"Read {meta.get('kind', 'text')}: {target}\n\n{_preview(text, target.suffix)}",
            text=text[:max_chars],
            truncated=len(text) > max_chars,
            **{key: value for key, value in meta.items() if key != "kind"},
        )

    def search_text(self, query: str, root: str, limit: int = 50) -> ToolResult:
        base = Path(root).expanduser().resolve()
        if not base.exists():
            return ToolResult.failure(f"Path does not exist: {base}")
        if base.is_file() and looks_like_credential(base):
            return _credential_refusal(base)

        matches: list[dict[str, object]] = []
        files = (base,) if base.is_file() else (p for p in base.rglob("*") if p.is_file())
        lowered = query.lower()
        for path in files:
            if path.suffix.lower() not in TEXT_EXTENSIONS or looks_like_credential(path):
                continue
            try:
                handle = path.open("r", encoding="utf-8", errors="replace")
            except OSError:
                continue
            with handle:
                for number, line in enumerate(handle, start=1):
                    if lowered in line.lower():
                        matches.append({"path": str(path), "line": number, "text": line.strip()[:300]})
                        if len(matches) >= limit:
                            return ToolResult.success(
                                _describe_matches(matches, query, base, capped=True), matches=matches
                            )
        return ToolResult.success(_describe_matches(matches, query, base), matches=matches)

    def extract_document_text(self, path: str) -> ToolResult:
        target = Path(path).expanduser().resolve()
        text, error, meta = self._load_text(target)
        if error is not None:
            return error
        return ToolResult.success(
            f"Extracted text from {target.name}.",
            path=str(target),
            text=text,
            char_count=len(text),
            **{key: value for key, value in meta.items() if key != "kind"},
        )

    def summarize(self, path: str, sentences: int = 5) -> ToolResult:
        target = Path(path).expanduser().resolve()
        text, error, _meta = self._load_text(target)
        if error is not None:
            return error
        return self.summarize_text(text, source=str(target), sentences=sentences)

    def summarize_text(self, text: str, source: str | None = None, sentences: int = 5) -> ToolResult:
        sentence_list = prose_sentences(text)
        if not sentence_list:
            return ToolResult.failure(
                f"No readable prose to summarize{f' in: {source}' if source else '.'}",
                source=source,
            )

        wanted = max(1, min(sentences, 15))
        if wanted > 1 and len(sentence_list) > wanted and self._content_words(sentence_list[0]):
            # The opening sentence is how most documents describe themselves, so it is kept, as
            # extractive summarizers do, and the ranking chooses the rest.
            selected = [0] + [index + 1 for index in self._rank_sentences(sentence_list[1:], wanted - 1)]
        else:
            selected = self._rank_sentences(sentence_list, wanted)
        summary = " ".join(sentence_list[index] for index in selected)
        # Counted over the prose, not the raw text: link targets would make "https" a keyword.
        words = self._content_words(" ".join(sentence_list))
        keywords = [word for word, _ in Counter(words).most_common(8)]
        label = source or "text"
        return ToolResult.success(
            f"Summarized {label} into {len(selected)} sentence(s).",
            path=source,
            summary=summary,
            sentence_count=len(sentence_list),
            summary_sentences=len(selected),
            word_count=len(re.findall(r"\S+", text)),
            keywords=keywords,
        )

    def answer_question(self, path: str, question: str, sentences: int = 5) -> ToolResult:
        target = Path(path).expanduser().resolve()
        text, error, _meta = self._load_text(target)
        if error is not None:
            return error
        return self.answer_text(text, question, source=str(target), sentences=sentences)

    def answer_text(self, text: str, question: str, source: str | None = None, sentences: int = 5) -> ToolResult:
        cleaned_question = question.strip()
        if not cleaned_question:
            return ToolResult.failure("Ask a question to answer from the text.")
        sentence_list = prose_sentences(text, structure=True)
        if not sentence_list:
            return ToolResult.failure(
                f"No readable prose to answer from{f' in: {source}' if source else '.'}",
                source=source,
            )
        query_terms = set(self._content_words(cleaned_question))
        if not query_terms:
            return self.summarize_text(text, source=source, sentences=sentences)

        ranked: list[tuple[float, int, str]] = []
        for index, sentence in enumerate(sentence_list):
            words = self._content_words(sentence)
            if not words:
                continue
            overlap = sum(1 for word in words if word in query_terms)
            if overlap <= 0:
                continue
            score = overlap / (len(words) ** 0.35)
            ranked.append((score, index, sentence))
        if not ranked:
            return ToolResult.failure(
                f"I could not find text relevant to: {cleaned_question}",
                question=cleaned_question,
                source=source,
            )

        wanted = max(1, min(sentences, 10))
        selected = sorted(sorted(ranked, key=lambda item: (-item[0], item[1]))[:wanted], key=lambda item: item[1])
        excerpts = [
            {
                "sentence": sentence,
                "score": round(score, 4),
                "position": index,
            }
            for score, index, sentence in selected
        ]
        answer = " ".join(str(item["sentence"]) for item in excerpts)
        return ToolResult.success(
            f"Answered from {source or 'text'} using {len(excerpts)} excerpt(s).",
            question=cleaned_question,
            source=source,
            answer=answer,
            excerpts=excerpts,
        )

    def file_info(self, path: str) -> ToolResult:
        target = Path(path).expanduser().resolve()
        if not target.exists() or not target.is_file():
            return ToolResult.failure(f"File does not exist: {target}")
        stat = target.stat()
        mime_type, _ = mimetypes.guess_type(target.name)
        info: dict[str, object] = {
            "path": str(target),
            "name": target.name,
            "suffix": target.suffix.lower(),
            "size_bytes": stat.st_size,
            "mime_type": mime_type or "application/octet-stream",
            "category": self._category_for(target.suffix.lower()),
        }
        if target.suffix.lower() in TEXT_EXTENSIONS:
            try:
                content = target.read_text(encoding="utf-8", errors="replace")
                info["line_count"] = content.count("\n") + 1 if content else 0
                info["word_count"] = len(re.findall(r"\S+", content))
                info["char_count"] = len(content)
            except OSError as exc:
                info["read_error"] = str(exc)
        described = [
            f"**{target.name}**",
            f"- {_readable_size(stat.st_size)} · {info['mime_type']} · {info['category']}",
            f"- `{target}`",
        ]
        if "line_count" in info:
            described.append(
                f"- {info['line_count']:,} lines · {info['word_count']:,} words · {info['char_count']:,} characters"
            )
        if info.get("read_error"):
            described.append(f"- could not read it: {info['read_error']}")
        return ToolResult.success(NL.join(described), **info)

    def extract_tables(self, path: str, max_rows: int = 100) -> ToolResult:
        target = Path(path).expanduser().resolve()
        if not target.exists() or not target.is_file():
            return ToolResult.failure(f"File does not exist: {target}")
        if looks_like_credential(target):
            return _credential_refusal(target)
        suffix = target.suffix.lower()
        if suffix in {".csv", ".tsv"}:
            tables = self._extract_delimited_tables(target, "\t" if suffix == ".tsv" else ",", max_rows)
        elif suffix in {".md", ".markdown"}:
            tables = self._extract_markdown_tables(target, max_rows)
        else:
            return ToolResult.failure(
                f"Table extraction supports .csv, .tsv, and .md files, not {suffix or 'unknown'}.",
            )
        total_rows = sum(len(table["rows"]) for table in tables)
        return ToolResult.success(
            f"Extracted {len(tables)} table(s) with {total_rows} row(s).",
            path=str(target),
            tables=tables,
        )

    def analyze_spreadsheet(self, path: str, max_rows: int = 10000) -> ToolResult:
        """Compute per-column statistics for a CSV/TSV file (stdlib only).

        Numeric columns get count/min/max/mean/sum; everything else gets a value
        count and a few sample values. Read-only and local, so no approval gate.
        """
        target = Path(path).expanduser().resolve()
        if not target.exists() or not target.is_file():
            return ToolResult.failure(f"File does not exist: {target}")
        if looks_like_credential(target):
            return _credential_refusal(target)
        suffix = target.suffix.lower()
        if suffix not in {".csv", ".tsv"}:
            return ToolResult.failure(
                f"Spreadsheet analysis supports .csv and .tsv files, not {suffix or 'unknown'}.",
                hint="Convert .xlsx to .csv first, or use 'file info' for metadata.",
            )

        try:
            rows = read_rows(target, max_rows)
        except OSError as exc:
            return ToolResult.failure(f"Could not read spreadsheet: {exc}")
        if not rows:
            return ToolResult.failure(f"Spreadsheet is empty: {target.name}")

        header = rows[0]
        body = rows[1:]
        truncated = len(body) >= max_rows
        columns = [
            self._column_stats(header[index] or f"column_{index + 1}", index, body) for index in range(len(header))
        ]
        return ToolResult.success(
            f"Analyzed {len(body)} row(s) across {len(header)} column(s) in {target.name}.",
            path=str(target),
            row_count=len(body),
            column_count=len(header),
            truncated=truncated,
            columns=columns,
        )

    @staticmethod
    def _column_stats(name: str, index: int, body: list[list[str]]) -> dict[str, object]:
        values = [row[index].strip() for row in body if index < len(row)]
        non_empty = [value for value in values if value]
        numbers = [number for number in map(parse_number, non_empty) if number is not None]
        is_numeric = bool(non_empty) and len(numbers) == len(non_empty)
        stats: dict[str, object] = {
            "name": name,
            "type": "number" if is_numeric else ("empty" if not non_empty else "text"),
            "count": len(non_empty),
            "empty": len(values) - len(non_empty),
        }
        if is_numeric and numbers:
            total = sum(numbers)
            stats.update(
                min=round(min(numbers), 4),
                max=round(max(numbers), 4),
                mean=round(total / len(numbers), 4),
                sum=round(total, 4),
            )
        else:
            uniques = list(dict.fromkeys(non_empty))
            stats["unique"] = len(uniques)
            stats["samples"] = uniques[:3]
        return stats

    def convert(self, source: str, destination: str) -> ToolResult:
        src = Path(source).expanduser().resolve()
        dst = Path(destination).expanduser().resolve()
        text, error, _meta = self._load_text(src)
        if error is not None:
            return error
        if dst.suffix.lower() not in CONVERT_TARGET_EXTENSIONS:
            return ToolResult.failure(
                f"Unsupported conversion target: {dst.suffix or 'unknown'}",
                supported=sorted(CONVERT_TARGET_EXTENSIONS),
            )
        if dst == src:
            return ToolResult.failure("Source and destination are the same file.")

        overwrite = dst.exists()
        self.approval_gate.require(
            ApprovalRequest(
                action=f"Write converted file: {dst}",
                risk=RiskLevel.HIGH,
                reason="Conversion writes a new file to disk and can overwrite an existing file.",
                preview=(
                    f"Source: {src}\nDestination: {dst}\n"
                    f"Overwrite existing: {'yes' if overwrite else 'no'}\nCharacters: {len(text)}"
                ),
            )
        )
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, encoding="utf-8")
        return ToolResult.success(
            f"Converted {src.name} to {dst}.",
            source=str(src),
            destination=str(dst),
            overwrote=overwrite,
            char_count=len(text),
        )

    def write_text(self, destination: str, text: str, description: str = "text file") -> ToolResult:
        dst = Path(destination).expanduser().resolve()
        if not dst.name:
            return ToolResult.failure("Destination file path is required.")
        overwrite = dst.exists()
        self.approval_gate.require(
            ApprovalRequest(
                action=f"Write {description}: {dst}",
                risk=RiskLevel.HIGH,
                reason="This writes a file to disk and can overwrite an existing file.",
                preview=(
                    f"Destination: {dst}\nOverwrite existing: {'yes' if overwrite else 'no'}\nCharacters: {len(text)}"
                ),
            )
        )
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, encoding="utf-8")
        return ToolResult.success(
            f"Wrote {description} to {dst}.",
            destination=str(dst),
            overwrote=overwrite,
            char_count=len(text),
        )

    def organize(self, root: str, apply: bool = False) -> ToolResult:
        base = Path(root).expanduser().resolve()
        if not base.exists() or not base.is_dir():
            return ToolResult.failure(f"Folder does not exist: {base}")

        planned: list[dict[str, object]] = []
        for path in sorted(base.iterdir()):
            if not path.is_file():
                continue
            category = self._category_for(path.suffix.lower())
            destination = base / category / path.name
            planned.append(
                {
                    "from": str(path),
                    "to": str(destination),
                    "category": category,
                    "collision": destination.exists(),
                }
            )

        counts: dict[str, int] = {}
        for item in planned:
            counts[str(item["category"])] = counts.get(str(item["category"]), 0) + 1

        if not apply:
            return ToolResult.success(
                f"Planned organization for {len(planned)} file(s). Nothing was moved.",
                root=str(base),
                planned=planned,
                category_counts=counts,
                next_steps=["Review the plan", "Run 'organize folder <path> apply' to move files after approval"],
            )

        if not planned:
            return ToolResult.success("No files to organize.", root=str(base), moved=[], skipped=[])

        self.approval_gate.require(
            ApprovalRequest(
                action=f"Organize folder by moving {len(planned)} file(s): {base}",
                risk=RiskLevel.HIGH,
                reason="Organizing moves files into category subfolders. Moves change where your files live.",
                preview="\n".join(f"{category}: {count} file(s)" for category, count in sorted(counts.items())),
            )
        )

        moved: list[dict[str, object]] = []
        skipped: list[dict[str, object]] = []
        for item in planned:
            source_path = Path(str(item["from"]))
            destination_path = Path(str(item["to"]))
            if destination_path.exists():
                skipped.append({**item, "reason": "destination already exists"})
                continue
            try:
                destination_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source_path), str(destination_path))
                moved.append(item)
            except OSError as exc:
                skipped.append({**item, "reason": str(exc)})
        return ToolResult.success(
            f"Organized folder: moved {len(moved)} file(s), skipped {len(skipped)}.",
            root=str(base),
            moved=moved,
            skipped=skipped,
            category_counts=counts,
        )

    def _load_text(self, target: Path) -> tuple[str, ToolResult | None, dict[str, object]]:
        if not target.exists() or not target.is_file():
            return "", ToolResult.failure(f"File does not exist: {target}"), {}
        if looks_like_credential(target):
            return "", _credential_refusal(target), {}

        suffix = target.suffix.lower()
        if suffix in TEXT_EXTENSIONS:
            text = target.read_text(encoding="utf-8", errors="replace")
            return text, None, {"kind": "text file"}
        if suffix == ".pdf":
            return self._load_pdf(target)
        if suffix == ".docx":
            return self._load_docx(target)
        return (
            "",
            ToolResult.failure(
                f"Unsupported text type: {suffix or 'unknown'}",
                hint="Install docs extras for PDF/DOCX, or use scan to inspect metadata.",
            ),
            {},
        )

    @staticmethod
    def _load_pdf(target: Path) -> tuple[str, ToolResult | None, dict[str, object]]:
        # Prefer pdfplumber: it preserves fi/fl ligatures and (with a tight x_tolerance)
        # word spacing, which pypdf mangles ("filtering"->"ltering", "JEEVAN"->"JEEV AN").
        # Fall back to pypdf when pdfplumber isn't installed.
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(target)) as pdf:
                text = "\n".join(page.extract_text(x_tolerance=1) or "" for page in pdf.pages)
                return text, None, {"kind": "PDF", "pages": len(pdf.pages)}
        except ImportError:
            pass
        try:
            from pypdf import PdfReader  # type: ignore
        except ImportError:
            return (
                "",
                ToolResult.failure("PDF support requires: pip install pdfplumber (or pypdf)", missing="pdfplumber"),
                {},
            )
        reader = PdfReader(str(target))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        return text, None, {"kind": "PDF", "pages": len(reader.pages)}

    @staticmethod
    def _load_docx(target: Path) -> tuple[str, ToolResult | None, dict[str, object]]:
        try:
            from docx import Document  # type: ignore
        except ImportError:
            return "", ToolResult.failure("DOCX support requires: pip install python-docx", missing="python-docx"), {}
        document = Document(str(target))
        text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        return text, None, {"kind": "DOCX"}

    @staticmethod
    def _content_words(text: str) -> list[str]:
        # Its own pattern, not terms.words(): apostrophes belong inside a word here
        # ("can't", "user's"), and version numbers do not belong in a frequency count.
        words = re.findall(r"[A-Za-z']+", collapse_acronyms(text).lower())
        return [word for word in words if len(word) > 2 and word not in STOPWORDS]

    @classmethod
    def _rank_sentences(cls, sentences: list[str], wanted: int, min_words: int = 4) -> list[int]:
        if len(sentences) <= wanted:
            return list(range(len(sentences)))
        frequencies = Counter(cls._content_words(" ".join(sentences)))

        # Prefer substantial sentences so fragments (common in scraped web text)
        # like "loop." cannot dominate purely by repeating a frequent word.
        candidates = [
            index for index, sentence in enumerate(sentences) if len(cls._content_words(sentence)) >= min_words
        ]
        pool = candidates if len(candidates) >= wanted else list(range(len(sentences)))

        scored: list[tuple[float, int]] = []
        for index in pool:
            words = cls._content_words(sentences[index])
            # Dampen by sqrt(length) to reward informative sentences without
            # always picking the longest one.
            score = sum(frequencies[word] for word in words) / (len(words) ** 0.5) if words else 0.0
            scored.append((score, index))
        top = sorted(scored, key=lambda item: (-item[0], item[1]))[:wanted]
        return sorted(index for _, index in top)

    @staticmethod
    def _category_for(suffix: str) -> str:
        for category, extensions in CATEGORY_BY_EXTENSION.items():
            if suffix in extensions:
                return category
        return "other"

    @staticmethod
    def _extract_delimited_tables(target: Path, delimiter: str, max_rows: int) -> list[dict[str, object]]:
        try:
            with target.open("r", encoding="utf-8", errors="replace", newline="") as handle:
                reader = csv.reader(handle, delimiter=delimiter)
                rows = [row for _, row in zip(range(max_rows + 1), reader, strict=False)]
        except OSError:
            return []
        if not rows:
            return []
        header = rows[0]
        body = rows[1 : max_rows + 1]
        return [{"header": header, "rows": body, "row_count": len(body), "column_count": len(header)}]

    @staticmethod
    def _extract_markdown_tables(target: Path, max_rows: int) -> list[dict[str, object]]:
        try:
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []

        def cells(line: str) -> list[str]:
            return [cell.strip() for cell in line.strip().strip("|").split("|")]

        tables: list[dict[str, object]] = []
        index = 0
        while index < len(lines) - 1:
            line = lines[index].strip()
            separator = lines[index + 1].strip()
            is_table = (
                "|" in line and bool(re.match(r"^\|?\s*:?-{1,}.*\|", separator)) and set(separator) <= set("|-: ")
            )
            if is_table:
                header = cells(line)
                body: list[list[str]] = []
                cursor = index + 2
                while cursor < len(lines) and "|" in lines[cursor] and len(body) < max_rows:
                    body.append(cells(lines[cursor]))
                    cursor += 1
                tables.append({"header": header, "rows": body, "row_count": len(body), "column_count": len(header)})
                index = cursor
            else:
                index += 1
        return tables

    @staticmethod
    def _summarize(path: Path) -> FileSummary:
        mime_type, _ = mimetypes.guess_type(path.name)
        return FileSummary(
            path=str(path), size_bytes=path.stat().st_size, mime_type=mime_type or "application/octet-stream"
        )

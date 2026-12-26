from __future__ import annotations

import asyncio
import html as html_lib
import re
import time
from collections.abc import Callable
from pathlib import Path

from laptop_agent.cancellation import OperationCancelled, check_cancelled
from laptop_agent.failures import record_failure
from laptop_agent.progress import report_progress
from laptop_agent.safety import ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult, reserve_new_path

# The model writes the document body as Markdown; injected so the success path is
# unit-tested offline, per the weather/websearch/imagegen pattern.
Writer = Callable[[str], str]

FORMATS = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "md": "text/markdown; charset=utf-8",
}
# "as a word doc", "in pdf", "as markdown" — the format is usually the tail of the request.
_FORMAT_WORDS = {
    "pdf": "pdf",
    "word": "docx",
    "docx": "docx",
    "doc": "docx",
    "markdown": "md",
    "md": "md",
    "text": "md",
    "ppt": "pptx",
    "pptx": "pptx",
    "powerpoint": "pptx",
    "power point": "pptx",
    "deck": "pptx",
    "slide deck": "pptx",
    "slides": "pptx",
    "slide": "pptx",
    "presentation": "pptx",
}
_FORMAT_TAIL = re.compile(
    # ^ as well as \s+, so "document as a pdf" is recognised as having no subject at all
    # rather than being written up as a document about the words "as a pdf".
    r"(?:^|\s+)(?:as|in|to|into)\s+(?:an?\s+)?"
    r"(pdf|word(?:\s+doc(?:ument)?)?|docx|doc|markdown|md|text"
    r"|pptx|ppt|power\s*point|slide\s*deck|slides?|deck|presentation)"
    r"(?:\s+(?:file|doc|document|format))?\s*$",
    re.IGNORECASE,
)
# A deck is named at the FRONT — "a ppt for the solar system", "slides on rust" — where a
# document's format is named at the end. Asked to "create a ppt for sun and planets" the
# tool wrote a PDF: "ppt" never appeared in a tail position, and nothing else looked for it.
_DECK_HEAD = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+|please\s+)?(?:make|create|build|write|prepare|generate|do|throw\s+together|whip\s+up)?\s*(?:me\s+)?(?:an?\s+)?"
    r"(?:pptx|ppt|power\s*point|slide\s*deck|slides|deck|presentation)"
    r"(?:\s+(?:file|deck|presentation|slides))?\s+(?:for|on|about|of|covering|regarding)\s+(.+)$",
    re.IGNORECASE,
)

_PROMPT = (
    "Write a complete, well-structured document for this request:\n\n{spec}\n\n"
    "Rules:\n"
    "- Output Markdown only. No preamble, no commentary, no code fence around the whole thing.\n"
    "- Start with a single `# Title` line.\n"
    "- Use `##` sections, short paragraphs, `-` bullets and Markdown tables where they earn "
    "their place.\n"
    "- Be specific and complete. Do not leave placeholders like [insert X]."
)

# A deck is not a document with page breaks. Asked for slides, the model writes essay
# paragraphs unless it is told the shape it is writing into.
_DECK_PROMPT = (
    "Write the content of a slide deck about this:\n\n{spec}\n\n"
    "Rules:\n"
    "- Output Markdown only. No preamble, no commentary, no code fence around the whole thing.\n"
    "- Start with a single `# Title` line. That becomes the title slide.\n"
    "- Then one `## Slide heading` per slide, each followed by 3 to 5 `-` bullets.\n"
    "- A bullet is a single line of at most about 14 words. No paragraphs, no tables, "
    "no sub-bullets, no speaker notes.\n"
    "- Between 6 and 10 slides. Be specific and concrete; no placeholders like [insert X]."
)

# "a one page brief", "2 pages", "a one-pager", read wherever the router left it in the request.
_PAGE_TARGET = re.compile(
    r"\b(?:(?P<count>\d{1,2}|one|two|three|four|five|single)[\s-]+pages?(?:\s+long)?|one[\s-]pager)\b",
    re.IGNORECASE,
)
_PAGE_WORDS = {"one": 1, "single": 1, "two": 2, "three": 3, "four": 4, "five": 5}
# Measured through the print stylesheet below: a first page held 206 words of headings,
# paragraphs and bullets, and 177 when it was nearly all one-line bullets. Asked for "one
# page" without a number, the model wrote 322 words and the PDF ran to two.
WORDS_PER_PAGE = 180


def page_target(request: str) -> int | None:
    """1 for 'a one page brief on X'; None when no length is named for what to write.

    A length after 'the', 'my' and the like describes something else - 'a summary of the
    10 page report' - so it is not a target.
    """
    for match in _PAGE_TARGET.finditer(request or ""):
        if re.search(
            r"\b(?:the|this|that|these|those|my|your|our|their|his|her|its)\s*$",
            request[: match.start()],
            re.IGNORECASE,
        ):
            continue
        count = (match.group("count") or "one").lower()
        pages = int(count) if count.isdigit() else _PAGE_WORDS[count]
        return pages if pages >= 1 else None
    return None


def _pages(count: int) -> str:
    return f"{count} page" if count == 1 else f"{count} pages"


# A print stylesheet, not the app's: this is read on paper, so serif body text, real
# margins and headings that stay with their section.
_CSS = """
@page{size:Letter;margin:0.9in 0.85in}
*{box-sizing:border-box}
body{font:11.5pt/1.55 Georgia,'Times New Roman',serif;color:#14181d;margin:0}
h1{font:700 22pt/1.25 Georgia,serif;margin:0 0 4pt;letter-spacing:-.2pt}
h2{font:700 14pt/1.3 Georgia,serif;margin:20pt 0 6pt;border-bottom:.6pt solid #c8d0d8;padding-bottom:3pt;break-after:avoid}
h3{font:700 12pt/1.3 Georgia,serif;margin:14pt 0 4pt;break-after:avoid}
p{margin:0 0 8pt;orphans:2;widows:2}
ul,ol{margin:0 0 8pt;padding-left:18pt}
li{margin:0 0 3pt}
code{font:10pt ui-monospace,Consolas,monospace;background:#f2f4f7;padding:1pt 3pt;border-radius:3px}
pre{font:9.5pt/1.4 ui-monospace,Consolas,monospace;background:#f5f7f9;border:.6pt solid #dde3e9;
    border-radius:4px;padding:8pt 10pt;margin:0 0 10pt;white-space:pre-wrap;break-inside:avoid}
table{border-collapse:collapse;width:100%;margin:0 0 10pt;font-size:10.5pt;break-inside:avoid}
th,td{border:.6pt solid #c8d0d8;padding:5pt 7pt;text-align:left;vertical-align:top}
th{background:#eef2f5;font-weight:700}
.meta{color:#68727d;font-size:9.5pt;margin:0 0 16pt}
"""


def _slug(text: str, limit: int = 48) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return cleaned[:limit].strip("-") or "document"


def split_format(spec: str, default: str = "pdf") -> tuple[str, str]:
    """Pull the format off the request: ('a report on rust', 'pdf')."""
    text = (spec or "").strip()
    match = _FORMAT_TAIL.search(text)
    if match:
        word = re.sub(r"\s+doc(ument)?$", "", match.group(1).strip().lower())
        word = re.sub(r"\s+", " ", word)
        return text[: match.start()].strip(), _FORMAT_WORDS.get(word, default)
    deck = _DECK_HEAD.match(text)
    if deck:
        return deck.group(1).strip(), "pptx"
    return text, default


def _inline(text: str) -> str:
    out = html_lib.escape(text)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<![\w*])\*([^*]+)\*", r"<em>\1</em>", out)
    out = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", out)  # a printed page cannot be clicked
    return out


def markdown_to_html(md: str, title: str = "") -> str:
    """Enough Markdown for a written document: headings, lists, tables, code, rules."""
    lines = (md or "").replace("\r\n", "\n").split("\n")
    body: list[str] = []
    list_tag = None
    index = 0

    def close_list() -> None:
        nonlocal list_tag
        if list_tag:
            body.append(f"</{list_tag}>")
            list_tag = None

    while index < len(lines):
        raw = lines[index]
        line = raw.strip()
        if line.startswith("```"):
            close_list()
            index += 1
            block: list[str] = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                block.append(lines[index])
                index += 1
            body.append("<pre>" + html_lib.escape("\n".join(block)) + "</pre>")
            index += 1
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        if heading:
            close_list()
            level = min(len(heading.group(1)), 4)
            body.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            index += 1
            continue
        # | a | b |  over  |---|---|
        if line.startswith("|") and index + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|?$", lines[index + 1].strip()):
            close_list()
            cells = lambda row: [c.strip() for c in row.strip().strip("|").split("|")]
            head = cells(line)
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(cells(lines[index]))
                index += 1
            head_html = "".join(f"<th>{_inline(c)}</th>" for c in head)
            rows_html = "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
            body.append(f"<table><thead><tr>{head_html}</tr></thead><tbody>{rows_html}</tbody></table>")
            continue
        bullet = re.match(r"^\s*[-*+]\s+(.*)$", raw)
        if bullet:
            if list_tag != "ul":
                close_list()
                body.append("<ul>")
                list_tag = "ul"
            body.append(f"<li>{_inline(bullet.group(1))}</li>")
            index += 1
            continue
        numbered = re.match(r"^\s*\d+[.)]\s+(.*)$", raw)
        if numbered:
            if list_tag != "ol":
                close_list()
                body.append("<ol>")
                list_tag = "ol"
            body.append(f"<li>{_inline(numbered.group(1))}</li>")
            index += 1
            continue
        if not line or re.fullmatch(r"[-*_]{3,}", line):
            close_list()
            index += 1
            continue
        close_list()
        body.append(f"<p>{_inline(line)}</p>")
        index += 1
    close_list()
    head = f"<title>{html_lib.escape(title)}</title>" if title else ""
    return f"<!doctype html><html><head><meta charset='utf-8'>{head}<style>{_CSS}</style></head><body>{''.join(body)}</body></html>"


def _title_of(md: str, fallback: str) -> str:
    for line in (md or "").split("\n"):
        heading = re.match(r"^#\s+(.*)$", line.strip())
        if heading:
            return heading.group(1).strip()
    return fallback


def _plain(text: str) -> str:
    """Markdown emphasis stripped — a slide shows the words, not the asterisks."""
    text = re.sub(r"`([^`]*)`", r"\1", text or "")
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return text.strip()


def deck_outline(md: str) -> tuple[str, list[tuple[str, list[str]]]]:
    """(deck title, [(slide heading, bullets)]) from the Markdown the model wrote.

    Anything under a heading counts as a bullet even when the model forgot the dash, since
    a slide with a heading and no body is worse than one with a prose line on it.
    """
    title = ""
    slides: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for raw in (md or "").replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        if heading:
            text = _plain(heading.group(2))
            if len(heading.group(1)) == 1 and not title:
                title = text
                continue
            if current:
                slides.append(current)
            # The model numbers its headings "Slide 1: What is X?", one behind the real slide
            # since the title slide comes first; the label is the format talking, not a title.
            current = (re.sub(r"^slide\s+\d+\s*[:.\u2013\u2014-]\s*(?=\S)", "", text, flags=re.IGNORECASE), [])
            continue
        if current is None:
            continue
        bullet = re.match(r"^[-*+]\s+(.*)$", line)
        text = _plain(bullet.group(1) if bullet else line)
        if text:
            current[1].append(text)
    if current:
        slides.append(current)
    return title or "Presentation", [(head, bullets) for head, bullets in slides if bullets]


def _write_pptx(md: str, out_path: Path) -> ToolResult:
    try:
        from pptx import Presentation  # type: ignore
        from pptx.util import Pt
    except ImportError as exc:
        return ToolResult.failure(
            f"PowerPoint export needs python-pptx and could not import it ({exc}). "
            "Run: pip install python-pptx. Ask for it as a PDF instead and it works now.",
            missing="python-pptx",
        )
    title, slides = deck_outline(md)
    if not slides:
        return ToolResult.failure(
            "The model did not return anything slide-shaped. Try again, or narrow the request.", retry="model"
        )
    deck = Presentation()
    cover = deck.slides.add_slide(deck.slide_layouts[0])
    cover.shapes.title.text = title
    for placeholder in cover.placeholders:
        if placeholder.placeholder_format.idx == 1:
            placeholder.text = "J.A.R.V.I.S"
    for heading, bullets in slides:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = heading
        frame = slide.placeholders[1].text_frame
        frame.clear()
        frame.word_wrap = True
        for index, bullet in enumerate(bullets):
            para = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            para.text = bullet
            para.level = 0
            for run in para.runs:
                run.font.size = Pt(18)
    try:
        deck.save(str(out_path))
    except OSError as exc:
        return ToolResult.failure(f"Could not save the presentation: {exc}")
    count = len(slides) + 1
    return ToolResult.success(f"Wrote {out_path.name} ({count} slides).", path=str(out_path), slides=count)


def _write_docx(md: str, out_path: Path) -> ToolResult:
    try:
        from docx import Document  # type: ignore
        from docx.shared import Pt
    except ImportError as exc:
        # The abandoned PyPI package named `docx` shadows python-docx and fails on import
        # under Python 3, so name the real reason instead of only repeating the install line.
        return ToolResult.failure(
            f"Word export needs python-docx and could not import it ({exc}). "
            "Run: pip uninstall docx && pip install python-docx "
            "(the old 'docx' package shadows it). Ask for a PDF instead and it works now."
        )
    document = Document()
    style = document.styles["Normal"]
    style.font.name = "Georgia"
    style.font.size = Pt(11)
    lines = (md or "").replace("\r\n", "\n").split("\n")
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        if heading:
            document.add_heading(heading.group(2).strip(), level=min(len(heading.group(1)), 4))
            index += 1
            continue
        if line.startswith("|") and index + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|?$", lines[index + 1].strip()):
            cells = lambda row: [c.strip() for c in row.strip().strip("|").split("|")]
            head = cells(line)
            index += 2
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(cells(lines[index]))
                index += 1
            table = document.add_table(rows=1, cols=len(head))
            table.style = "Table Grid"
            for cell, text in zip(table.rows[0].cells, head, strict=True):
                cell.text = text
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.bold = True
            for row in rows:
                target = table.add_row().cells
                for cell, text in zip(target, row, strict=False):
                    cell.text = text
            document.add_paragraph()
            continue
        bullet = re.match(r"^\s*[-*+]\s+(.*)$", lines[index])
        if bullet:
            document.add_paragraph(re.sub(r"[*`]", "", bullet.group(1)), style="List Bullet")
            index += 1
            continue
        numbered = re.match(r"^\s*\d+[.)]\s+(.*)$", lines[index])
        if numbered:
            document.add_paragraph(re.sub(r"[*`]", "", numbered.group(1)), style="List Number")
            index += 1
            continue
        if line and not re.fullmatch(r"[-*_]{3,}", line):
            document.add_paragraph(re.sub(r"[*`]", "", line))
        index += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(out_path))
    return ToolResult.success(f"Wrote {out_path.name}.", path=str(out_path))


class DocumentTool:
    """`document <request>` — the model writes it, we render it to a real file.

    PDF goes through the same offline Chromium path as the resume export (no network,
    JavaScript disabled); Word needs python-docx and says so plainly when it is absent.
    """

    def __init__(
        self,
        data_dir: Path,
        writer: Writer | None = None,
        approval_gate: ApprovalGate | None = None,
    ) -> None:
        self.directory = Path(data_dir) / "documents"
        self._writer = writer
        self._gate = approval_gate

    def available(self) -> bool:
        return self._writer is not None

    def create(self, spec: str, fmt: str = "pdf") -> ToolResult:
        request, chosen = split_format(spec, fmt)
        pages = page_target(request)
        if chosen == "pptx":
            pages = None  # a deck is counted in slides, not pages
        if not request:
            return ToolResult.failure(
                "What should the document say? Try 'document a one-page brief on our API rate limits as a pdf'."
            )
        if chosen not in FORMATS:
            return ToolResult.failure(f"I can write pdf, docx, pptx or md — not {chosen}.")
        if not self.available():
            return ToolResult.failure("Writing a document needs a language model, and none is configured.")
        if self._gate is not None:  # model call + a file on disk -> MEDIUM, like the image tool
            self._gate.require(
                ApprovalRequest(
                    action=f"Write a {chosen.upper()} document: {request[:120]}",
                    risk=RiskLevel.MEDIUM,
                    reason="Writing a document sends the request to a language model and saves a file locally.",
                )
            )
        report_progress("Writing the slides" if chosen == "pptx" else "Writing the document")
        try:
            template = _DECK_PROMPT if chosen == "pptx" else _PROMPT
            prompt = template.format(spec=request)
            body = (self._writer or (lambda _: ""))(prompt + _length_rule(pages, (pages or 0) * WORDS_PER_PAGE)) or ""
        except Exception as exc:  # a model outage must not raise out of a tool
            return ToolResult.failure(f"The model could not write that document: {exc}", retry="model")
        # The model call does not see Stop, so a stopped turn got its document saved anyway.
        check_cancelled()
        body = body.strip()
        if not body:
            return ToolResult.failure(
                "The model returned an empty document. Try again, or narrow the request.", retry="model"
            )

        title = _title_of(body, request[:80])
        out_path = reserve_new_path(self.directory, f"{_slug(title)}-{int(time.time())}", f".{chosen}")
        name = out_path.name

        if chosen == "md":
            out_path.write_text(body, encoding="utf-8")
            result = ToolResult.success(f"Wrote {name}.", path=str(out_path))
        elif chosen == "docx":
            result = _write_docx(body, out_path)
        elif chosen == "pptx":
            result = _write_pptx(body, out_path)
        else:
            result = _render_pdf(body, title, out_path)
            printed = result.data.get("pages", 0) if result.ok else 0
            if pages and printed > pages:
                # The page count is only known once it is printed, so check it and redraft once.
                shorter = self._redraft(prompt, len(body.split()), pages, printed)
                retried = _render_pdf(shorter, title, out_path) if shorter else None
                if retried is not None and retried.ok:
                    body, result = shorter, retried
        if not result.ok:
            # The name was claimed with an empty file before rendering; do not leave it behind.
            out_path.unlink(missing_ok=True)
            return result
        try:
            check_cancelled()
        except OperationCancelled:
            out_path.unlink(missing_ok=True)
            raise
        url = f"/api/document?name={name}"
        printed = result.data.get("pages", 0)
        long_note = (
            f" It runs to {_pages(printed)}, not the {_pages(pages)} asked for." if pages and printed > pages else ""
        )
        return ToolResult.success(
            f"[{title}]({url}) — {chosen.upper()} ready.{long_note}\n\n{body[:600]}"
            + ("\n\n…" if len(body) > 600 else ""),
            document=str(out_path),
            name=name,
            url=url,
            title=title,
            format=chosen,
            request=request,
            **({"pages": result.data["pages"]} if "pages" in result.data else {}),
            **({"slides": result.data["slides"]} if "slides" in result.data else {}),
            **({"target_pages": pages} if pages else {}),
        )

    def _redraft(self, prompt: str, written: int, pages: int, printed: int) -> str:
        """The same request written again to a budget scaled by how far the first ran over.

        A fresh draft, not an edit: handed its own long draft and told to cut it to at most
        142 words, the model went from 335 to 319, while a budget given before writing held
        to one page five times in five.
        """
        budget = max(60, int(written * pages / printed * 0.85))
        try:
            return ((self._writer or (lambda _: ""))(prompt + _length_rule(pages, budget)) or "").strip()
        except Exception as exc:  # the first version is still a document; keep it
            record_failure("document/redraft", exc)
            return ""


def _length_rule(pages: int | None, words: int) -> str:
    if not pages:
        return ""
    return (
        f"\n- Length: it must fit on {_pages(pages)} when printed, so at most about {words} words in "
        "total, headings included. Cover less rather than run long."
    )


def _render_pdf(body: str, title: str, out_path: Path) -> ToolResult:
    from laptop_agent.tools.resume_pdf import render_html_to_pdf

    html = markdown_to_html(body, title)

    def render() -> ToolResult:
        return asyncio.run(render_html_to_pdf(html, out_path, single_page=False))

    # Check for a running loop before building the coroutine: catching the
    # RuntimeError from asyncio.run() instead would orphan one, which Python
    # reports as "coroutine was never awaited".
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return render()
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:  # inside the web app's loop
        return pool.submit(render).result()

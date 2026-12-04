from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from laptop_agent.safety import ApprovalDenied, ApprovalGate
from laptop_agent.terms import sentences
from laptop_agent.tools.files import FileTool


def auto_approve_tool() -> FileTool:
    return FileTool(ApprovalGate(lambda request: True))


def deny_tool() -> FileTool:
    return FileTool(ApprovalGate(lambda request: False))


SAMPLE_PROSE = (
    "The laptop agent reads local files safely. The agent can summarize documents without any cloud service. "
    "Summarization runs fully offline using simple word frequency scoring. "
    "An approval gate protects every action that writes or moves files. "
    "Approval gates keep the agent safe and predictable for the user."
)


class SummarizeTests(unittest.TestCase):
    def test_summarizes_text_file(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "doc.txt"
            path.write_text(SAMPLE_PROSE, encoding="utf-8")
            result = auto_approve_tool().summarize(str(path), sentences=2)
            self.assertTrue(result.ok)
            self.assertEqual(result.data["summary_sentences"], 2)
            self.assertTrue(result.data["summary"])
            self.assertIn("agent", result.data["keywords"])

    def test_short_text_returns_all_sentences(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "short.txt"
            path.write_text("One sentence only.", encoding="utf-8")
            result = auto_approve_tool().summarize(str(path), sentences=5)
            self.assertTrue(result.ok)
            self.assertEqual(result.data["summary_sentences"], 1)

    def test_missing_file_fails(self) -> None:
        result = auto_approve_tool().summarize("does-not-exist.txt")
        self.assertFalse(result.ok)

    def test_answers_question_from_text_file(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "runbook.txt"
            path.write_text(
                "The payment gateway uses idempotency keys for retries. "
                "Nightly reconciliation compares the ledger against bank feeds. "
                "Support tickets are routed to the billing queue.",
                encoding="utf-8",
            )
            result = auto_approve_tool().answer_question(str(path), "How are retries handled?")
            self.assertTrue(result.ok)
            self.assertIn("idempotency keys", result.data["answer"])
            self.assertEqual(result.data["question"], "How are retries handled?")

    def test_answer_question_reports_no_match(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "runbook.txt"
            path.write_text("The gateway reconciles payments nightly.", encoding="utf-8")
            result = auto_approve_tool().answer_question(str(path), "Where is the Kubernetes cluster?")
            self.assertFalse(result.ok)


README = """# Orbit — a tiny planner

[![Tests](https://example.com/badge.svg)](https://example.com/ci)
![Screenshot](docs/home.png)

Orbit is a small, local planner for **weekly goals**. It keeps every plan on your own disk
and never needs an account.

## Install

```bash
pip install orbit-planner
orbit init --dir ~/plans
```

| Command | What it does |
|---|---|
| orbit add | adds a goal |

- **Sync** — copies plans to a folder you choose, such as `http://127.0.0.1:<port>/sync`.
- Reminders arrive as desktop notifications at the time you pick.

<details><summary>Notes</summary>Plans are plain Markdown files that any editor can open.</details>
"""


class MarkdownSummaryTests(unittest.TestCase):
    """Driving the app found "summarize the readme" (a suggestion on the home screen) answering
    with 15 KB of the README as one paragraph: the splitter cut only at full stops, and badges,
    code and tables have none, so one "sentence" ran across all of them."""

    def summary(self, text: str, name: str = "README.md") -> str:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / name
            path.write_text(text, encoding="utf-8")
            result = auto_approve_tool().summarize(str(path), sentences=3)
        self.assertTrue(result.ok, result.message)
        return result.data["summary"]

    def test_markup_is_not_prose_and_the_opening_leads(self) -> None:
        summary = self.summary(README)
        self.assertTrue(summary.startswith("Orbit is a small, local planner for **weekly goals**."), summary)
        for markup in ("![", "](", "|", "```", "pip install", "<details>", "## Install"):
            self.assertNotIn(markup, summary)
        self.assertLess(len(summary), 500)


class FileQuestionStructureTests(unittest.TestCase):
    """Codex's review of #165: Q&A went through the summary's prose-only splitter, so a file
    whose answer is a command or a table row answered "No readable prose to answer from"."""

    def test_a_command_in_a_code_block_answers_the_question(self) -> None:
        result = FileTool().answer_text("```bash\npython -m orbit serve --port 8080\n```", "How do I serve orbit?")
        self.assertTrue(result.ok, result.message)
        self.assertIn("python -m orbit serve --port 8080", result.data["answer"])

    def test_a_table_row_answers_the_question(self) -> None:
        text = "# Commands\n\n| Command | Purpose |\n|---|---|\n| orbit serve | starts the server |\n| orbit plan | prints the week |\n"
        result = FileTool().answer_text(text, "which command starts the server?")
        self.assertTrue(result.ok, result.message)
        self.assertIn("orbit serve: starts the server", result.data["answer"])
        self.assertNotIn("---", result.data["answer"])
        self.assertNotIn("---: ---", sentences(text, structure=True))

    def test_a_diagram_source_is_not_an_answer(self) -> None:
        text = "The gate asks before risky actions run.\n```mermaid\nflowchart TD\n  TOOLS --> GATE\n```\n"
        result = FileTool().answer_text(text, "what does the gate do?")
        self.assertNotIn("-->", result.data["answer"])

    def test_a_summary_still_keeps_to_prose(self) -> None:
        self.assertFalse(FileTool().summarize_text("```bash\npython -m orbit serve --port 8080\n```").ok)


class ReadPreviewTests(unittest.TestCase):
    """`read file` replied "Read text file: <path>" and showed none of the text it had read."""

    def test_the_reply_shows_the_start_of_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "notes.md"
            path.write_text("\n".join(f"line {i}" for i in range(100)), encoding="utf-8")
            message = auto_approve_tool().read_text(str(path)).message
        self.assertIn("```markdown\nline 0\n", message)
        self.assertIn("line 59\n```", message)
        self.assertNotIn("line 60", message)
        self.assertIn("40 more line(s) not shown", message)

    def test_a_files_own_code_fences_cannot_close_the_preview(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "guide.md"
            path.write_text("Intro\n```python\nprint(1)\n```\nOutro", encoding="utf-8")
            message = auto_approve_tool().read_text(str(path)).message
        self.assertIn("````markdown\nIntro\n```python", message)
        self.assertTrue(message.rstrip().endswith("````"), message)

    def test_one_long_line_cut_short_says_so(self) -> None:
        # Codex's review: with no further lines there was nothing to count, so no notice.
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "minified.js"
            path.write_text("x" * 5000, encoding="utf-8")
            message = auto_approve_tool().read_text(str(path)).message
        self.assertIn("Cut at 3000 characters", message)


class FileInfoTests(unittest.TestCase):
    def test_reports_text_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "note.md"
            path.write_text("alpha beta\ngamma\n", encoding="utf-8")
            result = auto_approve_tool().file_info(str(path))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["word_count"], 3)
            self.assertEqual(result.data["category"], "documents")


class ExtractTablesTests(unittest.TestCase):
    def test_extracts_csv(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "data.csv"
            path.write_text("name,role\nAda,Engineer\nGrace,Admiral\n", encoding="utf-8")
            result = auto_approve_tool().extract_tables(str(path))
            self.assertTrue(result.ok)
            table = result.data["tables"][0]
            self.assertEqual(table["header"], ["name", "role"])
            self.assertEqual(table["row_count"], 2)

    def test_extracts_markdown_table(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "tables.md"
            path.write_text(
                "Intro text\n\n| Name | Role |\n| --- | --- |\n| Ada | Engineer |\n| Grace | Admiral |\n",
                encoding="utf-8",
            )
            result = auto_approve_tool().extract_tables(str(path))
            self.assertTrue(result.ok)
            self.assertEqual(len(result.data["tables"]), 1)
            self.assertEqual(result.data["tables"][0]["header"], ["Name", "Role"])
            self.assertEqual(result.data["tables"][0]["row_count"], 2)

    def test_unsupported_type_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "image.png"
            path.write_bytes(b"\x89PNG")
            result = auto_approve_tool().extract_tables(str(path))
            self.assertFalse(result.ok)


class ConvertTests(unittest.TestCase):
    def test_converts_with_approval(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            src = Path(raw) / "in.md"
            dst = Path(raw) / "out.txt"
            src.write_text("# Title\n\nBody text.", encoding="utf-8")
            result = auto_approve_tool().convert(str(src), str(dst))
            self.assertTrue(result.ok)
            self.assertTrue(dst.exists())
            self.assertEqual(dst.read_text(encoding="utf-8"), "# Title\n\nBody text.")

    def test_denied_conversion_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            src = Path(raw) / "in.txt"
            dst = Path(raw) / "out.txt"
            src.write_text("data", encoding="utf-8")
            with self.assertRaises(ApprovalDenied):
                deny_tool().convert(str(src), str(dst))
            self.assertFalse(dst.exists())

    def test_unsupported_target_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            src = Path(raw) / "in.txt"
            dst = Path(raw) / "out.pdf"
            src.write_text("data", encoding="utf-8")
            result = auto_approve_tool().convert(str(src), str(dst))
            self.assertFalse(result.ok)

    def test_write_text_with_approval(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            dst = Path(raw) / "report.md"
            result = auto_approve_tool().write_text(str(dst), "# Report\n", description="research report")
            self.assertTrue(result.ok)
            self.assertEqual(dst.read_text(encoding="utf-8"), "# Report\n")

    def test_denied_write_text_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            dst = Path(raw) / "report.md"
            with self.assertRaises(ApprovalDenied):
                deny_tool().write_text(str(dst), "# Report\n", description="research report")
            self.assertFalse(dst.exists())


class OrganizeTests(unittest.TestCase):
    def _seed(self, root: Path) -> None:
        (root / "report.pdf").write_text("x", encoding="utf-8")
        (root / "song.mp3").write_text("x", encoding="utf-8")
        (root / "script.py").write_text("x", encoding="utf-8")

    def test_preview_does_not_move(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self._seed(root)
            result = auto_approve_tool().organize(str(root), apply=False)
            self.assertTrue(result.ok)
            self.assertEqual(len(result.data["planned"]), 3)
            self.assertTrue((root / "report.pdf").exists())
            self.assertFalse((root / "documents").exists())

    def test_apply_moves_files(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self._seed(root)
            result = auto_approve_tool().organize(str(root), apply=True)
            self.assertTrue(result.ok)
            self.assertEqual(len(result.data["moved"]), 3)
            self.assertTrue((root / "documents" / "report.pdf").exists())
            self.assertTrue((root / "audio" / "song.mp3").exists())
            self.assertTrue((root / "code" / "script.py").exists())
            self.assertFalse((root / "report.pdf").exists())


class CredentialFileTests(unittest.TestCase):
    """Security review: `read file` never asks, so a run told by a page to read an SSH key or a token
    store would hand it to the hosted model. A file that looks like a credential is not read."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def write(self, relative: str, text: str = "token = abc123\nneedle\n") -> Path:
        path = self.base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def assertRefused(self, result) -> None:
        self.assertFalse(result.ok, result.message)
        self.assertIn("looks like a credential", result.message)
        self.assertNotIn("abc123", result.message + str(result.data))

    def test_credential_files_are_not_read(self) -> None:
        tool = FileTool()
        for relative in (
            ".env",
            ".env.local",
            "credentials.json",
            "Credentials-prod.json",
            "client_secret_123.apps.json",
            ".ssh/notes.txt",
            "keys/server.pem",
            "keys/tls.key",
            "id_rsa",
            "id_ed25519.pub",
            ".netrc",
            ".aws/config.yaml",
            "Google/Chrome/User Data/Default/Preferences.json",
            "Mozilla/Firefox/Profiles/x.default/logins.json",
        ):
            path = str(self.write(relative))
            for result in (
                tool.read_text(path),
                tool.extract_document_text(path),
                tool.summarize(path),
                tool.answer_question(path, "what is the token?"),
                tool.extract_tables(path),
                tool.analyze_spreadsheet(path),
            ):
                self.assertRefused(result)

    def test_the_apps_own_account_and_token_stores_are_not_read(self) -> None:
        from unittest.mock import patch

        data = self.base / "data"
        with patch.dict("os.environ", {"LAPTOP_AGENT_DATA_DIR": str(data)}):
            for name in ("accounts.json", "sessions.json", "email_tokens.json", "jobright_session.json"):
                self.assertRefused(FileTool().read_text(str(self.write(f"data/{name}"))))
            self.assertRefused(FileTool().read_text(str(self.write("data/webview/Default/Cookies.json"))))
            self.assertTrue(FileTool().read_text(str(self.write("data/memory.json", "{}"))).ok)
            self.assertTrue(FileTool().read_text(str(self.write("work/accounts.json", "{}"))).ok)

    def test_search_skips_credential_files(self) -> None:
        self.write("credentials.json")
        self.write(".ssh/notes.txt")
        self.write("plan.md", "needle in the plan\n")
        result = FileTool().search_text("needle", str(self.base))
        self.assertEqual([Path(str(m["path"])).name for m in result.data["matches"]], ["plan.md"])
        self.assertRefused(FileTool().search_text("needle", str(self.base / "credentials.json")))

    def test_ordinary_files_with_similar_names_are_read(self) -> None:
        tool = FileTool()
        for relative in ("environment.md", "notes/keys-to-success.txt", "credentials-guide.md", "env/setup.txt"):
            self.assertTrue(tool.read_text(str(self.write(relative, "fine\n"))).ok, relative)
        self.assertNotIn("credential", tool.read_text(str(self.write(".env.example", "A=1\n"))).message)


if __name__ == "__main__":
    unittest.main()


class ResultMessagesTests(unittest.TestCase):
    """A count is not an answer. `search files approval src` said "Found 50 matches."
    and `file info README.md` said "File info for README.md." — both parked everything
    useful in `data`, which the chat page never renders, so the user saw a number."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        (self.base / "a.py").write_text("alpha\nneedle here\ngamma\n", encoding="utf-8")
        (self.base / "b.md").write_text("nothing\n", encoding="utf-8")

    def test_search_shows_the_matches(self) -> None:
        from laptop_agent.tools.files import FileTool

        message = FileTool().search_text("needle", str(self.base)).message
        self.assertIn("1 match(es)", message)
        self.assertIn("a.py:2", message)
        self.assertIn("needle here", message)

    def test_no_matches_says_so_plainly(self) -> None:
        from laptop_agent.tools.files import FileTool

        message = FileTool().search_text("absent", str(self.base)).message
        self.assertIn("No matches", message)

    def test_a_capped_search_marks_itself(self) -> None:
        from laptop_agent.tools.files import FileTool

        (self.base / "many.py").write_text("needle\n" * 80, encoding="utf-8")
        result = FileTool().search_text("needle", str(self.base), limit=5)
        self.assertIn("5+ match(es)", result.message)
        self.assertEqual(len(result.data["matches"]), 5)

    def test_file_info_describes_the_file(self) -> None:
        from laptop_agent.tools.files import FileTool

        message = FileTool().file_info(str(self.base / "a.py")).message
        self.assertIn("**a.py**", message)
        self.assertIn("lines", message)
        self.assertIn("words", message)

    def test_the_data_is_still_there_for_callers_that_want_it(self) -> None:
        from laptop_agent.tools.files import FileTool

        data = FileTool().search_text("needle", str(self.base)).data
        self.assertEqual(data["matches"][0]["line"], 2)

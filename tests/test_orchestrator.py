from __future__ import annotations

import asyncio
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from desktop_guard import make_desktop_inert

from laptop_agent.agents.orchestrator import AgentOrchestrator
from laptop_agent.app import build_context
from laptop_agent.config import AppConfig
from laptop_agent.planner import HeuristicPlannerProvider, PlanDecision, Planner
from laptop_agent.tools.desktop import DesktopTool
from laptop_agent.tools.music import MusicTool
from laptop_agent.tools.research import ResearchTool
from laptop_agent.tools.terminal import TerminalTool
from laptop_agent.tools.transcribe import TranscribeTool
from laptop_agent.tools.webcam import WebcamTool
from laptop_agent.tools.websearch import WebSearchTool
from laptop_agent.tools.windows import WindowTool

# Importing this builder switches off the browser, app launches and media keys, whoever imports
# it: probes that imported it outside run_tests.py opened YouTube and pressed the volume keys.
make_desktop_inert()


class _FakeWindows:
    """A desktop with two windows on a 1920x1040 work area, so window arranging is
    exercised on any OS. The real backend is ctypes and Windows-only."""

    def __init__(self):
        from laptop_agent.tools.windows import DesktopWindow

        self.placed = []
        self._windows = [
            DesktopWindow(101, "WhatsApp", "WhatsApp.exe"),
            DesktopWindow(202, "Inbox (3) - Gmail - Google Chrome", "chrome.exe"),
        ]

    def list_windows(self):
        return list(self._windows)

    def work_area(self):
        return (0, 0, 1920, 1040)

    def place(self, handle, left, top, width, height):
        self.placed.append((handle, left, top, width, height))
        return True


class _StubRouter:
    """A router that always emits one command, so a test can drive _repair_image_command
    through the real handle() path."""

    def __init__(self, command: str) -> None:
        self.command = command

    def plan(self, text, available_commands, memory_profile, history=None):
        return PlanDecision(action="command", confidence=0.9, explanation="stub", command=self.command)


class OrchestratorTests(unittest.TestCase):
    def test_contact_from_resume_recovers_email_and_phone(self) -> None:
        resume = "Jeevan Arlagadda\njeevan@example.com | +1 (555) 123-4567\n- Built things"
        contact = AgentOrchestrator._contact_from_resume(resume)
        self.assertIn("jeevan@example.com", contact)
        self.assertIn("555", contact)
        self.assertEqual(AgentOrchestrator._contact_from_resume(""), "")

    def config(self, tmp: Path) -> AppConfig:
        """The isolated test configuration. Separate so a test can wire a context
        from it without building a whole orchestrator."""
        return AppConfig(
            data_dir=tmp,
            memory_path=tmp / "memory.json",
            audit_log_path=tmp / "audit.jsonl",
            token_vault_path=tmp / "email_tokens.json",
            downloads_dir=tmp / "downloads",
            smtp_host=None,
            smtp_port=587,
            smtp_username=None,
            smtp_password=None,
            smtp_from=None,
            imap_host=None,
            imap_port=993,
            imap_username=None,
            imap_password=None,
            imap_mailbox="INBOX",
            google_client_id=None,
            google_client_secret=None,
            google_redirect_uri="http://localhost:8765/oauth/callback",
            microsoft_client_id=None,
            microsoft_client_secret=None,
            microsoft_tenant="common",
            microsoft_redirect_uri="http://localhost:8765/oauth/callback",
            llm_provider="heuristic",
            llm_base_url="https://api.openai.com/v1",
            llm_model=None,
            llm_smart_model=None,
            llm_ultra_model=None,
            llm_vision_model=None,
            llm_api_key=None,
            obsidian_vault=str(tmp / "vault"),
        )

    def build(self, tmp: Path) -> AgentOrchestrator:
        config = self.config(tmp)
        # Start from the app's own wiring and fake only what a test must control.
        # Both places used to list all 24 AgentContext fields, so adding one meant editing
        # two files and forgetting the second turned every orchestrator test into the same
        # TypeError. A new field now reaches the tests without being named here at all.
        context = build_context(config, lambda request: True)
        gate = context.web.approval_gate
        # bytes([0x89]) rather than an escape: this line was mangled twice by the
        # escaping layers between here and the file, which ERRORS.md warns about.
        desktop = DesktopTool(gate, screenshot_backend=lambda path: path.write_bytes(bytes([0x89]) + b"PNG"))
        context = replace(
            context,
            desktop=desktop,
            windows=WindowTool(gate, backend=_FakeWindows()),
            websearch=WebSearchTool(
                gate,
                search_backend=lambda query, limit: [
                    {"title": f"Result for {query}", "url": "https://example.com/1", "snippet": "snippet one"},
                    {"title": "Second", "url": "https://example.com/2", "snippet": "snippet two"},
                ][:limit],
            ),
            music=MusicTool(
                gate,
                desktop,
                context.web,
                resolver=lambda query: [{"id": "testvideo01", "title": f"{query} - top hit"}],
            ),
            research=ResearchTool(
                gate,
                search_backend=lambda query, limit: [
                    {"title": f"{query} overview", "url": "https://example.com/a", "snippet": "intro"},
                    {"title": f"{query} details", "url": "https://example.com/b", "snippet": "more"},
                ][:limit],
                fetch_backend=lambda url: (
                    f"Detailed page body for {url}. It explains the subject thoroughly. "
                    "The topic matters because it improves understanding. Many readers find it useful."
                ),
            ),
            terminal=TerminalTool(
                gate,
                runner=lambda command, cwd, timeout: subprocess.CompletedProcess(
                    command,
                    0,
                    stdout=f"ran::{command}::in::{cwd.name}",
                    stderr="",
                ),
            ),
            transcribe=TranscribeTool(
                ocr_backend=lambda path: f"ocr-text::{path.name}",
                asr_backend=lambda path: {"text": f"transcript::{path.name}", "engine": "fake", "segments": []},
            ),
            webcam=WebcamTool(
                capture_backend=lambda device, dest: (dest.write_bytes(bytes([0x89]) + b"PNG-fake"), dest)[1]
            ),
        )
        return AgentOrchestrator(
            context,
            Planner(HeuristicPlannerProvider()),
            # Per-test. The default reads the process-wide config, which the runner
            # points at one directory for the whole suite - so without this a tier one
            # test records as broken is still broken for the next, and generated files
            # land wherever the real app keeps its own.
            data_dir=tmp,
        )

    def test_one_place_wires_every_field_of_the_agent_context(self) -> None:
        """`build_context` is the single wiring. If a field is added to AgentContext and
        not wired there, this is the one failure that says so by name - instead of the
        same TypeError repeated across every test that builds an orchestrator, which
        CLAUDE.md calls "the usual source of a wave of failures after a merge".
        """
        from dataclasses import fields

        with tempfile.TemporaryDirectory() as raw:
            context = build_context(self.config(Path(raw)), lambda request: True)
            unwired = [f.name for f in fields(context) if getattr(context, f.name) is None]
            self.assertEqual(unwired, [], "AgentContext fields left unwired by build_context")

    def test_everything_persisted_lands_in_the_given_data_dir(self) -> None:
        """Nothing this orchestrator writes may escape into the process-wide data
        directory.

        Written as a sweep rather than a list of the known stores, because the failure
        recurs by ADDITION: someone adds the next persisted thing, reaches for
        `load_config().data_dir` like the line above it, and it silently shares state with
        every other orchestrator. That is how traces from a test run ended up in the live
        `.agent_data`, and how a tier one test marked broken stayed broken for the next.
        """
        from laptop_agent.config import load_config

        shared = load_config().data_dir
        listing = lambda: set(shared.rglob("*")) if shared.exists() else set()
        before = listing()

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            orchestrator = self.build(root)
            # A handful of turns that persist something: a trace each, plus memory.
            asyncio.run(orchestrator.handle("remember name = Ada"))
            asyncio.run(orchestrator.handle("reminder add 2026-12-25 07:30 open presents"))
            orchestrator.model_status.record("ultra", False, reason="broken", detail="retired")

            escaped = listing() - before
            self.assertEqual(
                escaped,
                set(),
                "these were written outside the orchestrator's own data_dir: "
                + repr(sorted(str(path) for path in escaped)),
            )
            # And they really did land in the directory it was given.
            self.assertTrue((root / "traces.json").exists(), "no trace was recorded at all")
            self.assertTrue((root / "model_status.json").exists())

    def test_remember_and_memory(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("remember name = Ada"))
            self.assertTrue(result.ok)
            memory = asyncio.run(orchestrator.handle("memory"))
            self.assertEqual(memory.data["memory"]["profile"]["name"], "Ada")

    def test_forget_removes_a_remembered_fact(self) -> None:
        """Anything it was told, it could never be told to drop: there was no `forget`, so a
        wrong answer or a stray write stayed in "what do you remember about me?" forever."""
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            asyncio.run(orchestrator.handle("remember name = Ada"))
            asyncio.run(orchestrator.handle("remember favourite editor = neovim"))

            gone = asyncio.run(orchestrator.handle("forget favourite editor"))
            self.assertTrue(gone.ok, gone.message)

            memory = asyncio.run(orchestrator.handle("memory"))
            profile = memory.data["memory"]["profile"]
            self.assertNotIn("favourite editor", profile)
            self.assertEqual(profile["name"], "Ada", "forgetting one fact dropped another")

    def test_forget_matches_however_the_key_was_written(self) -> None:
        """`remember` stores whatever shape the phrasing produced — "favourite editor" from
        one sentence, "favorite_color" from another — so forgetting matches on the words."""
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            asyncio.run(orchestrator.handle("remember favorite_color = teal"))
            gone = asyncio.run(orchestrator.handle("forget my favorite color"))
            self.assertTrue(gone.ok, gone.message)
            memory = asyncio.run(orchestrator.handle("memory"))
            self.assertEqual(memory.data["memory"]["profile"], {})

    def test_forgetting_something_unknown_says_what_is_stored(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            asyncio.run(orchestrator.handle("remember name = Ada"))
            missing = asyncio.run(orchestrator.handle("forget shoe size"))
            self.assertFalse(missing.ok)
            self.assertIn("name", missing.message)

    def test_forget_knowledge_still_clears_the_index(self) -> None:
        """`forget <key>` is handled in _dispatch_meta, which runs before the knowledge
        dispatcher — it must not swallow `forget knowledge`."""
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            orchestrator.context.knowledge.add("note.md", "The approval gate stops risky actions.")
            cleared = asyncio.run(orchestrator.handle("forget knowledge"))
            self.assertTrue(cleared.ok, cleared.message)
            self.assertIn("removed", cleared.data)
            self.assertEqual(orchestrator.context.knowledge.list_documents(), [])

    def test_many_remembered_facts_are_listed_not_run_together(self) -> None:
        """ "Here's what I remember: a = 1, b = 2, …" stopped being readable past a few
        facts, and it is read aloud in voice mode too."""
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            for key, value in (
                ("name", "Ada"),
                ("favorite_color", "teal"),
                ("favorite_language", "Python"),
                ("favourite editor", "neovim"),
            ):
                asyncio.run(orchestrator.handle(f"remember {key} = {value}"))
            message = orchestrator._humanize(asyncio.run(orchestrator.handle("memory")))
            self.assertIn("favorite color", message, "the underscore should not be read aloud")
            self.assertEqual(message.count("- **"), 4, message)
            self.assertNotIn(" = ", message)

    def test_arranging_windows_by_voice_phrasing(self) -> None:
        """Said out loud it arrives as "left side WhatsApp right side Chrome", so the
        placements are parsed from the whole command rather than by the router."""
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            backend = orchestrator.context.windows._backend
            result = asyncio.run(orchestrator.handle("window left side whatsapp right side chrome"))
            self.assertTrue(result.ok, result.message)
            self.assertEqual([p[0] for p in backend.placed], [101, 202])
            self.assertEqual(backend.placed[0][1:], (0, 0, 960, 1040))

    def test_asking_to_arrange_nothing_explains_the_options(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("window"))
            self.assertIn("left", result.message.lower())

    def test_search_files(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "note.md").write_text("hello agent\n", encoding="utf-8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"search files agent {root}"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["matches"][0]["line"], 1)

    def test_search_files_keeps_a_query_of_several_words(self) -> None:
        # Split at the first space, "find the readme in this folder" searched for "the" in a
        # folder called "readme ." and answered that it did not exist.
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "my notes"
            root.mkdir()
            (root / "note.md").write_text("see the readme first\nthe other line\n", encoding="utf-8")
            orchestrator = self.build(Path(raw) / "data")
            for said in (f"search files the readme {root}", f'search files "the readme" {root}'):
                with self.subTest(said):
                    result = asyncio.run(orchestrator.handle(said))
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual([match["line"] for match in result.data["matches"]], [1])
            # A folder that is not there is still named as itself, not with the query's words.
            missing = asyncio.run(orchestrator.handle(f"search files the readme {root / 'gone'}"))
            self.assertFalse(missing.ok)
            self.assertTrue(missing.message.endswith(f"does not exist: {(root / 'gone').resolve()}"), missing.message)

    def test_summarize_file_command(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "doc.txt"
            doc.write_text(
                "The agent reads files. The agent summarizes files offline. "
                "Offline summaries protect privacy for the user.",
                encoding="utf-8",
            )
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"summarize file {doc}"))
            self.assertTrue(result.ok)
            self.assertTrue(result.data["summary"])

    def test_convert_file_command(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            src = root / "in.md"
            dst = root / "out.txt"
            src.write_text("hello", encoding="utf-8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"convert file {src} to {dst}"))
            self.assertTrue(result.ok)
            self.assertTrue(dst.exists())

    def test_organize_folder_preview_command(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "a.pdf").write_text("x", encoding="utf-8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"organize folder {root}"))
            self.assertTrue(result.ok)
            self.assertEqual(len(result.data["planned"]), 1)
            self.assertTrue((root / "a.pdf").exists())

    def test_ocr_image_command(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            image = root / "scan.png"
            image.write_bytes(b"\x89PNG\r\n")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"ocr image {image}"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["text"], "ocr-text::scan.png")

    def test_transcribe_command(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            clip = root / "memo.mp3"
            clip.write_bytes(b"ID3")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"transcribe {clip}"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["text"], "transcript::memo.mp3")
            self.assertEqual(result.data["kind"], "audio")

    def test_every_command_that_reads_a_named_file_asks_before_a_hosted_engine_gets_it(self) -> None:
        """The app's own wiring, so a TranscribeTool built without the gate fails here too.
        Each of these used to send the file to NVIDIA with no card."""
        from unittest.mock import patch

        import laptop_agent.tools.transcribe as transcribe_module
        from laptop_agent.safety import ApprovalDenied, RiskLevel

        sent: list[str] = []
        stubs = {
            "_riva_available": lambda: True,
            "_riva_asr_backend": lambda t: sent.append(t.name) or {"text": "x"},
            "_parse_available": lambda: True,
            "_nemotron_parse_ocr_backend": lambda t: sent.append(t.name) or "x",
        }
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "memo.wav").write_bytes(b"RIFF")
            (root / "scan.png").write_bytes(b"\x89PNG")
            asked: list = []
            context = build_context(self.config(root / "data"), lambda request: asked.append(request) or False)
            orchestrator = AgentOrchestrator(context, Planner(HeuristicPlannerProvider()), data_dir=root / "data")
            commands = [
                f"transcribe {root / 'memo.wav'}",
                f"ocr {root / 'scan.png'}",
                f"ocr image {root / 'scan.png'}",
                f"extract text {root / 'memo.wav'}",
                f"extract text {root / 'scan.png'}",
                f"index file {root / 'scan.png'}",
                f"process file {root / 'scan.png'}",
                f"process file {root / 'memo.wav'}",
            ]
            with patch.dict("os.environ", {"LAPTOP_AGENT_STT": "auto", "LAPTOP_AGENT_OCR": "auto"}):
                with patch.multiple(transcribe_module, **stubs):
                    for command in commands:
                        with self.subTest(command=command):
                            before = len(asked)
                            with self.assertRaises(ApprovalDenied):
                                asyncio.run(orchestrator.handle(command))
                            self.assertEqual(len(asked), before + 1)
                            self.assertEqual(asked[-1].risk, RiskLevel.HIGH)
                            self.assertTrue(asked[-1].action.startswith("Send "), asked[-1].action)
            self.assertEqual(sent, [], "a file was uploaded although the card was declined")

    def test_transcribe_rejects_non_media(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "notes.txt"
            doc.write_text("hello", encoding="utf-8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"transcribe {doc}"))
            self.assertFalse(result.ok)

    def test_summarize_image_uses_ocr(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            image = root / "poster.png"
            image.write_bytes(b"\x89PNG")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"summarize file {image}"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["extracted_from"], "ocr")
            self.assertTrue(result.data["summary"])

    def test_extract_text_unified_for_image(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            image = root / "card.jpg"
            image.write_bytes(b"\xff\xd8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"extract text {image}"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["text"], "ocr-text::card.jpg")

    def test_extract_text_unified_for_document(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "doc.txt"
            doc.write_text("plain content", encoding="utf-8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"extract text {doc}"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["text"], "plain content")

    def test_read_screen_uses_vision_when_available(self) -> None:
        from laptop_agent.planner.core import Planner as _Planner

        class FakeVision:
            def describe_image(self, path, prompt, model=None):
                return "I see a code editor with a Python file open."

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            orchestrator.vision_planner = _Planner(FakeVision())
            result = asyncio.run(orchestrator.handle("look at my screen and tell me"))
            self.assertTrue(result.ok)
            self.assertIn("code editor", result.message)
            self.assertTrue(result.data.get("vision"))

    def test_describe_image_uses_vision(self) -> None:
        from laptop_agent.planner.core import Planner as _Planner

        class FakeVision:
            def describe_image(self, path, prompt, model=None):
                return "A photo of a receipt."

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            img = root / "pic.png"
            img.write_bytes(b"\x89PNG")
            orchestrator = self.build(root / "d")
            orchestrator.vision_planner = _Planner(FakeVision())
            result = asyncio.run(orchestrator.handle(f"describe image {img}"))
            self.assertTrue(result.ok)
            self.assertEqual(result.message, "A photo of a receipt.")

    def test_read_screen_captures_and_ocrs(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("read screen"))
            self.assertTrue(result.ok)
            self.assertIn("ocr-text::", result.data["ocr_text"])
            self.assertTrue(result.data["screenshot"])

    def test_multi_records_task_dashboard(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("multi help ;; memory ;; read file missing.txt"))
            self.assertFalse(result.ok)
            self.assertEqual(result.data["dashboard"]["task_count"], 3)
            self.assertTrue(result.data["dashboard"]["retry_available"])
            dash = asyncio.run(orchestrator.handle("tasks"))
            self.assertTrue(dash.ok)
            self.assertIn("multi retry failed", dash.message)
            self.assertEqual(dash.data["dashboard"]["run"], 1)
            self.assertEqual(dash.data["dashboard"]["task_count"], 3)

    def test_multi_retry_failed_without_run_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("multi retry failed"))
            self.assertFalse(result.ok)
            self.assertIn("No task run", result.message)

    def test_multi_retry_failed_reruns_failed_commands(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            first = asyncio.run(orchestrator.handle("multi help ;; read file missing.txt"))
            self.assertFalse(first.ok)
            self.assertEqual(first.data["dashboard"]["failed_commands"], ["read file missing.txt"])
            retry = asyncio.run(orchestrator.handle("multi retry failed"))
            self.assertFalse(retry.ok)
            self.assertEqual(retry.data["dashboard"]["retry_of"], 1)
            self.assertEqual(retry.data["dashboard"]["task_count"], 1)
            self.assertEqual(retry.data["results"][0]["command"], "read file missing.txt")

    def test_workflow_runs_steps_sequentially(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("workflow memory ;; tasks"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["workflow"]["step_count"], 2)
            self.assertEqual(result.data["workflow"]["failed_count"], 0)
            status = asyncio.run(orchestrator.handle("workflow status"))
            self.assertTrue(status.ok)
            self.assertEqual(status.data["workflow"]["run"], 1)

    def test_workflow_stops_on_failure_and_retries(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            missing = root / "missing.txt"
            existing = root / "ok.txt"
            existing.write_text("hello", encoding="utf-8")
            orchestrator = self.build(root / "data")
            first = asyncio.run(orchestrator.handle(f"workflow read file {missing} ;; read file {existing}"))
            self.assertFalse(first.ok)
            self.assertEqual(first.data["workflow"]["stopped_at"], 0)
            self.assertEqual(len(first.data["results"]), 1)

            missing.write_text("now exists", encoding="utf-8")
            retry = asyncio.run(orchestrator.handle("workflow retry failed"))
            self.assertTrue(retry.ok)
            self.assertEqual(retry.data["workflow"]["step_count"], 2)

    def test_summarize_auto_indexes_for_recall(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "spec.txt"
            doc.write_text(
                "The Helios payment gateway processes transactions through a sharded ledger. "
                "It guarantees idempotency with request keys and reconciles nightly against the bank feed. "
                "Latency targets are under fifty milliseconds at the ninety-ninth percentile for authorizations.",
                encoding="utf-8",
            )
            orchestrator = self.build(root / "data")
            summary = asyncio.run(orchestrator.handle(f"summarize file {doc}"))
            self.assertTrue(summary.ok)
            self.assertTrue(summary.data.get("indexed"))
            recalled = asyncio.run(orchestrator.handle("recall Helios payment gateway"))
            self.assertTrue(recalled.data["results"])

    def test_index_and_recall_document(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "report.txt"
            doc.write_text("The migration plan covers database sharding and rollback safety.", encoding="utf-8")
            orchestrator = self.build(root / "data")
            indexed = asyncio.run(orchestrator.handle(f"index file {doc}"))
            self.assertTrue(indexed.ok)
            recalled = asyncio.run(orchestrator.handle("recall database sharding"))
            self.assertTrue(recalled.ok)
            self.assertTrue(recalled.data["results"])
            self.assertIn("sharding", recalled.data["results"][0]["snippet"].lower())

    def test_ask_file_answers_from_document(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "runbook.txt"
            doc.write_text(
                "Payment retries use idempotency keys. Daily reconciliation compares ledger entries with bank feeds.",
                encoding="utf-8",
            )
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"ask file {doc} about retries"))
            self.assertTrue(result.ok)
            self.assertIn("idempotency", result.data["answer"])

    def test_ask_knowledge_answers_from_index(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "runbook.txt"
            doc.write_text(
                "Payment retries use idempotency keys. Daily reconciliation compares ledger entries with bank feeds.",
                encoding="utf-8",
            )
            orchestrator = self.build(root / "data")
            asyncio.run(orchestrator.handle(f"index file {doc}"))
            result = asyncio.run(orchestrator.handle("ask knowledge payment retries"))
            self.assertTrue(result.ok)
            self.assertIn("idempotency", result.data["answer"])
            self.assertEqual(result.data["sources"], [str(doc)])

    def test_natural_language_ask_file_uses_planner(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "runbook.txt"
            doc.write_text("Payment retries use idempotency keys.", encoding="utf-8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"what does {doc} say about retries"))
            self.assertTrue(result.ok)
            self.assertIn("planner", result.data)
            self.assertIn("idempotency", result.message)

    def test_index_image_uses_ocr_then_recall(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            image = root / "card.png"
            image.write_bytes(b"\x89PNG")
            orchestrator = self.build(root / "data")
            asyncio.run(orchestrator.handle(f"index file {image}"))
            recalled = asyncio.run(orchestrator.handle("recall card"))
            self.assertTrue(recalled.ok)
            self.assertTrue(recalled.data["results"])

    def test_knowledge_list_and_forget(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "a.txt"
            doc.write_text("indexable content here", encoding="utf-8")
            orchestrator = self.build(root / "data")
            asyncio.run(orchestrator.handle(f"index file {doc}"))
            listed = asyncio.run(orchestrator.handle("knowledge list"))
            self.assertEqual(len(listed.data["documents"]), 1)
            doc_id = listed.data["documents"][0]["id"]
            forgotten = asyncio.run(orchestrator.handle(f"knowledge forget {doc_id}"))
            self.assertTrue(forgotten.data["removed"])

    def test_knowledge_stats_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "a.txt"
            export_path = root / "knowledge.md"
            doc.write_text("indexable content about local memory", encoding="utf-8")
            orchestrator = self.build(root / "data")
            asyncio.run(orchestrator.handle(f"index file {doc}"))
            stats = asyncio.run(orchestrator.handle("knowledge stats"))
            self.assertTrue(stats.ok)
            self.assertEqual(stats.data["stats"]["document_count"], 1)
            exported = asyncio.run(orchestrator.handle(f"knowledge export {export_path}"))
            self.assertTrue(exported.ok)
            self.assertTrue(export_path.exists())
            self.assertIn("a.txt", export_path.read_text(encoding="utf-8"))

    def test_natural_language_knowledge_export_uses_planner(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "a.txt"
            export_path = root / "knowledge.md"
            doc.write_text("indexable content about local memory", encoding="utf-8")
            orchestrator = self.build(root / "data")
            asyncio.run(orchestrator.handle(f"index file {doc}"))
            result = asyncio.run(orchestrator.handle(f"export knowledge to {export_path}"))
            self.assertTrue(result.ok)
            self.assertIn("planner", result.data)
            self.assertTrue(export_path.exists())

    def test_research_command_summarizes_and_indexes(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("research distributed systems"))
            self.assertTrue(result.ok)
            self.assertTrue(result.data["summary"])
            self.assertEqual(len(result.data["sources"]), 2)
            self.assertTrue(result.data["indexed"]["ok"])
            recalled = asyncio.run(orchestrator.handle("recall distributed"))
            self.assertTrue(recalled.data["results"])

    def test_research_report_command_returns_markdown_and_indexes(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("research report distributed systems"))
            self.assertTrue(result.ok)
            self.assertIn("# Research Report: distributed systems", result.data["report"])
            self.assertTrue(result.data["indexed"]["ok"])
            recalled = asyncio.run(orchestrator.handle("recall research report distributed systems"))
            self.assertTrue(recalled.data["results"])

    def test_save_research_report_to_file(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            orchestrator = self.build(root / "data")
            dest = root / "distributed-report.md"
            result = asyncio.run(orchestrator.handle(f"save research report distributed systems to {dest}"))
            self.assertTrue(result.ok)
            self.assertTrue(dest.exists())
            self.assertIn("# Research Report: distributed systems", dest.read_text(encoding="utf-8"))
            self.assertEqual(result.data["saved"]["destination"], str(dest.resolve()))

    def test_save_research_report_to_obsidian(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "data" / "vault").mkdir(parents=True)
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle("save research report distributed systems to obsidian"))
            self.assertTrue(result.ok)
            self.assertEqual(
                result.data["saved"]["rel"].replace("\\", "/"),
                "Research Reports/Research Report - distributed systems.md",
            )

    def test_natural_language_research_uses_planner(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("look into quantum computing"))
            self.assertTrue(result.ok)
            self.assertIn("planner", result.data)
            self.assertEqual(result.data["topic"], "quantum computing")

    def test_web_search_command(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("web search python asyncio"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["results"][0]["url"], "https://example.com/1")
            self.assertEqual(result.data["query"], "python asyncio")

    def test_natural_language_web_search_uses_planner(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("search the web for tide times"))
            self.assertTrue(result.ok)
            self.assertIn("planner", result.data)
            self.assertEqual(result.data["query"], "tide times")

    def test_tasks_without_runs(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("tasks"))
            self.assertTrue(result.ok)
            self.assertIsNone(result.data["dashboard"])

    def test_reminder_flow(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            added = asyncio.run(orchestrator.handle("reminder add 2026-06-10 09:00 Call Alex"))
            self.assertTrue(added.ok)
            self.assertEqual(added.data["reminder"]["message"], "Call Alex")
            due = asyncio.run(orchestrator.handle("reminders due"))
            self.assertTrue(due.ok)
            self.assertEqual(due.data["reminders"][0]["message"], "Call Alex")
            done = asyncio.run(orchestrator.handle("reminder done 1"))
            self.assertTrue(done.data["completed"])
            due_again = asyncio.run(orchestrator.handle("reminders due"))
            self.assertEqual(due_again.data["reminders"], [])

    def test_run_command_returns_terminal_output(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("run command echo hello"))
            self.assertTrue(result.ok)
            self.assertIn("ran::echo hello", result.data["stdout"])

    def test_run_command_with_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            work = root / "work"
            work.mkdir()
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"run command in {work} :: echo hello"))
            self.assertTrue(result.ok)
            self.assertIn("::in::work", result.data["stdout"])

    def test_briefing_combines_local_status(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            asyncio.run(orchestrator.handle("reminder add 2026-06-10 09:00 Call Alex"))
            result = asyncio.run(orchestrator.handle("briefing"))
            self.assertTrue(result.ok)
            self.assertIn("Your briefing for", result.message)
            self.assertIn("- Due: Call Alex", result.message)
            self.assertEqual(result.data["due_reminders"][0]["message"], "Call Alex")
            self.assertIn("metrics", result.data)

    def test_autopilot_runs_safe_plan(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("autopilot daily briefing"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["autopilot"]["status"], "ok")
            self.assertGreaterEqual(result.data["autopilot"]["ok_count"], 1)
            status = asyncio.run(orchestrator.handle("autopilot status"))
            self.assertTrue(status.ok)
            self.assertEqual(status.data["autopilot"]["run"], 1)

    def test_autopilot_blocks_supervised_steps(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("autopilot workflow briefing ;; run command echo hello"))
            self.assertFalse(result.ok)
            self.assertEqual(result.data["autopilot"]["blocked_count"], 1)
            blocked = [step for step in result.data["autopilot"]["steps"] if step["status"] == "blocked"]
            self.assertEqual(blocked[0]["command"], "run command echo hello")

    def test_autonomous_agent_runs_to_completion(self) -> None:
        class ScriptedProvider:
            def __init__(self):
                self.calls = 0

            def answer(self, text, memory_profile, model=None, history=None):
                self.calls += 1
                if self.calls == 1:
                    return "THOUGHT: check what I know\nACTION: knowledge stats"
                return "THOUGHT: done\nFINAL: Checked the knowledge base; it is ready."

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            orchestrator.smart_planner = Planner(ScriptedProvider())
            result = asyncio.run(orchestrator.handle("agent run check my knowledge base"))
            self.assertTrue(result.ok)
            self.assertIn("knowledge base", result.message)
            self.assertEqual(result.data["agent"]["status"], "ok")
            self.assertEqual(result.data["agent"]["ok_count"], 1)
            self.assertEqual(result.data["steps"][0]["command"], "knowledge stats")

            last = asyncio.run(orchestrator.handle("agent last"))
            self.assertTrue(last.ok)
            self.assertEqual(last.data["agent"]["run"], 1)

    def test_autonomous_agent_sees_the_session_context(self) -> None:
        # "build an ERD for this" after a schema answer must reach the reasoning model with
        # that schema in the prompt, so it answers instead of scanning the filesystem.
        class ScriptedProvider:
            def __init__(self):
                self.prompts = []

            def answer(self, text, memory_profile, model=None, history=None, max_tokens=900):
                self.prompts.append(text)
                return "THOUGHT: it is in the conversation\nFINAL: erDiagram USERS ||--o{ ORDERS : places"

        schema = "## Action plan\n1. Create `users` (id UUID PK).\n2. Create `orders` (buyer_id FK users).\n3. Create `order_items`."
        history = [{"role": "user", "text": "design a marketplace schema"}, {"role": "assistant", "text": schema}]
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            brain = ScriptedProvider()
            orchestrator.smart_planner = Planner(brain)
            result = asyncio.run(orchestrator.run_agent("build an ERD for this", history=history))
            self.assertTrue(result.ok)
            self.assertIn("erDiagram", result.message)
            self.assertEqual(result.data["steps"], [])
            self.assertIn("order_items", brain.prompts[0])
            self.assertIn("most likely means J.A.R.V.I.S's reply in turn 2", brain.prompts[0])
            # The command path carries the same context.
            result = asyncio.run(orchestrator.handle("agent run build an ERD for this", history=history))
            self.assertTrue(result.ok)
            self.assertIn("order_items", brain.prompts[-1])

    def test_advisor_sees_the_session_context(self) -> None:
        class Brain:
            def __init__(self):
                self.prompts = []

            def answer(self, text, memory_profile, model=None, history=None, max_tokens=900):
                self.prompts.append(text)
                return "## Recommendation\nOption B."

        history = [
            {"role": "user", "text": "pick a DB"},
            {"role": "assistant", "text": "Option A Postgres, Option B MySQL"},
        ]
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            brain = Brain()
            orchestrator.smart_planner = Planner(brain)
            result = asyncio.run(orchestrator.handle("solve is option B safer for this?", history=history))
            self.assertTrue(result.ok)
            self.assertIn("Option B MySQL", brain.prompts[0])

    def test_chat_decision_without_text_is_answered_by_the_fast_tier(self) -> None:
        # The router may defer a follow-up to the answerer (action=chat, response=null);
        # that must produce a reply, not be recorded as a dead fast endpoint.
        class Provider:
            def __init__(self):
                self.answers = 0

            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.9, explanation="follow-up", response=None)

            def answer(self, text, memory_profile, model=None, history=None):
                self.answers += 1
                return "Here is the ERD from the schema above."

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            provider = Provider()
            orchestrator.planner = Planner(provider)
            result = asyncio.run(orchestrator.handle("build an erd for this", history=[{"role": "user", "text": "x"}]))
            self.assertTrue(result.ok)
            self.assertEqual(result.message, "Here is the ERD from the schema above.")
            self.assertEqual(result.data["planner"]["model"], "fast")
            self.assertEqual(provider.answers, 1)
            self.assertTrue(orchestrator.model_status.should_attempt("fast"))

    def test_autonomous_agent_without_llm_fails_clearly(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))  # heuristic planner only — no answer()
            result = asyncio.run(orchestrator.handle("agent run do something"))
            self.assertFalse(result.ok)
            self.assertIn("reasoning model", result.message.lower())

    def test_needs_fresh_info_detection(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            for q in [
                "did the iran war end?",
                "what's the latest on the election",
                "who won the 2026 finals",
                "is the bridge still closed",
                "update on the ceasefire",
                # A rate moves daily; a model has only an old one.
                "convert 100 usd to inr",
                "how much is 50 euros in dollars",
                "20 pounds in rupees",
            ]:
                self.assertTrue(o._needs_fresh_info(q), q)
            for q in [
                "what is 2 + 2",
                "write a poem about the sea",
                "define entropy",
                "convert 5 pounds to kg",
                "i saved 20 dollars",
            ]:
                self.assertFalse(o._needs_fresh_info(q), q)

    def test_fresh_question_answers_from_web(self) -> None:
        class DualProvider:
            def __init__(self):
                self.saw_web = False

            def answer(self, text, memory_profile, model=None, history=None):
                if "WEB SEARCH RESULTS" in text:
                    self.saw_web = True
                    return "As of today, a ceasefire holds. [1]"
                return "(generic non-web reply)"

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            provider = DualProvider()
            orchestrator.smart_planner = Planner(provider)
            result = asyncio.run(orchestrator.handle("did the iran war end?"))
            self.assertTrue(result.ok)
            self.assertTrue(result.data.get("grounded"))
            self.assertTrue(provider.saw_web)
            self.assertEqual(len(result.data["sources"]), 2)
            self.assertIn("Sources", result.message)
            self.assertIn("https://example.com/1", result.message)

    def test_non_fresh_question_skips_web(self) -> None:
        class DualProvider:
            def __init__(self):
                self.saw_web = False

            def answer(self, text, memory_profile, model=None, history=None):
                if "WEB SEARCH RESULTS" in text:
                    self.saw_web = True
                return "a calm poem about waves"

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            provider = DualProvider()
            orchestrator.smart_planner = Planner(provider)
            result = asyncio.run(orchestrator.handle("write a poem about the sea"))
            self.assertTrue(result.ok)
            self.assertFalse(provider.saw_web)
            self.assertNotIn("grounded", result.data)

    def test_fresh_question_warns_when_no_llm_to_ground(self) -> None:
        # Heuristic-only build (no answer()): a time-sensitive question can't be grounded,
        # so the reply should carry an honest "may be out of date" warning rather than
        # sound confident.
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            # Not phrased as news: that now routes to the news feed, which is a different
            # path. This test is about the warning when a fresh answer cannot be grounded.
            result = asyncio.run(orchestrator.handle("what is the current status of the merger"))
            self.assertTrue(result.ok)
            self.assertTrue(result.data.get("stale_warning"))
            self.assertIn("out of date", result.message.lower())

    def test_schedule_add_list_and_run_due(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            added = asyncio.run(orchestrator.handle("schedule every 30 minutes :: briefing"))
            self.assertTrue(added.ok)
            self.assertEqual(added.data["job"]["kind"], "command")
            self.assertEqual(added.data["job"]["spec"], "briefing")

            listed = asyncio.run(orchestrator.handle("schedule list"))
            self.assertEqual(len(listed.data["jobs"]), 1)

            # A brand-new interval job is immediately due, so run-due should fire it once.
            ran = asyncio.run(orchestrator.handle("schedule run due"))
            self.assertTrue(ran.ok)
            self.assertEqual(len(ran.data["ran"]), 1)
            self.assertEqual(ran.data["ran"][0]["status"], "ok")

            removed = asyncio.run(orchestrator.handle("schedule remove 1"))
            self.assertTrue(removed.ok)
            self.assertEqual(asyncio.run(orchestrator.handle("schedule list")).data["jobs"], [])

    def test_schedule_rejects_bad_expression(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            bad = asyncio.run(orchestrator.handle("schedule briefing"))  # missing '::'
            self.assertFalse(bad.ok)
            self.assertIn("::", bad.message)

    def test_webcam_capture_falls_back_to_ocr(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))  # no vision planner; fake OCR returns text
            result = asyncio.run(orchestrator.handle("look at webcam"))
            # The injected webcam backend writes a frame; with no vision model the orchestrator
            # falls back to OCR, which (in tests) returns text — so the run succeeds with the frame.
            self.assertTrue(result.ok)
            self.assertIn("webcam", result.data)
            self.assertIn("ocr-text", result.data.get("ocr_text", ""))

    def test_natural_language_reminder_uses_planner(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("remind me to call Alex at 2026-06-20 09:00"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["reminder"]["message"], "call Alex")

    def test_routed_command_is_humanized_locally(self) -> None:
        from laptop_agent.planner.core import PlanDecision

        class RoutingProvider:
            def plan(self, text, available_commands, memory_profile):
                return PlanDecision(action="command", command="memory", confidence=0.9, explanation="route")

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            asyncio.run(orchestrator.handle("remember my name is Ada"))
            orchestrator.planner = Planner(RoutingProvider())
            result = asyncio.run(orchestrator.handle("what do you remember about me"))
            self.assertIn("Ada", result.message)
            self.assertIn("Here's what I remember", result.message)
            self.assertIn("planner", result.data)

    def test_email_digest_summarizes_via_llm(self) -> None:
        from laptop_agent.planner.core import PlanDecision, Planner
        from laptop_agent.tools.base import ToolResult

        class FakeEmail:
            def search_inbox(self, query="UNSEEN", limit=10):
                return ToolResult.success(
                    "Found 2 email message(s).",
                    messages=[
                        {"from": "LinkedIn", "subject": "Job at IBM", "snippet": "match"},
                        {"from": "Google", "subject": "Security alert", "snippet": "sign-in"},
                    ],
                )

        class DigestProvider:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.5, explanation="x", response="ok")

            def answer(self, text, memory_profile, model=None, history=None):
                return "You have 2 unread: 1 job alert, 1 security alert."

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            object.__setattr__(orchestrator.context, "email", FakeEmail())
            orchestrator.planner = Planner(DigestProvider())
            result = asyncio.run(orchestrator.handle("email digest"))
            self.assertTrue(result.ok)
            self.assertIn("job alert", result.message)
            self.assertTrue(result.data.get("digest"))

    def test_email_digest_empty_inbox(self) -> None:
        from laptop_agent.tools.base import ToolResult

        class EmptyEmail:
            def search_inbox(self, query="UNSEEN", limit=10):
                return ToolResult.success("Found 0 email message(s).", messages=[])

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            object.__setattr__(orchestrator.context, "email", EmptyEmail())
            result = asyncio.run(orchestrator.handle("summarize my inbox"))
            self.assertTrue(result.ok)
            self.assertIn("caught up", result.message)

    def test_humanize_formats_email_messages(self) -> None:
        from laptop_agent.tools.base import ToolResult

        result = ToolResult.success(
            "Found 2 email message(s).",
            messages=[
                {
                    "from": "LinkedIn <jobs@linkedin.com>",
                    "subject": "Software Developer at IBM",
                    "snippet": "Jobs that match you",
                },
                {"from": "Google <no-reply@google.com>", "subject": "Security alert", "snippet": "New sign-in"},
            ],
        )
        human = AgentOrchestrator._humanize(result)
        self.assertIn("LinkedIn", human)
        self.assertIn("Software Developer at IBM", human)
        self.assertNotIn("{", human)  # no raw JSON

    def test_planner_recursion_is_bounded(self) -> None:
        from laptop_agent.planner.core import PlanDecision

        class LoopingProvider:
            def plan(self, text, available_commands, memory_profile):
                return PlanDecision(
                    action="command", command="totally unknown command", confidence=0.9, explanation="loop"
                )

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            orchestrator.planner = Planner(LoopingProvider())
            result = asyncio.run(orchestrator.handle("do something vague"))
            self.assertTrue(result.ok)

    def test_natural_language_summarize_uses_planner(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            doc = root / "doc.txt"
            doc.write_text("Sentence one here. Sentence two here. Sentence three here.", encoding="utf-8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"summarize the file {doc}"))
            self.assertTrue(result.ok)
            self.assertIn("planner", result.data)

    def test_email_parse_failure(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("email hello"))
            self.assertFalse(result.ok)

    def test_email_oauth_status(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("email oauth status"))
            self.assertTrue(result.ok)
            self.assertIn("gmail", result.data["providers"])

    def test_email_token_status(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("email tokens status"))
            self.assertTrue(result.ok)
            self.assertIn("vault", result.data)

    def test_email_api_search_without_token_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("email api search gmail invoice"))
            self.assertFalse(result.ok)
            self.assertIn("OAuth token", result.message)

    def test_email_oauth_refresh_without_token_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("email oauth refresh gmail"))
            self.assertFalse(result.ok)
            self.assertIn("OAuth token", result.message)

    def test_email_api_draft_without_token_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("email api draft gmail to ada@example.com subject Hi body Hello"))
            self.assertFalse(result.ok)
            self.assertIn("OAuth token", result.message)

    def test_email_api_send_without_token_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("email api send outlook to ada@example.com subject Hi body Hello"))
            self.assertFalse(result.ok)
            self.assertIn("OAuth token", result.message)

    def test_audit_command_returns_events(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("audit"))
            self.assertTrue(result.ok)
            self.assertIn("events", result.data)

    def test_agents_command_returns_control_room(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("agents"))
            self.assertTrue(result.ok)
            room = result.data["control_room"]
            self.assertGreaterEqual(room["summary"]["available"], 1)
            self.assertTrue(any(agent["id"] == "research" for agent in room["agents"]))

    def test_agent_detail_command(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("agent files"))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["agent"]["id"], "files")

    def test_natural_language_remember_uses_planner(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("please remember my name is Ada"))
            self.assertTrue(result.ok)
            self.assertIn("planner", result.data)
            memory = asyncio.run(orchestrator.handle("memory"))
            self.assertEqual(memory.data["memory"]["profile"]["name"], "Ada")

    def test_direct_remember_understands_natural_profile_field(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            result = asyncio.run(orchestrator.handle("remember my name is Ada"))
            self.assertTrue(result.ok)
            memory = asyncio.run(orchestrator.handle("memory"))
            self.assertEqual(memory.data["memory"]["profile"]["name"], "Ada")

    def test_natural_language_file_search_uses_planner(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "note.md").write_text("hello agent\n", encoding="utf-8")
            orchestrator = self.build(root / "data")
            result = asyncio.run(orchestrator.handle(f"find agent in {root}"))
            self.assertTrue(result.ok)
            self.assertIn("planner", result.data)
            self.assertEqual(result.data["matches"][0]["line"], 1)

    def test_complexity_escalates_logic_and_puzzles(self) -> None:
        for text in (
            "You have 8 and 5 liter jugs; how do you measure exactly 4 liters?",
            "What is 37 x 48? Show your reasoning.",
            "Find the flaw in this claim: correlation always proves causation.",
            "solve this riddle for me",
        ):
            self.assertEqual(AgentOrchestrator._complexity(text), 2, text)  # reasoning tier
        self.assertEqual(AgentOrchestrator._complexity("hey there"), 0)  # small talk stays simple

    def test_complexity_keeps_topic_words_on_fast(self) -> None:
        # docs/evals/tier_outcome_labels.md: the fast model answered these well, so they stay on it.
        for text in (
            "explain what a vpn is",
            "compare tea and coffee for caffeine",
            "design a birthday card message for my mom",
            "give me a study plan for the weekend",
            "what are the pros and cons of renting",
            "prove that the square root of 2 is irrational",
            "derive the quadratic formula",
            "what is clean architecture",
        ):
            self.assertEqual(AgentOrchestrator._complexity(text), 0, text)
        for text in (
            "a snail climbs 3 m and slips 2 m each night; how many days, and why?",
            "write code for a thread-safe queue",
            "debug this segfault in my parser",
        ):
            self.assertEqual(AgentOrchestrator._complexity(text), 1, text)

    def test_ask_knowledge_shows_the_answer_not_a_count(self) -> None:
        # _humanize only runs for planner-routed commands, so typing the command directly
        # displayed "Answered from 6 indexed source(s)." and nothing else.
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.context.knowledge.add("notes", "The approval gate stops risky actions before they run.")
            result = asyncio.run(o.handle("ask knowledge what stops risky actions"))
            self.assertTrue(result.ok)
            self.assertIn("approval gate", result.message.lower())
            self.assertNotIn("indexed source(s).", result.message)
            self.assertIn("notes", result.message)

    def test_a_question_does_not_become_an_action(self) -> None:
        # Reported: "how do I start the app in a browser tab" came back as
        # `open url http://localhost:3000` — a port nobody mentioned. The approval gate
        # caught it, but a question should never become an action.
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            invented = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="open url http://localhost:3000",
            )
            fixed = o._repair_target_command("how do I start the app in a browser tab", invented, [])
            self.assertTrue(fixed.is_chat)

    def test_a_target_the_user_named_still_runs(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            for text, command in (
                ("open youtube", "open url https://www.youtube.com"),
                ("index file README.md", "index file README.md"),
                ("read src/main.py", "read file src/main.py"),
                ("analyze sales.csv", "analyze spreadsheet sales.csv"),
            ):
                planned = PlanDecision(action="command", confidence=0.8, explanation="", command=command)
                self.assertTrue(o._repair_target_command(text, planned, []).is_command, command)

    def test_a_target_named_earlier_in_the_conversation_still_runs(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            planned = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="summarize youtube https://youtu.be/abc123",
            )
            history = [{"role": "user", "text": "watch https://youtu.be/abc123"}]
            self.assertTrue(o._repair_target_command("summarize that video", planned, history).is_command)

    def test_a_file_extension_alone_is_not_permission(self) -> None:
        # "what is a csv file" must not be read as permission to open data.csv.
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            planned = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="process file data.csv",
            )
            self.assertTrue(o._repair_target_command("what is a csv file", planned, []).is_chat)

    def test_a_diagram_request_is_not_written_to_a_file(self) -> None:
        # Measured: "draw a flowchart of how a pull request gets merged" produced a
        # Markdown document containing a table 3 runs out of 4, and a diagram in none of
        # them. The document tool landed after the diagram renderer and the router
        # started preferring it.
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            for text in (
                "draw a flowchart of how a pull request gets merged",
                "draw an ERD for a users and orders schema",
                "show me a flowchart of TCP slow start",
            ):
                planned = PlanDecision(
                    action="command",
                    confidence=0.8,
                    explanation="",
                    command=f"document {text}",
                )
                self.assertTrue(o._repair_diagram_command(text, planned, []).is_chat, text)

    def test_a_document_that_happens_to_mention_a_diagram_is_still_written(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            for text in (
                "write up our ERD as a pdf",
                "create a report on the architecture diagram as word",
                "export the flowchart notes as markdown",
            ):
                planned = PlanDecision(
                    action="command",
                    confidence=0.8,
                    explanation="",
                    command=f"document {text}",
                )
                self.assertTrue(o._repair_diagram_command(text, planned, []).is_command, text)

    def test_a_length_the_router_dropped_is_put_back(self) -> None:
        # Live: "write a one page pdf on how vaccines work" was routed to
        # `document how vaccines work as pdf`, and the PDF ran to two pages.
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))

            def repaired(text: str, command: str) -> str:
                planned = PlanDecision(action="command", confidence=0.8, explanation="", command=command)
                return o._repair_document_length(text, planned, []).command

            self.assertEqual(
                repaired(
                    "i need a one-page summary of the french revolution, pdf please",
                    "document the french revolution as pdf",
                ),
                "document one page: the french revolution as pdf",
            )
            self.assertEqual(
                repaired("a 3 page report on tcp as word", "document tcp as word"), "document 3 pages: tcp as word"
            )
            for text, command in (
                ("a one page brief on rust as pdf", "document a one page brief on rust as pdf"),
                ("write a report on rust as pdf", "document rust as pdf"),
                ("summarize the 10 page report as a pdf", "document the report summary as pdf"),
                ("a one page summary of rust", "web search rust"),
            ):
                self.assertEqual(repaired(text, command), command, text)

    def test_routing_puts_a_dropped_length_back(self) -> None:
        class DroppingRouter:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(
                    action="command", confidence=0.8, explanation="", command="document the french revolution as pdf"
                )

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.planner = Planner(DroppingRouter())
            decision = o._route("i need a one-page summary of the french revolution, pdf please", {}, [])
            self.assertEqual(decision.command, "document one page: the french revolution as pdf")

    def test_an_ordinary_document_is_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            planned = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="document a one page summary of TCP congestion control",
            )
            self.assertTrue(
                o._repair_diagram_command(
                    "write a one page summary of TCP congestion control as pdf", planned, []
                ).is_command
            )

    def test_a_diagram_request_never_reaches_image_generation(self) -> None:
        # Reported: after a conversation about TCP congestion control, "create an image for
        # this" produced an unreadable entity-relationship picture. The router had copied the
        # subject from its own few-shot example; a diffusion model cannot draw a diagram.
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            invented = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="image an entity-relationship diagram of users and orders",
            )
            history = [{"role": "assistant", "text": "Here is a state diagram: SlowStart --> CongestionAvoidance"}]
            fixed = o._repair_image_command("create an image for this", invented, history)
            self.assertTrue(fixed.is_chat)
            self.assertIsNone(fixed.command)

    def test_a_back_reference_takes_its_subject_from_the_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            invented = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="image an entity-relationship diagram of users and orders",
            )
            history = [{"role": "assistant", "text": "Red foxes grow a dense winter coat for hunting in snow."}]
            fixed = o._repair_image_command("create an image for this", invented, history)
            self.assertTrue(fixed.is_command)
            self.assertIn("fox", fixed.command.lower())
            self.assertNotIn("entity-relationship", fixed.command.lower())

    def test_an_explicit_picture_request_is_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            asked = PlanDecision(
                action="command",
                confidence=0.9,
                explanation="",
                command="image a brass compass on a weathered desk",
            )
            fixed = o._repair_image_command("image a brass compass on a weathered desk", asked, [])
            self.assertEqual(fixed.command, "image a brass compass on a weathered desk")

    def test_a_back_reference_with_no_conversation_falls_back_to_chat(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            invented = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="image something imagined",
            )
            self.assertTrue(o._repair_image_command("create an image for this", invented, []).is_chat)

    def test_an_idea_is_not_drawn_as_a_picture(self) -> None:
        # Reported: "create an image for this" after a TCP explanation produced a picture of
        # unreadable text, because the referent sentence was handed straight to the model.
        class Refuses:
            def answer(self, text, profile, model=None, history=None, max_tokens=900):
                return "NONE"

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.planner = Planner(Refuses())
            invented = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="image a serene mountain lake",
            )
            history = [{"role": "assistant", "text": "TCP congestion control prevents network overload."}]
            fixed = o._repair_image_command("create an image for this", invented, history)
            self.assertTrue(fixed.is_chat)
            self.assertIn("idea rather than a scene", fixed.response)

    def test_our_own_refusal_is_not_rewritten_by_the_model(self) -> None:
        # The chat ladder replaced this text with the model's own answer, which told the
        # user the app cannot generate images at all — false, and worse than the bug.
        class Refuses:
            def answer(self, text, profile, model=None, history=None, max_tokens=900):
                return "NONE"

        class Chatty:
            def answer(self, text, profile, model=None, history=None, max_tokens=900):
                return "I am a text-based assistant and cannot create images."

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.planner = Planner(Refuses())
            o.smart_planner = Planner(Chatty())
            o.router = Planner(_StubRouter("image a serene mountain lake"))
            history = [{"role": "assistant", "text": "TCP congestion control prevents network overload."}]
            result = asyncio.run(o.handle("create an image for this", history=history))
            self.assertTrue(result.ok)
            self.assertIn("idea rather than a scene", result.message)
            self.assertNotIn("cannot create images", result.message)

    def test_a_referent_skips_the_assistants_own_meta_reply(self) -> None:
        # A turn that only talks about the assistant names no topic. Using one produced:
        # 'I read "this" as I can't generate or attach images directly...'
        history = [
            {"role": "user", "text": "how does a schema work"},
            {"role": "assistant", "text": "A schema is a blueprint defining tables, columns and relationships."},
            {"role": "user", "text": "give me an image explaining the structure"},
            {"role": "assistant", "text": "I can't generate or attach images directly, Jeevan."},
        ]
        topic = AgentOrchestrator._referent_topic(history)
        self.assertIn("blueprint", topic)
        self.assertNotIn("can't generate", topic)

    def test_a_referent_with_only_meta_replies_is_empty(self) -> None:
        history = [{"role": "assistant", "text": "Sorry, that failed."}]
        self.assertEqual(AgentOrchestrator._referent_topic(history), "")

    def test_a_visual_referent_becomes_a_concrete_prompt(self) -> None:
        class Rewrites:
            def answer(self, text, profile, model=None, history=None, max_tokens=900):
                return "Red fox in deep snow, thick winter coat, ears alert"

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.planner = Planner(Rewrites())
            invented = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="image something invented",
            )
            history = [{"role": "assistant", "text": "Red foxes grow a dense winter coat for hunting in snow."}]
            fixed = o._repair_image_command("create an image for this", invented, history)
            self.assertTrue(fixed.is_command)
            self.assertEqual(fixed.command, "image Red fox in deep snow, thick winter coat, ears alert")

    def test_a_failing_rewriter_still_draws_the_referent(self) -> None:
        # Losing the rewrite should cost prompt quality, not the feature.
        class Broken:
            def answer(self, text, profile, model=None, history=None, max_tokens=900):
                raise RuntimeError("model offline")

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.planner = Planner(Broken())
            invented = PlanDecision(
                action="command",
                confidence=0.8,
                explanation="",
                command="image something invented",
            )
            history = [{"role": "assistant", "text": "Red foxes grow a dense winter coat."}]
            fixed = o._repair_image_command("create an image for this", invented, history)
            self.assertTrue(fixed.is_command)
            self.assertIn("fox", fixed.command.lower())

    def test_three_tier_model_selection(self) -> None:
        class ChatPlanner:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.8, explanation="chat", response="fast-reply")

        class Tier:
            def __init__(self, label):
                self.label = label

            def answer(self, text, memory_profile, model=None, history=None):
                return f"{self.label}-reply"

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            orchestrator.planner = Planner(ChatPlanner())
            orchestrator.smart_planner = Planner(Tier("smart"))
            orchestrator.ultra_planner = Planner(Tier("ultra"))
            # Neither a greeting nor a plain question, so it goes through the LLM router
            # (both of those short-circuit it).
            simple = asyncio.run(orchestrator.handle("write me a two-line joke"))
            mid = asyncio.run(orchestrator.handle("refactor this for me"))
            hard = asyncio.run(orchestrator.handle("give me a comprehensive in-depth analysis from scratch"))
            self.assertEqual(simple.message, "fast-reply")
            self.assertEqual(mid.message, "smart-reply")
            self.assertEqual(hard.message, "ultra-reply")
            self.assertEqual(hard.data["planner"]["model"], "ultra")

    def test_greeting_skips_llm_routing_call(self) -> None:
        # A confident heuristic greeting should answer without the extra LLM routing
        # round-trip (which would only confirm "this is chat"), halving small-talk latency.
        class CountingChatPlanner:
            def __init__(self) -> None:
                self.calls = 0

            def plan(self, text, available_commands, memory_profile, history=None):
                self.calls += 1
                return PlanDecision(action="chat", confidence=0.8, explanation="chat", response="router-reply")

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            counting = CountingChatPlanner()
            orchestrator.planner = Planner(counting)

            greeting = asyncio.run(orchestrator.handle("hey jarvis how are you"))
            self.assertTrue(greeting.ok)
            self.assertEqual(counting.calls, 0)  # short-circuited — no routing LLM call

            # Chat that is neither a greeting nor a plain question still consults the router.
            asyncio.run(orchestrator.handle("write me a two-line joke"))
            self.assertEqual(counting.calls, 1)

    def test_smart_answer_receives_history(self) -> None:
        class ChatPlanner:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.8, explanation="chat", response="fast")

        class SmartPlanner:
            def __init__(self) -> None:
                self.history = None

            def answer(self, text, memory_profile, model=None, history=None):
                self.history = history
                return "smart"

        with tempfile.TemporaryDirectory() as raw:
            smart = SmartPlanner()
            orchestrator = self.build(Path(raw))
            orchestrator.planner = Planner(ChatPlanner())
            orchestrator.smart_planner = Planner(smart)
            history = [{"role": "user", "text": "previous question"}]
            result = asyncio.run(orchestrator.handle("explain this design in depth", history=history))
            self.assertTrue(result.ok)
            self.assertEqual(result.message, "smart")
            self.assertEqual(smart.history, history)

    def test_chat_falls_back_when_smart_tier_busy(self) -> None:
        class LowConfRouter:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="", response=None)

        class FastRouting:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.5, explanation="", response="fast routed answer")

        class CongestedSmart:
            def answer(self, text, profile, model=None, history=None):
                return None  # tier busy / unreachable

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.router = Planner(LowConfRouter())
            o.planner = Planner(FastRouting())
            o.smart_planner = Planner(CongestedSmart())
            o.ultra_planner = None
            # Phrased so it reaches the LLM router: a plain question would skip it.
            res = asyncio.run(o.handle("walk me through the tradeoffs of this design in depth"))
            self.assertTrue(res.ok)
            self.assertIn("fast routed answer", res.message)
            self.assertIn("smart model was busy", res.message)
            self.assertTrue(res.data["degraded"])
            self.assertEqual(res.data["planner"]["model"], "fast")
            self.assertEqual(res.data["planner"]["requested_model"], "smart")
            self.assertEqual(o.model_status.status("smart"), "degraded")

    def test_chat_streams_fallback_when_smart_tier_busy(self) -> None:
        class LowConfRouter:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="", response=None)

        class FastRoutingStream:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.5, explanation="", response="fast routed")

            def stream_answer(self, text, profile, model=None, history=None):
                yield "fast "
                yield "stream"

        class CongestedSmartStream:
            def stream_answer(self, text, profile, model=None, history=None):
                return iter(())  # yields nothing -> tier busy

            def answer(self, text, profile, model=None, history=None):
                return None

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.router = Planner(LowConfRouter())
            o.planner = Planner(FastRoutingStream())
            o.smart_planner = Planner(CongestedSmartStream())
            o.ultra_planner = None
            tokens: list[str] = []
            res = asyncio.run(o.handle("explain this design in depth", on_token=tokens.append))
            self.assertTrue(res.ok)
            self.assertIn("fast stream", res.message)
            self.assertIn("fast stream", "".join(tokens))
            self.assertTrue(res.data["degraded"])
            self.assertEqual(res.data["planner"]["model"], "fast")

    def test_chat_ultra_falls_back_to_smart(self) -> None:
        class LowConfRouter:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="", response=None)

        class FastRouting:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.5, explanation="", response="fast routed")

        class CongestedUltra:
            def answer(self, text, profile, model=None, history=None):
                return None

        class WorkingSmart:
            def answer(self, text, profile, model=None, history=None):
                return "smart deep answer"

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.router = Planner(LowConfRouter())
            o.planner = Planner(FastRouting())
            o.ultra_planner = Planner(CongestedUltra())
            o.smart_planner = Planner(WorkingSmart())
            res = asyncio.run(o.handle("design a system architecture from scratch in depth"))
            self.assertTrue(res.ok)
            self.assertIn("smart deep answer", res.message)
            self.assertIn("ultra model was busy", res.message)
            self.assertEqual(res.data["planner"]["model"], "smart")
            self.assertEqual(res.data["planner"]["requested_model"], "ultra")
            self.assertEqual(o.model_status.status("ultra"), "degraded")
            self.assertEqual(o.model_status.status("smart"), "ok")

    def test_chat_falls_over_to_openrouter_when_all_primary_tiers_busy(self) -> None:
        class LowConfRouter:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="", response=None)

        class DownFast:  # primary fast: routing returned a failure, answer fails too
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="failed", response="(no model)")

            def answer(self, text, profile, model=None, history=None):
                return None

        class DownSmart:
            def answer(self, text, profile, model=None, history=None):
                return None

        class OpenRouter:
            def answer(self, text, profile, model=None, history=None):
                return "openrouter backup answer"

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.router = Planner(LowConfRouter())
            o.planner = Planner(DownFast())
            o.smart_planner = Planner(DownSmart())
            o.ultra_planner = None
            o.fallback_planner = Planner(OpenRouter())
            res = asyncio.run(o.handle("explain the tradeoffs of this design in depth"))
            self.assertTrue(res.ok)
            self.assertIn("openrouter backup answer", res.message)
            self.assertIn("backup model", res.message)
            self.assertEqual(res.data["planner"]["model"], "openrouter")
            self.assertTrue(res.data["degraded"])
            self.assertEqual(o.model_status.status("openrouter"), "ok")
            self.assertEqual(o.model_status.status("smart"), "degraded")
            self.assertEqual(o.model_status.status("fast"), "degraded")

    def test_openrouter_not_consulted_when_a_primary_tier_answers(self) -> None:
        calls: list[int] = []

        class LowConfRouter:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="", response=None)

        class FastRouting:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.5, explanation="", response="routed")

        class WorkingSmart:
            def answer(self, text, profile, model=None, history=None):
                return "smart ok"

        class OpenRouterSpy:
            def answer(self, text, profile, model=None, history=None):
                calls.append(1)
                return "should not be used"

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.router = Planner(LowConfRouter())
            o.planner = Planner(FastRouting())
            o.smart_planner = Planner(WorkingSmart())
            o.ultra_planner = None
            o.fallback_planner = Planner(OpenRouterSpy())
            res = asyncio.run(o.handle("explain this design in depth"))
            self.assertIn("smart ok", res.message)
            self.assertEqual(calls, [])  # primary tier answered -> fallback untouched
            self.assertFalse(res.data["degraded"])

    def test_chat_skips_tier_in_failure_cooldown(self) -> None:
        # A tier that failed moments ago is skipped for its cooldown instead of adding a
        # wasted round-trip to every message; the turn promotes to the next healthy tier.
        ultra_calls: list[int] = []

        class LowConfRouter:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="", response=None)

        class FastRouting:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.5, explanation="", response="fast routed")

        class UltraSpy:
            def answer(self, text, profile, model=None, history=None):
                ultra_calls.append(1)
                return "ultra answer"

        class WorkingSmart:
            def answer(self, text, profile, model=None, history=None):
                return "smart answer"

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.router = Planner(LowConfRouter())
            o.planner = Planner(FastRouting())
            o.ultra_planner = Planner(UltraSpy())
            o.smart_planner = Planner(WorkingSmart())
            o.model_status.record("ultra", False)  # just failed -> in cooldown
            res = asyncio.run(o.handle("design a system architecture from scratch in depth"))
            self.assertTrue(res.ok)
            self.assertEqual(ultra_calls, [])  # ultra skipped without a call
            self.assertIn("smart answer", res.message)
            self.assertEqual(res.data["planner"]["model"], "smart")

    def test_tailor_application_scores_resume(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))  # heuristic planner -> no LLM, deterministic ATS only
            res = o.tailor_application(
                "- Built a Python FastAPI service with Redis.",
                "Need Python, FastAPI, and AWS.",
                company="Acme",
                role="Backend",
            )
            self.assertTrue(res.ok)
            self.assertIn("ATS match", res.message)
            self.assertIn("aws", [m.lower() for m in res.data["missing"]])
            self.assertFalse(res.data["used_llm"])

    def test_job_tracker_commands(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            add = asyncio.run(o.handle("job add Stripe interview"))
            self.assertTrue(add.ok)
            self.assertEqual(add.data["job"]["stage"], "interview")
            job_id = add.data["job"]["id"]
            listing = asyncio.run(o.handle("jobs"))
            self.assertEqual(listing.data["stats"]["total"], 1)
            self.assertIn("Stripe", listing.message)
            staged = asyncio.run(o.handle(f"job stage {job_id} offer"))
            self.assertEqual(staged.data["job"]["stage"], "offer")
            removed = asyncio.run(o.handle(f"job remove {job_id}"))
            self.assertTrue(removed.data["removed"])
            self.assertEqual(asyncio.run(o.handle("jobs")).data["stats"]["total"], 0)

    def test_ask_vault_uses_link_aware_context(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            (Path(raw) / "vault").mkdir(parents=True, exist_ok=True)
            o = self.build(Path(raw))
            asyncio.run(o.handle("save note Routing : Routing overview. See [[Latency]] for the numbers."))
            asyncio.run(o.handle("save note Latency : The ultra 550B model takes about 45 to 60 seconds."))
            res = asyncio.run(o.handle("ask vault how slow is routing"))
            self.assertTrue(res.ok)
            self.assertIn("Latency", res.data["notes"])  # neighbour pulled via link
            self.assertIn("45 to 60 seconds", res.message)  # no LLM in test -> assembled context

    def test_notes_audit_command(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            (Path(raw) / "vault").mkdir(parents=True, exist_ok=True)
            o = self.build(Path(raw))
            asyncio.run(o.handle("save note Hub : Links to [[Ghost]]."))
            res = asyncio.run(o.handle("notes audit"))
            self.assertTrue(res.ok)
            self.assertEqual(res.data["broken_links"], [{"note": "Hub", "link": "Ghost"}])
            self.assertIn("Hub", res.data["missing_summary"])

    def test_solve_command_produces_indexed_advice(self) -> None:
        analysis = "## Problem\nChoose a DB.\n## Recommendation\nPostgres."

        class Brain:
            def answer(self, prompt, profile, model=None, history=None):
                return analysis

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            o.smart_planner = Planner(Brain())  # backs _build_agent_brain
            res = asyncio.run(o.handle("solve should I use Postgres or MySQL"))
            self.assertTrue(res.ok)
            self.assertIn("Recommendation", res.message)
            self.assertEqual(res.data["problem"], "should I use Postgres or MySQL")
            self.assertTrue(res.data["used_research"])  # the test research backend grounds it
            self.assertTrue(res.data["indexed"]["ok"])
            recalled = asyncio.run(o.handle("recall Postgres"))
            self.assertTrue(recalled.data["results"])

    def test_around_command_only_for_known_category(self) -> None:
        from laptop_agent.tools.travel import TravelTool

        def transport(url: str):
            if "ip-api" in url:
                return {
                    "status": "success",
                    "lat": 30.27,
                    "lon": -97.74,
                    "city": "Austin",
                    "regionName": "Texas",
                    "country": "US",
                }
            if "overpass" in url:
                return {"elements": [{"tags": {"name": "Cafe X"}, "lat": 30.28, "lon": -97.74}]}
            return {}

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.build(Path(raw))
            orchestrator._travel_tool_cache = TravelTool(transport=transport)
            # A known category routes to the real around-me places lookup.
            hit = asyncio.run(orchestrator.handle("around coffee"))
            self.assertTrue(hit.ok)
            self.assertIn("Cafe X", hit.message)
            # "around 3pm…" must not be hijacked into a stray category lookup.
            miss = asyncio.run(orchestrator.handle("around 3pm and remind me to call mom"))
            self.assertFalse(miss.message.startswith("I can find:"))

    def test_pipeline_snapshot_scores_leads_with_resume(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orch = self.build(Path(raw))
            orch.context.jobs.add(
                "Acme", role="ML Engineer", stage="lead", description="We need Python, Kubernetes and machine learning."
            )
            # No resume yet -> no ATS score.
            snap = orch.pipeline_snapshot()
            self.assertFalse(snap["resume"]["present"])
            self.assertNotIn("ats", snap["jobs"][0])
            # Once a resume is set, leads with a description get a live ATS score.
            orch.set_resume_text("- Built systems with Python and machine learning", source="paste")
            snap = orch.pipeline_snapshot()
            self.assertTrue(snap["resume"]["present"])
            self.assertIn("ats", snap["jobs"][0])
            self.assertGreater(snap["jobs"][0]["ats"]["score"], 0)
            self.assertEqual(snap["stats"]["leads"], 1)

    def test_tailor_job_requires_resume_and_description(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orch = self.build(Path(raw))
            job = orch.context.jobs.add("Acme", role="SWE", stage="lead")  # no description
            self.assertFalse(orch.tailor_job(999).ok)  # no such job
            self.assertFalse(orch.tailor_job(job["id"]).ok)  # no resume set
            orch.set_resume_text("- Built X with Python", source="paste")
            self.assertFalse(orch.tailor_job(job["id"]).ok)  # no JD to tailor against

    def test_tailor_job_persists_latex_resume(self) -> None:
        from laptop_agent.copilot import JobCopilot

        with tempfile.TemporaryDirectory() as raw:
            orch = self.build(Path(raw))
            orch.set_resume_text(
                "Candidate\nData engineer.\nLanguages: Python\nAcme 2024 DE Remote\n- Built Python pipelines",
                source="paste",
            )
            # Inject the resume copilot with a deterministic JSON-returning brain (no network).
            import json as _json

            content = _json.dumps(
                {
                    "summary": "Data engineer.",
                    "skills": [{"category": "Languages", "items": "Python"}],
                    "experiences": [
                        {
                            "company": "Acme",
                            "dates": "2024",
                            "title": "DE",
                            "location": "Remote",
                            "bullets": ["Built Python pipelines"],
                        }
                    ],
                    "projects": [],
                    "education": [],
                }
            )
            orch._resume_copilot_cache = JobCopilot(decide=lambda prompt: content)
            job = orch.context.jobs.add(
                "Acme", role="Data Engineer", stage="lead", description="Python data pipelines and SQL."
            )
            result = orch.tailor_job(job["id"])
            self.assertTrue(result.ok)
            stored = orch.context.jobs.get(job["id"])
            self.assertTrue(stored["tailored"])
            self.assertIn("<html", stored["tailored_package"].lower())


if __name__ == "__main__":
    unittest.main()


class HumanizedResultTests(unittest.TestCase):
    """A count is not an answer. "what files are here" replied "I found 200 file(s) in
    the project folder" and named none of them, and a routed `read file` named the path
    without ever showing the text the user asked to see."""

    def humanize(self, data):
        from laptop_agent.agents.orchestrator import AgentOrchestrator
        from laptop_agent.tools.base import ToolResult

        return AgentOrchestrator._humanize(ToolResult.success("terse message", **data))

    def test_a_file_listing_names_the_files(self) -> None:
        files = [{"path": f"/tmp/file{i}.txt", "size_bytes": 1024 * (i + 1)} for i in range(20)]
        out = self.humanize({"files": files, "root": "/tmp"})
        self.assertIn("20 file(s) in /tmp", out)
        self.assertIn("file0.txt", out)
        self.assertIn("1.0 KB", out)
        self.assertIn("and 8 more", out)  # 12 shown, 8 elided

    def test_an_empty_folder_says_so(self) -> None:
        self.assertIn("no files", self.humanize({"files": [], "root": "/tmp"}))

    def test_file_text_is_shown_not_just_its_path(self) -> None:
        out = self.humanize({"path": "/tmp/README.md", "text": "# Title\n\nSome body text."})
        self.assertIn("README.md", out)
        self.assertIn("Some body text.", out)

    def test_very_long_text_is_truncated_visibly(self) -> None:
        out = self.humanize({"path": "/tmp/big.txt", "text": "x" * 9000})
        self.assertIn("truncated", out)
        self.assertLess(len(out), 6200)


class HonestScanTests(unittest.TestCase):
    """`scan files .` reported "Scanned 200 files." for a tree of thousands, and that cap
    read as the total — to the user and to the autonomous agent, which answered "27
    Python files in src" and then "6" against a true 65."""

    def scan(self, root, limit=200):
        from laptop_agent.tools.files import FileTool

        return FileTool().scan(str(root), limit=limit)

    def tree(self, tmp, py=7, txt=3):
        from pathlib import Path

        base = Path(tmp) / "tree"
        (base / "nested").mkdir(parents=True)
        for i in range(py):
            (base / "nested" / f"m{i}.py").write_text("x", encoding="utf-8")
        for i in range(txt):
            (base / f"n{i}.txt").write_text("x", encoding="utf-8")
        return base

    def test_the_total_is_the_total_even_when_the_listing_is_capped(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            result = self.scan(self.tree(tmp), limit=4)
            self.assertEqual(result.data["total_files"], 10)
            self.assertEqual(result.data["listed"], 4)
            self.assertFalse(result.data["complete"])
            self.assertIn("listing the first 4", result.message)

    def test_a_complete_scan_says_so(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            result = self.scan(self.tree(tmp))
            self.assertTrue(result.data["complete"])
            self.assertEqual(result.message, "Scanned 10 files.")

    def test_counting_by_type_is_answerable_without_the_listing(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            result = self.scan(self.tree(tmp), limit=2)
            self.assertEqual(result.data["by_extension"][".py"], 7)
            self.assertEqual(result.data["by_extension"][".txt"], 3)

    def test_the_breakdown_reaches_the_reply(self) -> None:
        import tempfile

        from laptop_agent.agents.orchestrator import AgentOrchestrator

        with tempfile.TemporaryDirectory() as tmp:
            result = self.scan(self.tree(tmp), limit=2)
            text = AgentOrchestrator._humanize(result)
            self.assertIn("10 file(s)", text)
            self.assertIn("`.py` 7", text)

    def test_the_agent_is_told_the_size_of_what_it_is_looking_at(self) -> None:
        import tempfile

        from laptop_agent.reasoning import _observe

        with tempfile.TemporaryDirectory() as tmp:
            observation = _observe(self.scan(self.tree(tmp), limit=2))
            self.assertIn("total_files=10", observation)
            self.assertIn("complete=False", observation)


class AgentBrainCutOffTests(unittest.TestCase):
    """The agent's decide() is between the provider and the loop: it must hand a cut-off reply
    on as one, or the loop cannot tell it from a finished reply."""

    config = OrchestratorTests.config
    build = OrchestratorTests.build

    def test_decide_passes_the_marker_on(self) -> None:
        from laptop_agent.planner.core import CutOff

        class Cut:
            def answer(self, prompt, profile, model=None, history=None, max_tokens=None):
                return CutOff("ACTION: send email to bob@exa")

        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            decide = o._build_agent_brain(planners=(Planner(Cut()),))
            self.assertIsInstance(decide("go"), CutOff)


class LargestFilesScanTests(unittest.TestCase):
    """ "What are the largest files in my downloads" listed the first 200 of 1214 in name
    order, and the agent, shown only a count, spent six steps without finding one size."""

    config = OrchestratorTests.config
    build = OrchestratorTests.build

    def tree(self, tmp: str) -> Path:
        base = Path(tmp) / "tree"
        (base / "deep").mkdir(parents=True)
        for index in range(8):
            (base / f"a{index}.txt").write_bytes(b"x" * (index + 1))
        (base / "deep" / "zz-movie.mkv").write_bytes(b"x" * 5000)
        (base / "deep" / "zz-backup.zip").write_bytes(b"x" * 3000)
        return base

    def test_the_largest_come_from_the_whole_tree_largest_first(self) -> None:
        from laptop_agent.tools.files import FileTool

        with tempfile.TemporaryDirectory() as tmp:
            result = FileTool().scan(str(self.tree(tmp)), limit=3, by_size=True)
            names = [Path(entry["path"]).name for entry in result.data["files"]]
            self.assertEqual(names, ["zz-movie.mkv", "zz-backup.zip", "a7.txt"])
            self.assertEqual(result.data["total_files"], 10)
            self.assertEqual(result.data["order"], "size")
            # The agent sees only the message, so it must name them.
            self.assertIn("zz-movie.mkv (4.9 KB)", result.message)
            self.assertLess(result.message.index("zz-movie"), result.message.index("zz-backup"))

    def test_an_order_that_does_not_exist_is_named_not_reported_as_a_missing_path(self) -> None:
        # The agent copied "by size" into "by folder" and was told the path did not exist.
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            root = self.tree(raw)
            wrong = asyncio.run(o.handle(f"scan files {root} by folder"))
            self.assertFalse(wrong.ok)
            self.assertIn("not by folder", wrong.message)
            self.assertIn(f"scan files {root}", wrong.message)
            # A folder really named "plans by month", beside one named "plans", is scanned as named.
            (root / "plans").mkdir()
            literal = root / "plans by month"
            literal.mkdir()
            (literal / "a.txt").write_text("x", encoding="utf-8")
            self.assertTrue(asyncio.run(o.handle(f"scan files {literal}")).ok)
            self.assertIn("does not exist", asyncio.run(o.handle(f"scan files {root}/nowhere by folder")).message)

    def test_the_reply_says_largest_and_lists_them_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            root = self.tree(raw)
            result = asyncio.run(o.handle(f"scan files {root} by size"))
            self.assertEqual(result.data["order"], "size")
            reply = AgentOrchestrator._humanize(result)
            self.assertIn("**Largest of 10 file(s)", reply)
            self.assertLess(reply.index("zz-movie.mkv"), reply.index("zz-backup.zip"))
            self.assertNotIn("By type", reply)
            plain = asyncio.run(o.handle(f"scan files {root}"))
            self.assertNotIn("order", plain.data)
            self.assertNotIn("Largest", AgentOrchestrator._humanize(plain))


class SubtaskReportTests(unittest.TestCase):
    """`multi weather X ;; news Y` answered "Ran 2 subtasks: 2 succeeded." — the results
    were in `data`, which the chat page never renders, so a batch told you a score."""

    # Borrow the suite's builder without inheriting its ~110 tests.
    # `build` now delegates to `config`, so borrow both rather than one of them.
    config = OrchestratorTests.config
    build = OrchestratorTests.build

    def test_each_subtask_is_named_with_its_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            o = self.build(Path(raw))
            result = asyncio.run(o.handle("multi memory ;; read file missing.txt"))
            self.assertIn("`memory`", result.message)
            self.assertIn("`read file missing.txt`", result.message)
            self.assertIn("failed", result.message)
            self.assertIn("2 subtask(s)", result.message)

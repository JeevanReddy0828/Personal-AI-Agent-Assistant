"""Looking at the screen sees what the user is looking at, and can keep watching.

Asked from the app, the app was the front window, so the capture showed only the app, and the
prompt told the vision model it was "a dark window on this very screen": it answered "That dark
window with the amber accent is me" for whatever was behind it."""

from __future__ import annotations

import asyncio
import ctypes
import importlib.util
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import test_orchestrator

from laptop_agent.access import acting_as
from laptop_agent.accounts import Principal
from laptop_agent.planner import HeuristicPlannerProvider, Planner
from laptop_agent.tools import desktop
from laptop_agent.tools.desktop import DesktopTool, WindowInfo, pick_window_behind


def window(title: str, **kw: object) -> WindowInfo:
    return WindowInfo(handle=len(title), title=title, **kw)  # type: ignore[arg-type]


class WindowBehindTests(unittest.TestCase):
    def test_the_window_beneath_the_app_is_the_one_seen(self) -> None:
        picked = pick_window_behind([window("J.A.R.V.I.S - Google Chrome"), window("report.py - Visual Studio Code")])
        self.assertEqual(picked and picked.title, "report.py - Visual Studio Code")

    def test_with_the_app_not_in_front_the_whole_screen_is_seen(self) -> None:
        self.assertIsNone(pick_window_behind([window("report.py - Visual Studio Code"), window("J.A.R.V.I.S")]))
        self.assertIsNone(pick_window_behind([]))

    def test_nothing_the_user_cannot_see_is_picked(self) -> None:
        picked = pick_window_behind(
            [
                window("J.A.R.V.I.S"),
                window("hidden", visible=False),
                window("minimised", minimized=True),
                window("background app", cloaked=True),
                window("tooltip", tool_window=True),
                window(""),
                window("J.A.R.V.I.S - Microsoft Edge"),
                window("taskbar", class_name="Shell_TrayWnd"),
                window("tiny", width=40, height=40),
                window("Inbox - Outlook"),
            ]
        )
        self.assertEqual(picked and picked.title, "Inbox - Outlook")


class ScreenRoutingTests(unittest.TestCase):
    def plan(self, text: str) -> str | None:
        decision = HeuristicPlannerProvider().plan(text, "help text", {})
        return decision.command if decision.is_command else None

    def test_the_question_after_and_is_kept(self) -> None:
        self.assertEqual(
            self.plan("look at my screen and tell me what this error means"),
            "read screen tell me what this error means",
        )

    def test_a_bare_look_has_no_question(self) -> None:
        for text in ("look at my screen and tell me", "what's on my screen", "look at my screen and describe it"):
            self.assertEqual(self.plan(text), "read screen", text)

    def test_watching_starts_and_stops_as_a_whole_sentence(self) -> None:
        for text in ("watch my screen", "please share my screen", "keep an eye on my screen", "screen share on"):
            self.assertEqual(self.plan(text), "watch screen", text)
        for text in ("stop watching my screen", "stop sharing the screen", "screen share off"):
            self.assertEqual(self.plan(text), "watch screen off", text)

    def test_a_sentence_about_a_screen_does_not_watch(self) -> None:
        for text in (
            "my screen is cracked, what should i do",
            "how do i share my screen on zoom",
            "should i watch my screen time",
        ):
            self.assertNotIn(self.plan(text), ("watch screen", "watch screen off"), text)


class FakeVision:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def describe_image(self, path, prompt, model=None):
        self.prompts.append(prompt)
        return "A traceback: KeyError 'user'."


class ScreenLookTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.o = test_orchestrator.OrchestratorTests.build(test_orchestrator.OrchestratorTests(), Path(self._tmp.name))
        self.vision = FakeVision()
        self.o.vision_planner = Planner(self.vision)

    def behind(self, title: str | None) -> None:
        def capture(path: Path) -> str | None:
            path.write_bytes(bytes([0x89]) + b"PNG")
            return title

        self.o.context = replace(self.o.context, desktop=DesktopTool(self.o.context.web.approval_gate, capture))

    def ask(self, text: str):
        return asyncio.run(self.o.handle(text))

    def test_the_model_is_not_told_it_is_on_the_screen(self) -> None:
        self.behind("report.py - Visual Studio Code")
        result = self.ask("what's on my screen")
        self.assertTrue(result.ok, result.message)
        prompt = self.vision.prompts[-1]
        self.assertNotIn("this very screen", prompt)
        self.assertNotIn("dark window is me", prompt)
        self.assertIn("report.py - Visual Studio Code", prompt)
        self.assertIn("Looking at report.py - Visual Studio Code", result.message)

    def test_a_saved_screenshot_names_the_window_it_took(self) -> None:
        self.behind("Inbox - Outlook")
        result = self.o.context.desktop.screenshot(str(Path(self._tmp.name) / "shot.png"))
        self.assertIn("'Inbox - Outlook' window", result.message)

    def test_the_question_reaches_the_model(self) -> None:
        self.behind(None)
        self.ask("look at my screen and tell me what this error means")
        self.assertIn("what this error means", self.vision.prompts[-1])

    def test_one_capture_is_kept_not_one_per_look(self) -> None:
        self.behind(None)
        first = self.ask("read screen").data["screenshot"]
        second = self.ask("read screen").data["screenshot"]
        self.assertEqual(first, second)
        self.assertFalse(Path(first).with_name(Path(first).stem + "-2.png").exists())

    def test_while_watching_a_question_is_answered_from_a_fresh_look(self) -> None:
        self.behind("Terminal")
        self.assertTrue(self.ask("watch my screen").data.get("watching_screen"))
        result = self.ask("why is this failing")
        self.assertTrue(result.data.get("vision"), result.message)
        self.assertIn("why is this failing", self.vision.prompts[-1])
        self.assertIn("KeyError", result.message)

    def test_small_talk_while_watching_is_not_a_look(self) -> None:
        self.behind("Terminal")
        self.ask("watch my screen")
        self.ask("thanks")
        self.assertEqual(self.vision.prompts, [])

    def test_after_stopping_a_question_is_not_a_look(self) -> None:
        self.behind("Terminal")
        self.ask("watch my screen")
        self.ask("stop watching my screen")
        looks = len(self.vision.prompts)
        self.ask("why is this failing")
        self.assertEqual(len(self.vision.prompts), looks)

    def test_a_personal_account_never_reads_the_screen_through_the_watch(self) -> None:
        self.behind("Terminal")
        self.ask("watch my screen")
        with acting_as(Principal("p1", "family", "personal")):
            self.ask("why is this failing")
            refused = self.ask("watch screen")
        self.assertEqual(self.vision.prompts, [])
        self.assertFalse(refused.ok)

    def test_a_watch_answers_only_the_account_that_started_it(self) -> None:
        self.behind("Terminal")
        with acting_as(Principal("d1", "owner", "dev")):
            self.ask("watch my screen")
        with acting_as(Principal("d2", "other", "dev")):
            self.ask("why is this failing")
        self.ask("why is this failing")  # a scheduled job, or nobody signed in
        self.assertEqual(self.vision.prompts, [])
        with acting_as(Principal("d1", "owner", "dev")):
            self.ask("why is this failing")
        self.assertEqual(len(self.vision.prompts), 1)

    def test_a_capture_held_open_elsewhere_does_not_stop_the_look(self) -> None:
        self.behind(None)
        real_unlink = Path.unlink

        def locked(path: Path, missing_ok: bool = False) -> None:
            if path.name == "laptop_agent_screen.png":
                raise PermissionError(32, "being used by another process")
            real_unlink(path, missing_ok=missing_ok)

        with (
            mock.patch.object(Path, "unlink", locked),
            mock.patch("laptop_agent.agents.knowledge_actions.record_failure") as recorded,
        ):
            result = self.ask("read screen")
        self.addCleanup(Path(result.data.get("screenshot") or "").unlink, missing_ok=True)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(recorded.call_args[0][0], "screen/stale-capture")


class FakeGrab:
    def __init__(self) -> None:
        self.saved: list[str] = []

    def save(self, path: str) -> None:
        self.saved.append(path)


@unittest.skipUnless(importlib.util.find_spec("PIL"), "needs pillow")
class CaptureFallbackTests(unittest.TestCase):
    """The fallback to every screen is never silent. The real grab is replaced, so nothing is captured."""

    def capture(self, **patches: object) -> tuple[str | None, FakeGrab, mock.MagicMock]:
        grab = FakeGrab()
        with (
            mock.patch.object(desktop.sys, "platform", "win32"),
            mock.patch("PIL.ImageGrab.grab", return_value=grab),
            mock.patch.object(desktop, "record_failure") as recorded,
            mock.patch.multiple(desktop, **patches),
        ):
            title = desktop._capture_what_the_user_sees(Path("shot.png"))
        return title, grab, recorded

    def test_a_window_that_will_not_render_is_recorded_before_every_screen_is_taken(self) -> None:
        title, grab, recorded = self.capture(
            _windows_in_z_order=lambda: [window("J.A.R.V.I.S"), window("Protected - Player")],
            _capture_window=lambda handle, path: False,
        )
        self.assertIsNone(title)
        self.assertEqual(grab.saved, ["shot.png"])
        self.assertIn("Protected - Player", str(recorded.call_args[0][1]))

    def test_a_ctypes_argument_error_falls_back_and_is_recorded(self) -> None:
        def broken() -> list[WindowInfo]:
            raise ctypes.ArgumentError("argument 1: wrong type")

        title, grab, recorded = self.capture(_windows_in_z_order=broken)
        self.assertIsNone(title)
        self.assertEqual(grab.saved, ["shot.png"])
        self.assertIsInstance(recorded.call_args[0][1], ctypes.ArgumentError)


if __name__ == "__main__":
    unittest.main()

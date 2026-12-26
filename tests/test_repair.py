"""A request that fails is diagnosed, repaired when it can be, run again, and the reply says so."""

from __future__ import annotations

import asyncio
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import test_orchestrator

from laptop_agent.access import acting_as, refused_command
from laptop_agent.accounts import Principal
from laptop_agent.diagnosis import Finding
from laptop_agent.planner.heuristic import HeuristicPlannerProvider
from laptop_agent.repair import PACKAGES, Repairs, own_frame, repairable_turn, second_try
from laptop_agent.safety import ApprovalDenied, ApprovalGate, RiskLevel
from laptop_agent.tools.base import ToolResult

PERSONAL = Principal("p1", "family", "personal")


class RepairTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "repairs"
        self.cards: list = []
        self.approve = True
        self.installed: list[str] = []
        self.install_error = ""

        def ask(request) -> bool:
            self.cards.append(request)
            return self.approve

        def install(requirement: str) -> str:
            self.installed.append(requirement)
            return self.install_error

        self.repairs = Repairs(
            self.folder, ApprovalGate(ask=ask), advice=lambda: "Set the key.", installer=install, wait=0, frozen=False
        )
        self.runs: list[bool] = []

    def mend(self, first: ToolResult, second: ToolResult | None = None, turn: bool = True) -> ToolResult:
        async def again() -> ToolResult:
            self.runs.append(second_try())
            return second or ToolResult.success("Done.")

        if not turn:
            return asyncio.run(self.repairs.mend("workspace", first, again))
        with repairable_turn():
            return asyncio.run(self.repairs.mend("workspace", first, again))

    def test_a_passing_fault_is_run_once_more_and_said(self) -> None:
        result = self.mend(ToolResult.failure("The model gave nothing.", retry="model"))
        self.assertTrue(result.ok)
        self.assertEqual(self.runs, [True], "the second run did not know it was one")
        self.assertIn("The model gave nothing", result.data["repair"])
        self.assertFalse(second_try())

    def test_a_second_failure_says_so_and_why_and_is_not_tried_again(self) -> None:
        result = self.mend(
            ToolResult.failure("Nothing.", retry="model"), ToolResult.failure("Still nothing.", retry="model")
        )
        self.assertFalse(result.ok)
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(result.data, {"repair": "I tried twice and it failed both times. Set the key."})

    def test_an_answer_that_is_not_a_fault_is_left_alone(self) -> None:
        for result in (ToolResult.failure("File does not exist: a.txt"), ToolResult.success("Here.")):
            self.assertIs(self.mend(result), result)
            self.assertEqual(result.data, {})
        self.assertEqual(self.runs, [])

    def test_a_job_or_an_agents_step_is_never_repaired(self) -> None:
        self.assertFalse(self.mend(ToolResult.failure("Nothing.", retry="model"), turn=False).ok)
        self.assertEqual(self.runs, [])

    def test_one_repair_a_turn(self) -> None:
        async def again() -> ToolResult:
            self.runs.append(True)
            return ToolResult.success("Done.")

        async def turn() -> list[bool]:
            with repairable_turn():
                return [
                    (await self.repairs.mend("news", ToolResult.failure("x", retry="network"), again)).ok
                    for _ in range(2)
                ]

        self.assertEqual(asyncio.run(turn()), [True, False])
        self.assertEqual(len(self.runs), 1)

    def test_a_card_refused_in_the_second_run_is_final(self) -> None:
        async def again() -> ToolResult:
            raise ApprovalDenied("no")

        with repairable_turn(), self.assertRaises(ApprovalDenied):
            asyncio.run(self.repairs.mend("workspace", ToolResult.failure("x", retry="model"), again))
        self.assertFalse(second_try())

    def test_a_missing_package_is_installed_after_a_card_then_run_again(self) -> None:
        result = self.mend(ToolResult.failure("Needs it.", missing="python-docx"))
        self.assertTrue(result.ok)
        self.assertEqual(self.installed, [PACKAGES["python-docx"]])
        self.assertIs(self.cards[0].risk, RiskLevel.HIGH)
        self.assertIn("python-docx was missing", result.data["repair"])

    def test_nothing_is_installed_without_a_yes(self) -> None:
        self.approve = False
        result = self.mend(ToolResult.failure("Needs it.", missing="python-docx"))
        self.assertEqual((result.ok, self.installed, self.runs), (False, [], []))
        self.assertIn("didn't approve", result.data["repair"])

    def test_only_the_apps_own_packages_are_ever_installed(self) -> None:
        self.assertFalse(self.mend(ToolResult.failure("Needs it.", missing="evil-package")).ok)
        with acting_as(PERSONAL):
            refused = self.mend(ToolResult.failure("Needs it.", missing="python-docx"))
            self.assertEqual((refused.ok, refused.data["repair"]), (False, ""), "told it had refused a card")
        self.repairs._frozen = True
        self.assertIn("packaged app", self.mend(ToolResult.failure("x", missing="python-docx")).data["repair"])
        self.assertEqual((self.cards, self.installed), ([], []))

    def test_an_install_that_fails_says_why_and_does_not_run_again(self) -> None:
        self.install_error = "No matching distribution"
        result = self.mend(ToolResult.failure("Needs it.", missing="python-docx"))
        self.assertIn("No matching distribution", result.data["repair"])
        self.assertEqual(self.runs, [])

    def test_the_packages_are_the_ones_pyproject_pins_and_the_tools_name(self) -> None:
        root = Path(__file__).resolve().parents[1]
        pinned = (root / "pyproject.toml").read_text(encoding="utf-8")
        for requirement in PACKAGES.values():
            self.assertIn(f'"{requirement}"', pinned)
        named = set()
        for file in (root / "src" / "laptop_agent" / "tools").glob("*.py"):
            named |= set(re.findall(r"""missing["']?[=:]\s*"([\w-]+)\"""", file.read_text(encoding="utf-8")))
        self.assertEqual(named, set(PACKAGES))

    def bug(self, error: type[Exception] = KeyError) -> str:
        try:
            Repairs(self.folder, None)._rows.__func__(SimpleNamespace(_folder=_Raises(error)))
        except error as exc:
            return self.repairs.bug(exc, "workspace", "make ```x``` with key nvapi-" + "a1B2" * 16)
        raise AssertionError("nothing was raised")

    def own_bug(self) -> str:
        try:
            own_frame(None)  # type: ignore[arg-type]
        except AttributeError as exc:
            return self.repairs.bug(exc, "workspace", "make ```x``` with key nvapi-" + "a1B2" * 16)
        raise AssertionError("nothing was raised")

    def test_a_bug_in_the_app_is_written_up_once_with_its_place_and_no_secret(self) -> None:
        self.assertIn("a bug in my own code (AttributeError in repair.py", self.own_bug())
        self.assertIn("isn't fixed yet", self.own_bug())
        [row] = self.repairs.listing().data["repairs"]
        self.assertEqual((row["number"], row["times"]), (1, 2))
        text = (self.folder / row["file"]).read_text(encoding="utf-8")
        self.assertIn("`src/laptop_agent/repair.py`", text)
        self.assertIn("test that fails first", text)
        self.assertNotIn("nvapi-", text)

    def test_the_machines_errors_are_not_bugs_in_the_app(self) -> None:
        self.assertEqual(self.bug(PermissionError), "")
        try:
            raise ValueError("raised here, not in the app")
        except ValueError as exc:
            self.assertEqual(self.repairs.bug(exc, "x", "x"), "")
        self.assertEqual(self.repairs.listing().data["repairs"], [])

    def test_an_action_no_tool_can_do_is_said_plainly_and_written_up(self) -> None:
        for asked in ("compress my photos folder", "can you empty the recycle bin", "zip these files on my desktop"):
            with self.subTest(asked):
                self.assertIn("nothing was changed on your laptop", self.repairs.missing_ability(asked))
        self.assertEqual(len(self.repairs.listing().data["repairs"]), 3)

    def test_talk_is_not_a_missing_ability(self) -> None:
        for asked in (
            "how do i compress a folder",
            "create a file upload form in react",
            "delete a folder in python",
            "write a poem about my desktop",
            "make me an app that tracks my habits and shows a chart of them every week",
            "what is a folder",
            "make an app called todo",
            "create a program",
            "print the fibonacci numbers",
            "i want to move to a new apartment",
        ):
            with self.subTest(asked):
                self.assertEqual(self.repairs.missing_ability(asked), "")

    def test_a_repair_that_is_done_leaves_the_list_and_its_number_is_not_reused_while_later_ones_stand(self) -> None:
        first, second = self.repairs.want("zip it"), self.repairs.want("fly it")
        self.assertTrue(self.repairs.done(first).ok)
        self.assertFalse(self.repairs.done(first).ok)
        self.assertEqual([row["number"] for row in self.repairs.listing().data["repairs"]], [second])
        self.assertEqual(self.repairs.want("sail it"), second + 1)
        self.assertEqual(len(list(self.folder.glob("repair-*.md"))), 2)

    def test_a_trouble_with_the_assistant_is_said_once_a_day(self) -> None:
        slow = Finding("warning", "Chat model slower than usual", "6 s, usually 1 s.", key="slow:chat:fast")
        self.assertIn("slower than usual", self.repairs.notice([slow]))
        self.assertEqual(self.repairs.notice([slow]), "")
        broken = Finding("problem", "Deep model", "Retired.", "Check it.", key="tier:ultra:broken")
        self.assertNotIn("slower", self.repairs.notice([slow, broken]))
        with acting_as(PERSONAL):
            self.assertEqual(self.repairs.notice([Finding("problem", "x", "y", key="z")]), "")


class _Raises:
    def __init__(self, error: type[Exception]) -> None:
        self.error = error

    def __truediv__(self, other: str) -> None:
        raise self.error("boom")


class TurnTests(unittest.TestCase):
    build = test_orchestrator.OrchestratorTests.build
    config = test_orchestrator.OrchestratorTests.config

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.orch = self.build(Path(temp.name))
        self.orch._repairs()._wait = 0
        self.calls = 0

    def say(self, text: str, **options) -> ToolResult:
        return asyncio.run(self.orch.handle(text, **options))

    def workspace(self, *results: ToolResult | Exception) -> None:
        def create(request: str) -> ToolResult:
            outcome = results[min(self.calls, len(results) - 1)]
            self.calls += 1
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        self.orch._workspace_tool_cache = SimpleNamespace(create=create)

    def test_a_request_in_words_and_a_typed_command_are_both_repaired(self) -> None:
        for text in ("create a folder called trips on my desktop", "workspace a folder called trips"):
            with self.subTest(text):
                self.calls = 0
                self.workspace(ToolResult.failure("No plan.", retry="model"), ToolResult.success("Created it."))
                result = self.say(text)
                self.assertTrue(result.ok)
                self.assertEqual(self.calls, 2)
                self.assertIn("The first try failed (No plan), so I ran it again and it worked.", result.message)

    def test_only_the_part_that_failed_runs_again(self) -> None:
        self.workspace(ToolResult.failure("No plan.", retry="model"), ToolResult.success("Created it."))
        result = self.say("remind me to call mom tomorrow at 5pm and create a folder called trips on my desktop")
        self.assertEqual(self.calls, 2)
        self.assertEqual(len(self.orch.context.reminders.list()), 1, result.message)
        self.assertIn("ran it again and it worked", result.message)

    def test_a_refused_card_is_not_asked_again(self) -> None:
        self.workspace(ApprovalDenied("Create folder"))
        with self.assertRaises(ApprovalDenied):
            self.say("create a folder called trips on my desktop")
        self.say("remind me to call mom tomorrow at 5pm and create a folder called trips on my desktop")
        self.assertEqual(self.calls, 2, "each request asked once")
        self.assertEqual(self.orch._repairs().listing().data["repairs"], [])

    def test_a_scheduled_job_is_not_run_twice(self) -> None:
        self.workspace(ToolResult.failure("No plan.", retry="model"))
        asyncio.run(self.orch.handle("workspace a folder called trips", _allow_planner=False))
        self.assertEqual(self.calls, 1)
        for job in ("multi workspace a folder ;; time", "workflow workspace a folder ;; time"):
            with self.subTest(job):
                self.calls = 0
                asyncio.run(self.orch.handle(job, _allow_planner=False))
                self.assertEqual(self.calls, 1, "a job's step was repaired as if the user had asked for it")

    def test_a_step_of_the_users_own_workflow_is_repaired_and_said_once(self) -> None:
        self.workspace(ToolResult.failure("No plan.", retry="model"), ToolResult.success("Created it."))
        result = self.say("workflow workspace a folder ;; time")
        self.assertEqual(self.calls, 2)
        self.assertEqual(result.message.count("ran it again and it worked"), 1)

    def test_a_bug_reaches_the_user_as_one_and_is_listed(self) -> None:
        self.orch._workspace_tool_cache = SimpleNamespace()  # so the app's own line raises
        result = self.say("create a folder called trips on my desktop")
        self.assertFalse(result.ok)
        self.assertIn("a bug in my own code", result.message)
        self.assertIn("repair #1", result.message)
        self.assertIn("#1", self.say("repairs").message)
        self.assertTrue(self.say("repair done 1").ok)

    def test_a_library_that_chokes_on_the_input_is_not_called_a_bug_of_mine(self) -> None:
        def broken(*args, **kwargs):
            raise RuntimeError("the file is damaged")

        self.orch.context.files.read_text = broken
        message = self.say("read file notes.txt").message
        self.assertNotIn("a bug in my own code", message)
        self.assertIn("out of test_repair.py, which I call from agents/dispatch_core.py", message)

    def test_fix_yourself_writes_up_the_last_request(self) -> None:
        self.assertFalse(self.say("fix yourself").ok)
        history = [{"role": "user", "text": "fold my laundry"}, {"role": "assistant", "text": "I can't."}]
        self.assertIn("repair #1", self.say("fix yourself", history=history).message)

    def test_a_chat_answer_to_an_action_says_nothing_was_done(self) -> None:
        said: list[str] = []
        self.orch.planner = test_orchestrator.Planner(_Talker())
        result = self.say("compress my photos folder", on_token=said.append)
        self.assertIn("nothing was changed on your laptop", result.message)
        self.assertIn("nothing was changed on your laptop", "".join(said), "a streamed reply never showed it")

    def test_the_forms_are_the_owners(self) -> None:
        with acting_as(PERSONAL):
            for command in ("repairs", "repair last", "repair done 1"):
                self.assertIsNotNone(refused_command(command), command)

    def test_the_words_for_it(self) -> None:
        planner = HeuristicPlannerProvider()
        for text, command in {
            "fix yourself": "repair last",
            "repair yourself so you can do that": "repair last",
            "learn to do that": "repair last",
            "what needs repairing": "repairs",
        }.items():
            self.assertEqual(planner.plan(text, "", {}).command, command, text)
        for text in ("fix it", "fix my bike", "fix yourself a drink", "how do i repair a tyre"):
            self.assertNotIn("repair", planner.plan(text, "", {}).command or "", text)


class _Talker:
    """A chat model that answers everything as if it had done it."""

    def plan(self, text, available_commands, memory_profile, history=None):
        from laptop_agent.planner.core import PlanDecision

        return PlanDecision(action="chat", confidence=0.9, explanation="chat")

    def answer(self, text, memory_profile, model=None, history=None):
        return "Done!"


class WriterTests(unittest.TestCase):
    def test_the_second_try_asks_the_next_tier(self) -> None:
        from laptop_agent import repair
        from laptop_agent.agents.orchestrator import AgentOrchestrator

        def tier(name: str):
            return SimpleNamespace(provider=SimpleNamespace(answer=lambda prompt, facts, max_tokens=None: name))

        holder = AgentOrchestrator.__new__(AgentOrchestrator)
        holder.smart_planner, holder.planner, holder.fallback_planner = tier("smart"), tier("fast"), tier("backup")
        write = holder._build_document_writer()
        self.assertEqual(write("x"), "smart")
        token = repair._second.set(True)
        self.addCleanup(repair._second.reset, token)
        self.assertEqual(write("x"), "fast")


if __name__ == "__main__":
    unittest.main()

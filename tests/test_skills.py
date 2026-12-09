from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from test_everyday_requests import Everyday

from laptop_agent.access import acting_as
from laptop_agent.accounts import Principal
from laptop_agent.reasoning import AgentRunResult, AgentStep
from laptop_agent.skills import MAX_STEPS, replayable, skill_name


class ReplayableTests(unittest.TestCase):
    def test_only_steps_that_worked_and_never_another_run(self) -> None:
        steps = [
            {"command": "remember colour = blue", "status": "ok"},
            {"command": "read C:/missing.txt", "status": "failed"},
            {"command": "shell del everything", "status": "blocked"},
            {"command": "skill run other", "status": "ok"},
            {"command": "workflow a ;; b", "status": "ok"},
            {"command": "delegate research x", "status": "ok"},
            {"command": "memory", "status": "ok"},
            "not a step",
        ]
        self.assertEqual(replayable(steps), ["remember colour = blue", "memory"])

    def test_a_skill_is_capped(self) -> None:
        steps = [{"command": f"remember n{index} = {index}", "status": "ok"} for index in range(MAX_STEPS + 5)]
        self.assertEqual(len(replayable(steps)), MAX_STEPS)

    def test_names_are_plain_words(self) -> None:
        self.assertEqual(skill_name("  Morning   Routine "), "morning routine")
        for bad in ("", "../etc", "a" * 41, "-dash first"):
            self.assertIsNone(skill_name(bad), bad)


class SkillCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.everyday = Everyday(self.tmp, llm="none")
        self.orchestrator = self.everyday.orchestrator

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def say(self, text: str):
        return self.everyday.say(text)[0]

    def test_a_workflow_is_saved_and_replayed_step_by_step(self) -> None:
        ran = self.say("workflow remember colour = blue ;; memory ;; read C:/definitely/missing.txt")
        self.assertFalse(ran.ok, "the third step fails and stops the workflow")
        saved = self.say("skill save Morning Routine")
        self.assertTrue(saved.ok, saved.message)
        self.assertEqual(saved.data["commands"], ["remember colour = blue", "memory"])
        stored = json.loads((self.tmp / "skills.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["skills"]["morning routine"]["source"], "workflow 1")

        replay = self.say("skill run morning routine")
        self.assertTrue(replay.ok, replay.message)
        self.assertEqual(replay.data["skill"], "morning routine")
        self.assertEqual([step["command"] for step in replay.data["results"]], ["remember colour = blue", "memory"])
        self.assertEqual(self.orchestrator.context.workflows.latest()["run"], 2, "a replay is a workflow run")

    def test_the_newest_run_is_saved_and_a_risky_step_still_asks_when_replayed(self) -> None:
        self.say("workflow remember pet = cat ;; memory")
        steps = [
            AgentStep(index=0, thought="", command="memory", status="ok", message=""),
            AgentStep(index=1, thought="", command="shell echo hi", status="ok", message=""),
        ]
        self.orchestrator.context.agent_runs.record_run(AgentRunResult("tidy up", "done", "ok", steps))
        saved = self.say("skill save tidy")
        self.assertIn("from the agent run 1", saved.message)
        self.assertEqual(saved.data["commands"], ["memory", "shell echo hi"])

        self.everyday.approvals.clear()
        replay = self.say("skill run tidy")
        self.assertFalse(replay.ok, "the shell step is denied by this harness's gate")
        self.assertIn("critical", [risk for risk, _action in self.everyday.approvals])

    def test_list_forget_and_unknown_names(self) -> None:
        self.assertIn("No skills yet", self.say("skills").message)
        self.assertIn("Nothing to save yet", self.say("skill save first").message)
        self.say("workflow remember pet = cat ;; memory")
        self.say("skill save first")
        self.assertEqual(self.say("skills").data["skills"], ["first"])
        unknown = self.say("skill run second")
        self.assertFalse(unknown.ok)
        self.assertIn("Saved skills: first", unknown.message)
        self.assertTrue(self.say("skill forget first").ok)
        self.assertEqual(self.say("skills").data["skills"], [])

    def test_a_personal_account_cannot_run_a_skill(self) -> None:
        self.say("workflow remember pet = cat ;; memory")
        self.say("skill save first")
        with acting_as(Principal("p1", "pat", "personal")):
            result = self.say("skill run first")
        self.assertFalse(result.ok)
        self.assertEqual(self.orchestrator.context.workflows.latest()["run"], 1, "nothing was replayed")


if __name__ == "__main__":
    unittest.main()

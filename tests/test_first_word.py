"""A model tier that has not started its answer within `FIRST_WORD_SECONDS` is left for the next
tier, and counted as busy so the next turns skip it for a while. Live, on 2026-11-11 the fast and
smart tiers took 23-30s to start answering, and nothing moved on: a slow tier was never a failing one."""

from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import test_orchestrator as base

from laptop_agent.agents import chat_tiers
from laptop_agent.agents.orchestrator import AgentOrchestrator
from laptop_agent.model_status import DEGRADED
from laptop_agent.planner import Planner
from laptop_agent.planner.core import Thought
from laptop_agent.tracing import TurnTrace


class Streams:
    """A provider that waits `delay` seconds before its first word, then streams `words`."""

    def __init__(self, words: list[str], delay: float = 0.0, between: float = 0.0) -> None:
        self.words, self.delay, self.between, self.calls = words, delay, between, 0

    def stream_answer(self, *args, **kwargs):
        self.calls += 1
        time.sleep(self.delay)
        for word in self.words:
            yield word
            time.sleep(self.between)

    def answer(self, *args, **kwargs) -> str:
        return "".join(self.words)


class FirstWordTests(unittest.TestCase):
    def test_a_tier_that_does_not_start_in_time_is_left_and_counted_busy(self) -> None:
        heard: list[str] = []
        why: list[tuple[str, str]] = []
        with patch.object(chat_tiers, "FIRST_WORD_SECONDS", 0.2):
            started = time.monotonic()
            reply = AgentOrchestrator._tier_reply(
                Streams(["late"], delay=1.0), "hi", {}, [], heard.append, failures=why
            )
            waited = time.monotonic() - started
        self.assertEqual(reply, "")
        self.assertEqual(heard, [])
        self.assertLess(waited, 0.8)
        self.assertEqual(why[-1][0], DEGRADED)
        self.assertIn("did not start", why[-1][1])

    def test_a_tier_that_starts_in_time_is_not_cut_off_later(self) -> None:
        heard: list[str] = []
        with patch.object(chat_tiers, "FIRST_WORD_SECONDS", 0.2):
            reply = AgentOrchestrator._tier_reply(
                Streams(["a", "b", "c"], between=0.15), "hi", {}, [], heard.append, failures=[]
            )
        self.assertEqual(reply, "abc")
        self.assertEqual(heard, ["a", "b", "c"])

    def test_a_stream_that_breaks_still_falls_back_and_clears_what_it_showed(self) -> None:
        class Breaks:
            def stream_answer(self, *args):
                yield "partial"
                raise TimeoutError("interrupted")

        heard: list[str] = []

        def token(text: str) -> None:
            heard.append(text)

        token.reset = heard.clear  # type: ignore[attr-defined]
        self.assertEqual(AgentOrchestrator._tier_reply(Breaks(), "hi", {}, [], token), "")
        self.assertEqual(heard, [])

    def test_chat_moves_to_the_next_tier_and_skips_the_slow_one_next_time(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = base.OrchestratorTests("config").build(Path(raw))
            slow, quick = Streams(["slow"], delay=1.0), Streams(["quick answer"])
            orchestrator.planner = Planner(slow)
            orchestrator.smart_planner = Planner(quick)
            orchestrator.ultra_planner = None
            orchestrator.fallback_planner = None
            heard: list[str] = []
            with patch.object(chat_tiers, "FIRST_WORD_SECONDS", 0.2):
                for _ in range(2):
                    heard.clear()
                    result = asyncio.run(
                        orchestrator.handle("tell me something about otters please", on_token=heard.append)
                    )
                    self.assertIn("quick answer", result.message)
            self.assertFalse(orchestrator.model_status.should_attempt("fast"))
            self.assertEqual(slow.calls, 1)  # the second turn did not wait on it again

    @staticmethod
    def thinking_sink() -> tuple[object, list[str], list[str]]:
        answer: list[str] = []
        thoughts: list[str] = []

        def token(text: str) -> None:
            answer.append(text)

        token.thoughts = thoughts.append  # type: ignore[attr-defined]
        return token, answer, thoughts

    def test_thoughts_reach_the_thinking_sink_and_never_the_reply(self) -> None:
        class Thinks:
            def stream_answer(self, *args, thoughts=False):
                if thoughts:
                    yield Thought("first, ")
                    yield Thought("then.")
                yield "Answer"

        token, answer, thoughts = self.thinking_sink()
        self.assertEqual(AgentOrchestrator._tier_reply(Thinks(), "hi", {}, [], token), "Answer")
        self.assertEqual((answer, thoughts), (["Answer"], ["first, ", "then."]))
        # A sink that shows no thinking is never offered any.
        heard: list[str] = []
        self.assertEqual(AgentOrchestrator._tier_reply(Thinks(), "hi", {}, [], heard.append), "Answer")
        self.assertEqual(heard, ["Answer"])

    def test_a_tier_visibly_thinking_is_not_left_for_the_next(self) -> None:
        class SlowThinker:
            def stream_answer(self, *args, thoughts=False):
                # Gaps longer than the watchdog's 0.1 s poll, so it looks at its deadline between thoughts.
                for _ in range(5):
                    yield Thought("still working ")
                    time.sleep(0.15)
                yield "Done thinking"

        token, answer, thoughts = self.thinking_sink()
        why: list[tuple[str, str]] = []
        with patch.object(chat_tiers, "FIRST_WORD_SECONDS", 0.2):
            reply = AgentOrchestrator._tier_reply(SlowThinker(), "hi", {}, [], token, failures=why)
        self.assertEqual(reply, "Done thinking")
        self.assertEqual(len(thoughts), 5)
        self.assertEqual(why, [])

    @staticmethod
    def resettable_thinking_sink() -> tuple[object, list[str], list[str], list[bool]]:
        token, answer, thoughts = FirstWordTests.thinking_sink()
        resets: list[bool] = []

        def reset() -> None:
            resets.append(True)
            thoughts.clear()

        token.reset = reset  # type: ignore[attr-defined]
        return token, answer, thoughts, resets

    def test_a_tier_that_only_thinks_clears_its_thoughts_for_the_next(self) -> None:
        class ThinksOnly:
            def stream_answer(self, *args, thoughts=False):
                yield Thought("pondering, ")
                yield Thought("still pondering")

        token, answer, thoughts, resets = self.resettable_thinking_sink()
        self.assertEqual(AgentOrchestrator._tier_reply(ThinksOnly(), "hi", {}, [], token), "")
        self.assertEqual(resets, [True], "the page kept a failed tier's thinking for the next tier")
        self.assertEqual((answer, thoughts), ([], []))

    def test_a_tier_still_thinking_when_the_answer_is_due_is_left(self) -> None:
        class ThinksOnAndOn:
            def stream_answer(self, *args, thoughts=False):
                for _ in range(60):
                    yield Thought("more ")
                    time.sleep(0.05)
                yield "too late"

        token, answer, _thoughts, resets = self.resettable_thinking_sink()
        why: list[tuple[str, str]] = []
        with patch.object(chat_tiers, "ANSWER_AFTER_THOUGHT_SECONDS", 0.4):
            started = time.monotonic()
            reply = AgentOrchestrator._tier_reply(ThinksOnAndOn(), "hi", {}, [], token, failures=why)
            waited = time.monotonic() - started
        self.assertEqual(reply, "")
        self.assertEqual(answer, [])
        self.assertLess(waited, 1.5, "a tier that kept thinking held the turn")
        self.assertEqual(resets, [True])
        self.assertEqual(why[-1][0], DEGRADED)
        self.assertIn("without starting its answer", why[-1][1])

    def test_the_turn_trace_keeps_the_thinking_sink(self) -> None:
        token, _answer, thoughts = self.thinking_sink()
        traced = AgentOrchestrator._traced_tokens(token, TurnTrace())
        traced.thoughts("hmm")  # type: ignore[attr-defined]
        self.assertEqual(thoughts, ["hmm"])


if __name__ == "__main__":
    unittest.main()

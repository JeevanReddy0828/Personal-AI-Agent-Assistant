from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_orchestrator as base

from laptop_agent.app import _build_openrouter_planner
from laptop_agent.config import PoolMemberConfig, _backup_pool
from laptop_agent.health import setup_report, system_health
from laptop_agent.model_pool import EXHAUSTED, HAND_ON_SECONDS, POOL_RETRY_STATUSES, Member, ModelPool, QuotaLedger
from laptop_agent.model_status import BROKEN, DEGRADED
from laptop_agent.planner import PlanDecision, Planner
from laptop_agent.planner.core import Thought


class Fake:
    """A pool member that answers, fails or streams as told, and counts its calls."""

    def __init__(self, reply=None, failure=(DEGRADED, "HTTP 503"), tokens=(), ping=True, raise_after=None):
        self.reply, self.failure, self.tokens, self.ping_ok, self.raise_after = (
            reply,
            failure,
            tokens,
            ping,
            raise_after,
        )
        self.calls: list[dict[str, object]] = []

    def answer(
        self, text, memory_profile, model=None, history=None, max_tokens=None, context_query=None, on_failure=None
    ):
        self.calls.append({"model": model, "max_tokens": max_tokens})
        if not self.reply and on_failure is not None:
            on_failure(*self.failure)
        return self.reply

    def stream_answer(
        self, text, memory_profile, model=None, history=None, context_query=None, on_failure=None, thoughts=False
    ):
        self.calls.append({"model": model, "thoughts": thoughts})
        for index, token in enumerate(self.tokens):
            if self.raise_after is not None and index == self.raise_after:
                raise ConnectionResetError("dropped")
            yield token
        if not self.tokens and on_failure is not None:
            on_failure(*self.failure)

    def ping(self, on_failure=None):
        self.calls.append({"ping": True})
        if not self.ping_ok and on_failure is not None:
            on_failure(*self.failure)
        return self.ping_ok


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 4, 23, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class QuotaLedgerTests(unittest.TestCase):
    def test_counts_requests_against_a_cap(self) -> None:
        ledger = QuotaLedger()
        ledger.try_spend("groq", None)
        ledger.try_spend("groq", None)
        self.assertEqual(ledger.used("groq"), 2)
        self.assertEqual(ledger.left("groq", 3), 1)
        self.assertIsNone(ledger.left("groq", None))
        self.assertEqual(ledger.used("openrouter"), 0)

    def test_a_restart_remembers_today(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "model_pool.json"
            clock = Clock()
            QuotaLedger(path, clock).try_spend("openrouter", None)
            self.assertEqual(QuotaLedger(path, clock).used("openrouter"), 1)

    def test_a_new_utc_day_starts_from_zero(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "model_pool.json"
            clock = Clock()
            ledger = QuotaLedger(path, clock)
            ledger.try_spend("groq", None)
            clock.now += timedelta(hours=2)  # past midnight UTC
            self.assertEqual(ledger.used("groq"), 0)
            self.assertEqual(QuotaLedger(path, clock).used("groq"), 0)  # yesterday's file is ignored

    def test_a_damaged_file_starts_empty(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "model_pool.json"
            path.write_text("{not json", encoding="utf-8")
            ledger = QuotaLedger(path, Clock())
            self.assertEqual(ledger.used("groq"), 0)
            ledger.try_spend("groq", None)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["used"], {"groq": 1})


class PoolAnswerTests(unittest.TestCase):
    def test_the_first_member_that_answers_is_used(self) -> None:
        first, second = Fake("from openrouter"), Fake("from groq")
        pool = ModelPool([Member("openrouter", first, 50), Member("groq", second, 1000)])
        self.assertEqual(pool.answer("hi", {}), "from openrouter")
        self.assertEqual(second.calls, [])
        self.assertEqual(pool.ledger.used("openrouter"), 1)

    def test_a_failing_member_hands_the_same_call_to_the_next(self) -> None:
        first, second = Fake(failure=(BROKEN, "the API key was rejected - HTTP 401")), Fake("from groq")
        pool = ModelPool([Member("openrouter", first, 50), Member("groq", second, 1000)])
        self.assertEqual(pool.answer("hi", {}), "from groq")
        self.assertEqual(pool.status.status("openrouter"), "broken")
        # Broken waits 15 minutes: the next call goes straight to the member that works.
        self.assertEqual(pool.answer("again", {}), "from groq")
        self.assertEqual(len(first.calls), 1)

    def test_a_member_at_its_daily_allowance_is_not_sent_a_request(self) -> None:
        first, second = Fake("from openrouter"), Fake("from groq")
        pool = ModelPool([Member("openrouter", first, 2), Member("groq", second, 1000)])
        pool.ledger.try_spend("openrouter", None)
        pool.ledger.try_spend("openrouter", None)
        self.assertEqual(pool.answer("hi", {}), "from groq")
        self.assertEqual(first.calls, [])
        self.assertEqual(pool.snapshot()[0]["state"], EXHAUSTED)

    def test_every_member_failing_reports_the_last_reason_by_name(self) -> None:
        pool = ModelPool([Member("openrouter", Fake(), 50), Member("groq", Fake(failure=(DEGRADED, "HTTP 429")), 1000)])
        why: list[tuple[str, str]] = []
        self.assertIsNone(pool.answer("hi", {}, on_failure=lambda *reason: why.append(reason)))
        self.assertEqual(why, [(DEGRADED, "groq: HTTP 429")])

    def test_nothing_usable_is_busy_not_broken_and_sends_nothing(self) -> None:
        member = Fake("never")
        pool = ModelPool([Member("openrouter", member, 1)])
        pool.ledger.try_spend("openrouter", None)
        why: list[tuple[str, str]] = []
        self.assertIsNone(pool.answer("hi", {}, on_failure=lambda *reason: why.append(reason)))
        self.assertEqual(member.calls, [])
        self.assertEqual(why[0][0], DEGRADED)
        self.assertIn("today's free requests", why[0][1])

    def test_a_model_override_is_not_passed_to_a_member(self) -> None:
        member = Fake("ok")
        ModelPool([Member("groq", member)]).answer("hi", {}, "nvidia/some-model", None, max_tokens=400)
        self.assertEqual(member.calls, [{"model": None, "max_tokens": 400}])


class PoolStreamTests(unittest.TestCase):
    def test_a_member_that_never_starts_hands_the_stream_on(self) -> None:
        first, second = Fake(), Fake(tokens=("Hel", "lo"))
        pool = ModelPool([Member("openrouter", first, 50), Member("groq", second, 1000)])
        self.assertEqual("".join(pool.stream_answer("hi", {}, thoughts=True)), "Hello")
        self.assertEqual(second.calls, [{"model": None, "thoughts": True}])
        self.assertEqual(pool.status.status("groq"), "ok")
        self.assertEqual(pool.status.status("openrouter"), "degraded")

    def test_a_stream_that_drops_after_starting_is_not_continued_by_another(self) -> None:
        first, second = Fake(tokens=("Hel", "lo"), raise_after=1), Fake(tokens=("other",))
        pool = ModelPool([Member("openrouter", first, 50), Member("groq", second, 1000)])
        seen: list[str] = []
        with self.assertRaises(OSError):
            for token in pool.stream_answer("hi", {}):
                seen.append(token)
        self.assertEqual(seen, ["Hel"])
        self.assertEqual(second.calls, [])

    def test_thinking_without_an_answer_ends_the_pool_turn(self) -> None:
        first, second = Fake(tokens=(Thought("hmm"),)), Fake(tokens=("answer",))
        pool = ModelPool([Member("openrouter", first, 50), Member("groq", second, 1000)])
        why: list[tuple[str, str]] = []
        tokens = list(pool.stream_answer("hi", {}, on_failure=lambda *reason: why.append(reason)))
        self.assertEqual(tokens, ["hmm"])
        self.assertEqual(second.calls, [])
        self.assertEqual(why, [(DEGRADED, "openrouter: gave no answer")])


class PoolPingAndHealthTests(unittest.TestCase):
    def test_a_ping_is_counted_and_falls_over(self) -> None:
        first, second = Fake(ping=False), Fake(ping=True)
        pool = ModelPool([Member("openrouter", first, 50), Member("groq", second, 1000)])
        self.assertTrue(pool.ping())
        self.assertEqual((pool.ledger.used("openrouter"), pool.ledger.used("groq")), (1, 1))

    def test_health_names_members_and_states_only(self) -> None:
        pool = ModelPool([Member("groq", Fake("ok"), 1000)])
        pool.answer("hi", {})
        orchestrator = SimpleNamespace(
            planner=SimpleNamespace(provider=object()),
            context=SimpleNamespace(obsidian=SimpleNamespace(available=lambda: False)),
            fallback_planner=Planner(pool),
        )
        health = system_health(orchestrator, None, SimpleNamespace(obsidian_vault=None))
        # Served without a token: names and states, no counts.
        self.assertEqual(health["llm"]["backup_pool"], [{"name": "groq", "state": "ok"}])

    def test_setup_names_the_pool(self) -> None:
        pool = ModelPool([Member("openrouter", Fake("ok"), 50), Member("groq", Fake("ok"), 1000)])
        orchestrator = SimpleNamespace(fallback_planner=Planner(pool))
        rows = setup_report(
            orchestrator,
            SimpleNamespace(openrouter_api_key=None),
            llm_reachable=None,
            stt_engine=None,
            tts_engine=None,
            ocr_engine=None,
            sign_in=False,
            lan_mode=False,
            find_spec=lambda name: None,
            which=lambda name: None,
            browser_engine=lambda: None,
        )
        backup = next(row for row in rows if row["key"] == "backup")
        self.assertEqual(backup["state"], "ready")
        self.assertIn("openrouter, groq", str(backup["detail"]))


class PoolConfigTests(unittest.TestCase):
    def read(self, **env: str) -> tuple[PoolMemberConfig, ...]:
        with patch.dict(os.environ, env, clear=True):
            return _backup_pool()

    def test_unset_is_no_pool(self) -> None:
        self.assertEqual(self.read(), ())

    def test_known_providers_get_their_defaults(self) -> None:
        members = self.read(
            LAPTOP_AGENT_BACKUP_POOL="openrouter, Groq,groq,bad-name,cloudflare",
            OPENROUTER_API_KEY="or-key",
            GROQ_API_KEY="gq-key",
            CLOUDFLARE_API_KEY="cf-key",
            CLOUDFLARE_ACCOUNT_ID="acct",
        )
        self.assertEqual([m.name for m in members], ["openrouter", "groq", "cloudflare"])
        openrouter, groq, cloudflare = members
        self.assertEqual((openrouter.api_key, openrouter.daily_requests), ("or-key", 50))
        self.assertEqual(
            (groq.base_url, groq.model, groq.daily_requests),
            ("https://api.groq.com/openai/v1", "openai/gpt-oss-120b", 1000),
        )
        self.assertEqual(cloudflare.base_url, "https://api.cloudflare.com/client/v4/accounts/acct/ai/v1")

    def test_overrides_and_gaps(self) -> None:
        members = self.read(
            LAPTOP_AGENT_BACKUP_POOL="openrouter,cloudflare,mine",
            OPENROUTER_DAILY_REQUESTS="1000",
            CLOUDFLARE_API_KEY="cf-key",
            MINE_API_KEY="k",
            MINE_BASE_URL="http://127.0.0.1:11434/v1",
            MINE_MODEL="small",
            MINE_DAILY_REQUESTS="0",
        )
        openrouter, cloudflare, mine = members
        self.assertEqual(openrouter.daily_requests, 1000)
        self.assertIsNone(cloudflare.base_url)  # no account id, so no address to call
        self.assertIsNone(mine.daily_requests)  # 0 or less: no cap counted


class PoolWiringTests(unittest.TestCase):
    def config(self, tmp: Path, *members: PoolMemberConfig) -> SimpleNamespace:
        return SimpleNamespace(
            data_dir=tmp,
            backup_pool=members,
            openrouter_api_key="or-key",
            openrouter_model="openai/gpt-oss-120b:free",
            openrouter_base_url="https://openrouter.ai/api/v1",
        )

    def test_a_pool_replaces_the_single_backup(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            groq = PoolMemberConfig("groq", "k", "openai/gpt-oss-120b", "https://api.groq.com/openai/v1", 1000)
            planner = _build_openrouter_planner(self.config(Path(raw), groq))
            self.assertIsInstance(planner.provider, ModelPool)
            self.assertEqual([m.name for m in planner.provider.members], ["groq"])
            self.assertEqual(planner.provider.ledger.path, Path(raw) / "model_pool.json")

    def test_an_incomplete_member_is_left_out_and_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            half = PoolMemberConfig("cloudflare", "k", "@cf/openai/gpt-oss-120b", None, 70)
            groq = PoolMemberConfig("groq", "k", "m", "https://api.groq.com/openai/v1", 1000)
            with patch("laptop_agent.app.record_failure") as recorded:
                planner = _build_openrouter_planner(self.config(Path(raw), half, groq))
            self.assertEqual([m.name for m in planner.provider.members], ["groq"])
            self.assertIn("CLOUDFLARE_BASE_URL", recorded.call_args.args[1])

    def test_no_complete_member_keeps_todays_backup(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            half = PoolMemberConfig("groq", None, "m", "https://api.groq.com/openai/v1", 1000)
            with patch("laptop_agent.app.record_failure"):
                planner = _build_openrouter_planner(self.config(Path(raw), half))
            self.assertNotIsInstance(planner.provider, ModelPool)
            self.assertEqual(planner.provider.base_url, "https://openrouter.ai/api/v1")


class PoolInTheLadderTests(unittest.TestCase):
    def test_the_backup_tier_answers_from_the_second_member(self) -> None:
        class LowConfRouter:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="", response=None)

        class DownFast:
            def plan(self, text, available_commands, memory_profile, history=None):
                return PlanDecision(action="chat", confidence=0.0, explanation="failed", response="(no model)")

            def answer(self, text, profile, model=None, history=None):
                return None

        class DownSmart:
            def answer(self, text, profile, model=None, history=None):
                return None

        exhausted, groq = Fake(failure=(DEGRADED, "HTTP 429")), Fake("groq backup answer")
        pool = ModelPool([Member("openrouter", exhausted, 50), Member("groq", groq, 1000)])
        with tempfile.TemporaryDirectory() as raw:
            o = base.OrchestratorTests("config").build(Path(raw))
            o.router = Planner(LowConfRouter())
            o.planner = Planner(DownFast())
            o.smart_planner = Planner(DownSmart())
            o.ultra_planner = None
            o.fallback_planner = Planner(pool)
            res = asyncio.run(o.handle("explain the tradeoffs of this design in depth"))
        self.assertIn("groq backup answer", res.message)
        self.assertEqual(res.data["planner"]["model"], "openrouter")
        # The tier answered, so it is healthy, though one of its members is not.
        self.assertEqual(o.model_status.status("openrouter"), "ok")
        self.assertEqual(pool.status.status("openrouter"), "degraded")


class ReviewFixTests(unittest.TestCase):
    """The fixes from the review of PR #353, each with the case it found."""

    def test_one_broken_member_does_not_make_the_pool_broken(self) -> None:
        busy, broken = (
            Fake(failure=(DEGRADED, "HTTP 429")),
            Fake(failure=(BROKEN, "the API key was rejected - HTTP 401")),
        )
        pool = ModelPool([Member("openrouter", busy, 50), Member("groq", broken, 1000)])
        why: list[tuple[str, str]] = []
        pool.answer("hi", {}, on_failure=lambda *reason: why.append(reason))
        self.assertEqual(why[0][0], DEGRADED)

    def test_every_member_broken_is_broken_even_while_they_cool_down(self) -> None:
        bad = (BROKEN, "the API key was rejected - HTTP 401")
        pool = ModelPool([Member("openrouter", Fake(failure=bad), 50), Member("groq", Fake(failure=bad), 1000)])
        first: list[tuple[str, str]] = []
        pool.answer("hi", {}, on_failure=lambda *reason: first.append(reason))
        self.assertEqual(first, [(BROKEN, "groq: the API key was rejected - HTTP 401")])
        later: list[tuple[str, str]] = []
        pool.answer("again", {}, on_failure=lambda *reason: later.append(reason))  # both skipped now
        self.assertEqual(later, [(BROKEN, "groq: the API key was rejected - HTTP 401")])

    def test_a_stream_is_not_handed_on_after_the_chat_stopped_waiting(self) -> None:
        now = [0.0]

        class Slow(Fake):
            def stream_answer(self, *args, **kwargs):
                now[0] += HAND_ON_SECONDS + 1  # a queue that took longer than the first-word deadline
                yield from super().stream_answer(*args, **kwargs)

        late, groq = Slow(), Fake(tokens=("too late",))
        pool = ModelPool([Member("openrouter", late, 50), Member("groq", groq, 1000)], clock=lambda: now[0])
        self.assertEqual(list(pool.stream_answer("hi", {})), [])
        self.assertEqual(groq.calls, [])
        self.assertEqual(pool.ledger.used("groq"), 0)

    def test_the_hand_on_budget_is_the_first_word_deadline(self) -> None:
        from laptop_agent.agents.chat_tiers import FIRST_WORD_SECONDS

        self.assertEqual(HAND_ON_SECONDS, FIRST_WORD_SECONDS)

    def test_a_member_that_raises_is_a_failed_member(self) -> None:
        from http.client import RemoteDisconnected

        class Dropping(Fake):
            def answer(self, *args, **kwargs):
                raise RemoteDisconnected("Remote end closed connection without response")

            def stream_answer(self, *args, **kwargs):
                raise RemoteDisconnected("Remote end closed connection without response")
                yield ""

            def ping(self, on_failure=None):
                raise RemoteDisconnected("Remote end closed connection without response")

        with patch("laptop_agent.model_pool.record_failure") as recorded:
            pool = ModelPool([Member("openrouter", Dropping(), 50), Member("groq", Fake("ok", tokens=("ok",)), 1000)])
            self.assertEqual(pool.answer("hi", {}), "ok")
            pool.status = type(pool.status)()  # forget the cooldown, to drive the stream the same way
            self.assertEqual(list(pool.stream_answer("hi", {})), ["ok"])
            pool.status = type(pool.status)()
            self.assertTrue(pool.ping())
        self.assertEqual(recorded.call_count, 3)  # every swallowed exception is in the failure log

    def test_a_member_whose_count_ran_out_meanwhile_is_not_sent_a_request(self) -> None:
        member = Fake("never")
        pool = ModelPool([Member("openrouter", member, 1)])
        pool.ledger.try_spend("openrouter", 1)
        with patch.object(pool.ledger, "left", return_value=1):  # the check another turn also passed
            self.assertIsNone(pool.answer("hi", {}))
        self.assertEqual(member.calls, [])

    def test_try_spend_stops_at_the_allowance(self) -> None:
        ledger = QuotaLedger()
        self.assertEqual([ledger.try_spend("groq", 2) for _ in range(3)], [True, True, False])
        self.assertEqual(ledger.used("groq"), 2)

    def test_diagnose_names_the_failing_members_settings(self) -> None:
        from laptop_agent.diagnosis import _ping_tier

        bad = Fake(ping=False, failure=(BROKEN, "the API key was rejected - HTTP 401"))
        pool = ModelPool([Member("groq", bad, 1000)])
        probe = _ping_tier(
            None,
            "openrouter",
            "Backup model",
            pool.ping,
            "OPENROUTER_MODEL",
            "OPENROUTER_API_KEY",
            "OPENROUTER_BASE_URL",
        )
        self.assertEqual(probe.state, "broken")
        self.assertIn("GROQ_API_KEY", probe.fix or "")
        self.assertNotIn("OPENROUTER", probe.fix or "")

    def test_a_pool_member_does_not_retry_a_429(self) -> None:
        import urllib.error

        from laptop_agent import connections
        from laptop_agent.planner.openai_compatible import OpenAICompatiblePlannerProvider

        self.assertNotIn(429, POOL_RETRY_STATUSES)
        self.assertIn(503, POOL_RETRY_STATUSES)
        calls: list[int] = []

        def refuse(request, timeout=None, **kwargs):
            calls.append(1)
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)

        with patch.object(connections, "urlopen", refuse), patch("laptop_agent.planner.openai_compatible.time.sleep"):
            member = OpenAICompatiblePlannerProvider("k", "m", retry_statuses=POOL_RETRY_STATUSES)
            self.assertIsNone(member.answer("hi", {}))
            self.assertEqual(len(calls), 1)
            calls.clear()
            self.assertIsNone(OpenAICompatiblePlannerProvider("k", "m").answer("hi", {}))
            self.assertEqual(len(calls), 3)  # the main tiers keep their retries

    def test_the_app_builds_members_without_the_429_retry(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            groq = PoolMemberConfig("groq", "k", "m", "https://api.groq.com/openai/v1", 1000)
            planner = _build_openrouter_planner(
                SimpleNamespace(data_dir=Path(raw), backup_pool=(groq,), openrouter_api_key=None, openrouter_model=None)
            )
        self.assertEqual(planner.provider.members[0].provider.retry_statuses, POOL_RETRY_STATUSES)


if __name__ == "__main__":
    unittest.main()

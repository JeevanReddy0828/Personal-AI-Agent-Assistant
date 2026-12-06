"""The backup model as a pool of free providers, each with its own daily allowance.

The backup tier used to be one OpenRouter model, whose free tier allows 50 requests a day.
A pool lets the backup draw on several free providers in turn (OpenRouter, Groq,
Cloudflare, ...): each call goes to the first member that is healthy and has requests left
today, and a member that fails hands the same call to the next one. Only when every member
has failed does the tier itself report a failure, so the ladder, health, Setup and
`diagnose` keep reading one backup tier as before.

A daily allowance is not "busy for a minute": retried every 60 seconds it costs every
backup turn a failing round trip until midnight. So each member's requests are counted per
UTC day, kept on disk so a restart does not forget them, and a member at its allowance is
skipped until the day turns.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from laptop_agent.failures import record_failure
from laptop_agent.model_status import BROKEN, DEGRADED, ModelStatus
from laptop_agent.planner.core import Thought
from laptop_agent.planner.openai_compatible import _RETRY_STATUS, classify_failure
from laptop_agent.storage import atomic_write_text, read_json

EXHAUSTED = "exhausted"
# Kept equal to chat_tiers.FIRST_WORD_SECONDS (a test holds them together): past it the chat has
# left the backup tier, so a stream that has not started is not handed to another member.
HAND_ON_SECONDS = 12.0
_MEMBER = re.compile(r"^[a-z][a-z0-9_]*$")
# A member does not retry 429: the next member is asked at once, and the request is counted once.
POOL_RETRY_STATUSES = _RETRY_STATUS - {429}

FailureSink = Callable[[str, str], None]


@dataclass(frozen=True)
class Member:
    """One provider in the pool. `daily_requests` None counts requests without a cap."""

    name: str
    provider: Any
    daily_requests: int | None = None


class QuotaLedger:
    """Requests sent to each member on the current UTC day, kept on disk when given a path.

    Every attempt counts, answered or not: OpenRouter counts failed attempts against the free
    allowance too, and undercounting would send requests a provider is going to refuse."""

    def __init__(self, path: Path | None = None, clock: Callable[[], datetime] | None = None) -> None:
        self.path = path
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._day = self._today()
        self._used: dict[str, int] = {}
        if path is not None:
            self._load()

    def _today(self) -> str:
        return self._clock().astimezone(UTC).date().isoformat()

    def _load(self) -> None:
        assert self.path is not None
        data = read_json(self.path, {})
        used = data.get("used")
        if data.get("day") != self._day or not isinstance(used, dict):
            return
        self._used = {str(name): count for name, count in used.items() if isinstance(count, int) and count > 0}

    def _roll_locked(self) -> None:
        today = self._today()
        if today != self._day:
            self._day, self._used = today, {}

    def used(self, name: str) -> int:
        with self._lock:
            self._roll_locked()
            return self._used.get(name, 0)

    def left(self, name: str, cap: int | None) -> int | None:
        """Requests left today, or None when the member has no cap."""
        if cap is None:
            return None
        return max(0, cap - self.used(name))

    def try_spend(self, name: str, cap: int | None) -> bool:
        """Count one request if the member has one left today, as a single step: checked and
        counted apart, two turns at once could both pass the check and go over the allowance."""
        with self._lock:
            self._roll_locked()
            used = self._used.get(name, 0)
            if cap is not None and used >= cap:
                return False
            self._used[name] = used + 1
            snapshot = {"day": self._day, "used": dict(self._used)}
        if self.path is None:
            return True
        try:
            atomic_write_text(self.path, json.dumps(snapshot, indent=2, sort_keys=True), backup=False)
        except OSError as exc:
            # The count still holds in memory for this run; only a restart would forget it.
            record_failure("llm/pool-ledger", exc, path=str(self.path))
        return True


class ModelPool:
    """A provider for the backup tier that hands each call to the first usable member."""

    def __init__(
        self,
        members: Sequence[Member],
        ledger: QuotaLedger | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.members = tuple(members)
        self.ledger = ledger or QuotaLedger()
        self._clock = clock
        # Each member's health, kept apart from the tiers': a member's failure must not mark
        # the whole backup tier busy while another member can still answer.
        self.status = ModelStatus()
        names = ", ".join(member.name for member in self.members)
        # Read by `diagnose` and Setup wording; never a model id, which health does not expose.
        self.model = f"pool: {names}"

    def _usable(self) -> list[Member]:
        return [
            member
            for member in self.members
            if self.ledger.left(member.name, member.daily_requests) != 0 and self.status.should_attempt(member.name)
        ]

    def _none_usable(self, on_failure: FailureSink | None) -> None:
        if on_failure is None:
            return
        broken = [member.name for member in self.members if self.status.status(member.name) == BROKEN]
        if broken and len(broken) == len(self.members):
            # Every member needs a human: say so, naming one, so the advice can name its settings.
            name = broken[-1]
            on_failure(BROKEN, f"{name}: {self.status.reason(name)}")
            return
        # Recovers on its own (a cooldown ends, the day turns), so it is busy.
        on_failure(DEGRADED, "every backup provider is cooling down or has used today's free requests")

    @staticmethod
    def _sink(why: list[tuple[str, str]]) -> FailureSink:
        return lambda kind, detail: why.append((kind, detail))

    def _failed(self, member: Member, why: list[tuple[str, str]]) -> tuple[str, str]:
        kind, detail = why[-1] if why else (DEGRADED, "gave no answer")
        self.status.record(member.name, False, reason=kind, detail=detail)
        return kind, f"{member.name}: {detail}"

    @staticmethod
    def _raised(member: Member, exc: Exception, why: list[tuple[str, str]]) -> None:
        # A member that raises instead of reporting (a dropped connection is not a URLError) is
        # a failed member, not the end of the pool.
        record_failure("llm/pool", exc, member=member.name)
        why.append(classify_failure(exc, member.name))

    @staticmethod
    def _report(failures: list[tuple[str, str]], on_failure: FailureSink | None) -> None:
        """The pool's failure: broken only when every member tried is broken, since a busy one
        will answer again in a minute and a broken tier is not tried for fifteen."""
        if on_failure is None or not failures:
            return
        kind = BROKEN if all(reason == BROKEN for reason, _ in failures) else DEGRADED
        on_failure(kind, failures[-1][1])

    def answer(
        self,
        text: str,
        memory_profile: dict[str, object],
        model: str | None = None,
        history: list[dict[str, str]] | None = None,
        max_tokens: int | None = None,
        context_query: str | None = None,
        on_failure: FailureSink | None = None,
    ) -> str | None:
        """The first member's answer that is not empty. ``model`` is ignored: a model id belongs
        to one provider, and each member answers with its own."""
        usable = self._usable()
        if not usable:
            self._none_usable(on_failure)
            return None
        failures: list[tuple[str, str]] = []
        for member in usable:
            if not self.ledger.try_spend(member.name, member.daily_requests):
                continue
            why: list[tuple[str, str]] = []
            try:
                reply = member.provider.answer(
                    text,
                    memory_profile,
                    None,
                    history,
                    max_tokens=max_tokens,
                    context_query=context_query,
                    on_failure=self._sink(why),
                )
            except Exception as exc:
                self._raised(member, exc, why)
                reply = None
            if reply:
                self.status.record(member.name, True)
                return reply
            failures.append(self._failed(member, why))
        if not failures:
            self._none_usable(on_failure)
        self._report(failures, on_failure)
        return None

    def stream_answer(
        self,
        text: str,
        memory_profile: dict[str, object],
        model: str | None = None,
        history: list[dict[str, str]] | None = None,
        context_query: str | None = None,
        on_failure: FailureSink | None = None,
        thoughts: bool = False,
    ) -> Iterator[str]:
        """Stream the first member that yields anything. Once a member has yielded, the pool
        stays with it: what the user has seen cannot be taken back and continued by another.

        Not handed on past HAND_ON_SECONDS: by then the chat has stopped waiting for this tier, and
        the stream is only being read to its end in the background, so the next member's request
        would be spent on an answer nobody sees."""
        usable = self._usable()
        if not usable:
            self._none_usable(on_failure)
            return
        began = self._clock()
        failures: list[tuple[str, str]] = []
        for member in usable:
            if failures and self._clock() - began >= HAND_ON_SECONDS:
                break
            if not self.ledger.try_spend(member.name, member.daily_requests):
                continue
            why: list[tuple[str, str]] = []
            started = answered = False
            try:
                for token in member.provider.stream_answer(
                    text,
                    memory_profile,
                    None,
                    history,
                    context_query=context_query,
                    on_failure=self._sink(why),
                    thoughts=thoughts,
                ):
                    started = True
                    answered = answered or not isinstance(token, Thought)
                    yield token
            except Exception as exc:
                self._raised(member, exc, why)
                if started:
                    self._failed(member, why)
                    raise
            if answered:
                self.status.record(member.name, True)
                return
            failures.append(self._failed(member, why))
            if started:
                # It thought aloud and never answered; the tier ladder moves on from here.
                break
        if not failures:
            self._none_usable(on_failure)
        self._report(failures, on_failure)

    def ping(self, on_failure: FailureSink | None = None) -> bool:
        """True when any usable member answers a one-token request. Each ping is a request,
        so it is counted like one."""
        usable = self._usable()
        if not usable:
            self._none_usable(on_failure)
            return False
        failures: list[tuple[str, str]] = []
        for member in usable:
            if not self.ledger.try_spend(member.name, member.daily_requests):
                continue
            why: list[tuple[str, str]] = []
            try:
                ok = bool(member.provider.ping(on_failure=self._sink(why)))
            except Exception as exc:
                self._raised(member, exc, why)
                ok = False
            if ok:
                self.status.record(member.name, True)
                return True
            failures.append(self._failed(member, why))
        if not failures:
            self._none_usable(on_failure)
        self._report(failures, on_failure)
        return False

    def snapshot(self) -> list[dict[str, str]]:
        """Each member's name and state for health, which is served without a token: no counts,
        keys or model ids. A used-up allowance shows as `exhausted`."""
        return [
            {
                "name": member.name,
                "state": EXHAUSTED
                if self.ledger.left(member.name, member.daily_requests) == 0
                else self.status.status(member.name),
            }
            for member in self.members
        ]


def member_named(detail: str) -> str | None:
    """The member a pool failure names (`"groq: the API key was rejected"`), if any."""
    head, sep, _ = detail.partition(": ")
    return head if sep and _MEMBER.match(head) else None

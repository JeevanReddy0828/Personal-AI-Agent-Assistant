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
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from laptop_agent.failures import record_failure
from laptop_agent.model_status import DEGRADED, ModelStatus
from laptop_agent.planner.core import Thought
from laptop_agent.planner.openai_compatible import classify_failure
from laptop_agent.storage import atomic_write_text, read_json

EXHAUSTED = "exhausted"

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

    def spend(self, name: str) -> None:
        with self._lock:
            self._roll_locked()
            self._used[name] = self._used.get(name, 0) + 1
            snapshot = {"day": self._day, "used": dict(self._used)}
        if self.path is None:
            return
        try:
            atomic_write_text(self.path, json.dumps(snapshot, indent=2, sort_keys=True), backup=False)
        except OSError as exc:
            # The count still holds in memory for this run; only a restart would forget it.
            record_failure("llm/pool-ledger", exc, path=str(self.path))


class ModelPool:
    """A provider for the backup tier that hands each call to the first usable member."""

    def __init__(self, members: Sequence[Member], ledger: QuotaLedger | None = None) -> None:
        self.members = tuple(members)
        self.ledger = ledger or QuotaLedger()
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
        # Recovers on its own (a cooldown ends, the day turns), so it is busy, never broken.
        on_failure(DEGRADED, "every backup provider is cooling down or has used today's free requests")

    @staticmethod
    def _sink(why: list[tuple[str, str]]) -> FailureSink:
        return lambda kind, detail: why.append((kind, detail))

    def _failed(self, member: Member, why: list[tuple[str, str]]) -> tuple[str, str]:
        kind, detail = why[-1] if why else (DEGRADED, "gave no answer")
        self.status.record(member.name, False, reason=kind, detail=detail)
        return kind, f"{member.name}: {detail}"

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
        last: tuple[str, str] | None = None
        for member in usable:
            self.ledger.spend(member.name)
            why: list[tuple[str, str]] = []
            reply = member.provider.answer(
                text,
                memory_profile,
                None,
                history,
                max_tokens=max_tokens,
                context_query=context_query,
                on_failure=self._sink(why),
            )
            if reply:
                self.status.record(member.name, True)
                return reply
            last = self._failed(member, why)
        if on_failure is not None and last is not None:
            on_failure(*last)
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
        stays with it: what the user has seen cannot be taken back and continued by another."""
        usable = self._usable()
        if not usable:
            self._none_usable(on_failure)
            return
        last: tuple[str, str] | None = None
        for member in usable:
            self.ledger.spend(member.name)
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
            except (OSError, TimeoutError) as exc:
                why.append(classify_failure(exc, member.name))
                if started:
                    self._failed(member, why)
                    raise
            if answered:
                self.status.record(member.name, True)
                return
            last = self._failed(member, why)
            if started:
                # It thought aloud and never answered; the tier ladder moves on from here.
                break
        if on_failure is not None and last is not None:
            on_failure(*last)

    def ping(self, on_failure: FailureSink | None = None) -> bool:
        """True when any usable member answers a one-token request. Each ping is a request,
        so it is counted like one."""
        usable = self._usable()
        if not usable:
            self._none_usable(on_failure)
            return False
        last: tuple[str, str] | None = None
        for member in usable:
            self.ledger.spend(member.name)
            why: list[tuple[str, str]] = []
            if member.provider.ping(on_failure=self._sink(why)):
                self.status.record(member.name, True)
                return True
            last = self._failed(member, why)
        if on_failure is not None and last is not None:
            on_failure(*last)
        return False

    def snapshot(self) -> list[dict[str, object]]:
        """Each member's state for health: names and counts only, never a key or model id."""
        rows: list[dict[str, object]] = []
        for member in self.members:
            left = self.ledger.left(member.name, member.daily_requests)
            state = EXHAUSTED if left == 0 else self.status.status(member.name)
            rows.append(
                {
                    "name": member.name,
                    "state": state,
                    "used_today": self.ledger.used(member.name),
                    "daily_requests": member.daily_requests,
                }
            )
        return rows

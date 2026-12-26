"""Per-turn latency traces: where a turn actually spent its time.

Deliberately records timings and outcomes, never prompts or replies. The point is to
answer "why did that feel slow" without turning the trace file into a second, unguarded
copy of the conversation. The only text kept is the resolved command's **verb** (``image``,
``web search``, ``chat``) — a tool name, not something the user wrote.
"""

from __future__ import annotations

import json
import threading
import time
from bisect import bisect_left
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from laptop_agent.storage import atomic_write_text, read_json, synchronized

# The ring of recent traces holds 300 turns, about three weeks here: too short to see an
# hour-of-week pattern. So every turn's timings are also appended to `<name>_timings.jsonl`,
# one short line each, kept for ROLLUP_DAYS, and `hourly()` folds them into hours when asked.
# An append costs the same however long the history is; rewriting a 90-day rollup file on
# every turn measured 122ms at its worst. LATENCY_BUCKETS are the upper bounds (ms) of the
# buckets an hour counts, the last bucket being everything slower.
ROLLUP_DAYS = 90
LATENCY_BUCKETS = (250, 500, 1000, 2000, 4000, 8000, 16000, 32000)
_HISTOGRAMS = ("total_ms", "ttft_ms")
# Where the turn's time went, logged but not folded into hours; a line from before these were
# logged has none of them.
_STAGES = ("route_ms", "tool_ms", "tier_ms", "stt_ms", "reply_ms", "speak_ms")
# The page's marks for a voice turn, in the order they happen, as seconds since listening began.
# "stt" is missing when the browser's own recognizer transcribed. Anything later than
# VOICE_MAX_SECONDS is not one turn.
VOICE_MARKS = ("settle", "stt", "reply", "speak")
VOICE_MAX_SECONDS = 600.0


def _ms(seconds: float) -> int:
    return int(round(seconds * 1000))


# When the assistant counts as slower than its own usual (`slowdowns`). Replayed over two months of
# real turns: a slower median alone missed the outage of 2026-11-11, where two replies took 23-29 s
# and the next two fell back, and a plain "twice the usual" fired falsely 4 to 14 times per 200 turns.
# So a turn is bad when it fell back, failed or was far past the usual, and most of the last few must be.
RECENT_TURNS = 5
BAD_TO_OPEN = 4
BAD_TO_CLOSE = 1
BASELINE_TURNS = 60
MIN_BASELINE = 15
SLOWER_BY_MS = 1000
# Before there is a baseline, the wait after which chat gives a tier up (chat_tiers.FIRST_WORD_SECONDS;
# a test holds them together).
NO_BASELINE_MS = 12_000
RECENT_SPAN = timedelta(days=7)  # five turns spread over a month say nothing about now
STILL_CURRENT = timedelta(days=1)
_SERIES_KEPT = 400


@dataclass(frozen=True)
class Slowdown:
    """One kind of wait that is worse than its own usual, and the turns that say so."""

    series: str  # "chat" (time to the first word), "routing" or "voice"
    tier: str  # the tier asked for, for chat
    since: datetime
    bad: int
    fell_back: int
    turns: int
    now_ms: int | None
    usual_ms: int | None
    baseline: int


@dataclass(frozen=True)
class _Wait:
    at: datetime
    ms: int | None
    failed: bool


def _middle(values: list[int]) -> int | None:
    ordered = sorted(values)
    if not ordered:
        return None
    half = len(ordered) // 2
    return ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) // 2


def _too_long(usual: list[int], series: str) -> float:
    """The wait past which a turn is bad: twice the usual, a second over it and past nine in ten."""
    if len(usual) < MIN_BASELINE:
        return NO_BASELINE_MS if series == "chat" else float("inf")
    middle = _middle(usual) or 0
    ninth = sorted(usual)[int(0.9 * len(usual))]
    return max(2 * middle, middle + SLOWER_BY_MS, ninth)


def _slowdown(series: str, tier: str, waits: list[_Wait], now: datetime) -> Slowdown | None:
    """Walk one series oldest first and return the slowdown still open at its end, if any.

    The usual is taken from before the slowdown began, so a slow week does not become the usual that
    hides it - until it has lasted BASELINE_TURNS turns, when it is how things are now."""
    opened: int | None = None
    found: Slowdown | None = None
    for end in range(RECENT_TURNS, len(waits) + 1):
        window = waits[end - RECENT_TURNS : end]
        if opened is not None and end - opened > BASELINE_TURNS:
            opened = None
        start = end - RECENT_TURNS if opened is None else opened
        usual = [w.ms for w in waits[max(0, start - BASELINE_TURNS) : start] if w.ms is not None and not w.failed]
        limit = _too_long(usual, series)
        bad = [w.failed or (w.ms is not None and w.ms > limit) for w in window]
        if window[-1].at - window[0].at > RECENT_SPAN or sum(bad) <= BAD_TO_CLOSE:
            opened = None
        elif opened is None and sum(bad) >= BAD_TO_OPEN:
            opened = end - RECENT_TURNS + bad.index(True)
        found = None
        if opened is not None:
            found = Slowdown(
                series=series,
                tier=tier,
                since=waits[opened].at,
                bad=sum(bad),
                fell_back=sum(w.failed for w in window),
                turns=RECENT_TURNS,
                now_ms=_middle([w.ms for w in window if w.ms is not None]),
                usual_ms=_middle(usual) if len(usual) >= MIN_BASELINE else None,
                baseline=len(usual),
            )
    return found if found is not None and now - waits[-1].at <= STILL_CURRENT else None


@dataclass
class TurnTrace:
    """One turn's timing. Build with ``start()``, mark phases, then ``finish()``."""

    kind: str = "chat"  # "chat" | "command"
    verb: str = ""  # the resolved tool, e.g. "image" — never user text
    route_source: str = ""  # "heuristic" | "llm" | "direct"
    route_ms: int = 0
    tool_ms: int = 0
    ttft_ms: int | None = None  # time to first streamed token
    total_ms: int = 0
    model: str = ""  # tier that answered: fast | smart | ultra | openrouter
    requested_model: str = ""  # tier asked for, when it differed
    degraded: bool = False
    ok: bool = True
    at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    tier_source: str = ""  # what chose the chat tier: cue | laya | heuristic
    tier_ms: float | None = None  # time the tier decision took, when a decider ran

    # Monotonic marks, not part of the persisted record.
    _t0: float = field(default_factory=time.monotonic, repr=False, compare=False)
    _route_at: float | None = field(default=None, repr=False, compare=False)
    _tool_at: float | None = field(default=None, repr=False, compare=False)

    def route_done(self, source: str) -> None:
        self.route_source = source
        self.route_ms = _ms(time.monotonic() - self._t0)
        self._route_at = time.monotonic()
        emit_step("route", source=source, ms=self.route_ms)

    def tool_started(self) -> None:
        self._tool_at = time.monotonic()
        emit_step("tool", verb=self.verb, status="running")

    def tool_done(self, ok: bool = True) -> None:
        if self._tool_at is not None:
            self.tool_ms = _ms(time.monotonic() - self._tool_at)
        emit_step("tool", verb=self.verb, status="done" if ok else "failed", ms=self.tool_ms)

    def first_token(self) -> None:
        if self.ttft_ms is None:
            self.ttft_ms = _ms(time.monotonic() - self._t0)
            emit_step("first_token", ms=self.ttft_ms)

    def finish(self, ok: bool = True) -> TurnTrace:
        self.total_ms = _ms(time.monotonic() - self._t0)
        self.ok = ok
        return self

    def record(self) -> dict[str, object]:
        data = {key: value for key, value in asdict(self).items() if not key.startswith("_")}
        return data


# The turn being timed. A ContextVar rather than an attribute because the web server
# answers turns on worker threads and the routing code is several frames down: two
# concurrent turns must not write into each other's trace.
_CURRENT: ContextVar[TurnTrace | None] = ContextVar("turn_trace", default=None)


def current_trace() -> TurnTrace | None:
    return _CURRENT.get()


# The page's "how I worked it out" view: each routing decision as it is made. A step carries
# fixed labels, tool verbs and timings, never the user's words, for the same reason the trace
# file does not.
_STEPS: ContextVar[Callable[[dict[str, object]], None] | None] = ContextVar("turn_steps", default=None)


@contextmanager
def step_listener(listener: Callable[[dict[str, object]], None]) -> Iterator[None]:
    token = _STEPS.set(listener)
    try:
        yield
    finally:
        _STEPS.reset(token)


def emit_step(kind: str, **detail: object) -> None:
    listener = _STEPS.get()
    if listener is not None:
        listener({"kind": kind, **detail})


def begin_trace(trace: TurnTrace):
    return _CURRENT.set(trace)


def end_trace(token) -> None:
    _CURRENT.reset(token)


def _at_or_after(value: object, since: datetime) -> bool:
    """Whether a stored trace's time is at or after `since`; a time that cannot be read is
    treated as old, for the same reasons `_timing` drops a line it cannot read."""
    try:
        return datetime.fromisoformat(str(value)).astimezone(UTC) >= since
    except (ValueError, TypeError, OverflowError, OSError):
        return False


def _timing(line: str | bytes) -> dict[str, object] | None:
    """One line of the timing log, or None for a line that cannot be one (a torn last write,
    a hand edit, bytes that are not UTF-8): the log is read inside a user's turn, and the
    caller guards only OSError."""
    try:
        entry = json.loads(line)
        at = datetime.fromisoformat(entry["at"]).astimezone(UTC)
    except (ValueError, TypeError, KeyError, OverflowError, OSError):
        # OverflowError and OSError: a time that parses but cannot be placed in UTC (year 9999
        # behind a negative offset; on Windows, a naive one before 1970).
        return None
    if not (
        isinstance(entry, dict)
        and isinstance(entry.get("kind"), str)
        and isinstance(entry.get("tier"), str)
        and isinstance(entry.get("ok"), bool)
        and isinstance(entry.get("degraded"), bool)
    ):
        return None
    if any(entry.get(name) is not None and type(entry.get(name)) is not int for name in _HISTOGRAMS + _STAGES):
        return None
    return {**entry, "at": at}


class TraceStore:
    """A bounded ring of recent turn traces, persisted so history survives a restart, and a
    log of every turn's timings (`<name>_timings.jsonl`), kept for `ROLLUP_DAYS`."""

    def __init__(self, path: Path, max_traces: int = 300) -> None:
        self.path = Path(path)
        self.timings_path = self.path.with_name(self.path.stem + "_timings.jsonl")
        self.max_traces = max_traces
        self._lock = threading.Lock()
        self._traces: list[dict[str, object]] = []
        self._pruned_on = ""
        self._load()

    def _load(self) -> None:
        loaded = read_json(self.path, [])
        if isinstance(loaded, list):
            self._traces = [item for item in loaded if isinstance(item, dict)][-self.max_traces :]

    def _save(self) -> None:
        atomic_write_text(self.path, json.dumps(self._traces, indent=2, default=str), backup=False)

    def _timings(self) -> list[dict[str, object]]:
        # Bytes, decoded line by line inside _timing: decoding the whole file first raised
        # UnicodeDecodeError for one bad byte anywhere in it (Codex's review of #157).
        try:
            lines = self.timings_path.read_bytes().splitlines()
        except FileNotFoundError:
            return []
        return [timing for timing in map(_timing, lines) if timing is not None]

    def _log_timing(self, record: dict[str, object]) -> None:
        """Append one turn's timings: when, the tier that was asked for (so a turn that fell
        back counts against the tier that failed it), and how it went. Timings and outcomes
        only, like the record itself: no verb, nothing the user wrote. The route, the tier that
        answered and what chose it are fixed labels the code sets."""
        tier_ms = record.get("tier_ms")
        entry = {
            "at": record.get("at"),
            "kind": record.get("kind"),
            "tier": record.get("requested_model") or record.get("model") or "",
            "ok": record.get("ok") is not False,
            "degraded": bool(record.get("degraded")),
            **{name: record.get(name) for name in _HISTOGRAMS},
            "answered": record.get("model") or "",
            "route": record.get("route_source") or "",
            "route_ms": record.get("route_ms"),
            "tool_ms": record.get("tool_ms"),
            "tier_source": record.get("tier_source") or "",
            "tier_ms": round(tier_ms) if isinstance(tier_ms, (int, float)) else None,
        }
        self._append(entry)

    def _append(self, entry: dict[str, object]) -> bool:
        if _timing(json.dumps(entry)) is None:
            return False
            return
        day = str(entry["at"])[:10]
        if day != self._pruned_on:  # once a day: drop what has aged out, in one rewrite
            self._pruned_on = day
            oldest = datetime.fromisoformat(str(entry["at"])).astimezone(UTC) - timedelta(days=ROLLUP_DAYS)
            kept = [timing for timing in self._timings() if timing["at"] >= oldest]
            # No backup: the prune drops lines on purpose, and backing up the old copy meant
            # decoding the whole file as UTF-8 again, which one bad byte turns into an error.
            atomic_write_text(
                self.timings_path,
                "".join(json.dumps({**timing, "at": timing["at"].isoformat()}) + "\n" for timing in kept),
                backup=False,
            )
        with self.timings_path.open("a", encoding="utf-8", newline="\n") as log:
            log.write(json.dumps(entry) + "\n")
        return True

    @synchronized
    def log_voice(self, marks: object) -> bool:
        """Append a voice turn's wait, from the page's marks: transcription (`stt_ms`), transcript
        to first word (`reply_ms`), first word to first audio (`speak_ms`), and the whole wait from
        the end of the silence that closed the turn (`total_ms`). False, and nothing written, for marks that cannot
        be one turn: the page is a client, so its numbers are checked like any request's."""
        if not isinstance(marks, dict):
            return False
        seen: dict[str, float] = {}
        for name in VOICE_MARKS:
            value = marks.get(name)
            if value is None and name == "stt":
                continue
            if type(value) not in (int, float) or not 0 <= value <= VOICE_MAX_SECONDS:  # NaN fails both
                return False
            if seen and value < max(seen.values()):
                return False
            seen[name] = float(value)
        heard = seen.get("stt", seen["settle"])
        return self._append(
            {
                "at": datetime.now(UTC).isoformat(),
                "kind": "voice",
                "tier": "",
                "ok": True,
                "degraded": False,
                "total_ms": _ms(seen["speak"] - seen["settle"]),
                "ttft_ms": None,
                "stt_ms": _ms(heard - seen["settle"]) if "stt" in seen else None,
                "reply_ms": _ms(seen["reply"] - heard),
                "speak_ms": _ms(seen["speak"] - seen["reply"]),
            }
        )

    @synchronized
    def add(self, trace: TurnTrace) -> dict[str, object]:
        record = trace.record()
        self._traces.append(record)
        if len(self._traces) > self.max_traces:
            self._traces = self._traces[-self.max_traces :]
        self._save()
        self._log_timing(record)
        return record

    @synchronized
    def hourly(self) -> list[dict[str, object]]:
        """The timing log folded into hours (UTC), oldest first: turns, failures and fallbacks
        per kind and tier, and how many turns fell in each `LATENCY_BUCKETS` bucket for total
        time and for time to first token. The log is pruned to `ROLLUP_DAYS` once a day."""
        rows: dict[tuple[str, str, str], dict[str, object]] = {}
        for timing in self._timings():
            hour = timing["at"].strftime("%Y-%m-%dT%H")
            row = rows.setdefault(
                (hour, timing["kind"], timing["tier"]),
                {
                    "hour": hour,
                    "kind": timing["kind"],
                    "tier": timing["tier"],
                    "turns": 0,
                    "failed": 0,
                    "degraded": 0,
                    **{name: [0] * (len(LATENCY_BUCKETS) + 1) for name in _HISTOGRAMS},
                },
            )
            row["turns"] += 1
            row["failed"] += int(not timing["ok"])
            row["degraded"] += int(timing["degraded"])
            for name in _HISTOGRAMS:
                if timing.get(name) is not None:
                    row[name][bisect_left(LATENCY_BUCKETS, timing[name])] += 1
        return [rows[key] for key in sorted(rows)]

    @synchronized
    def slowdowns(self, now: datetime | None = None) -> list[Slowdown]:
        """Each wait that is worse than this assistant's own usual: the first word of a chat reply
        (per tier asked for), working out what was asked, and a voice turn. Read from the timing log
        alone, so it costs no model call. Tool time is left out: it includes the time an approval
        card waits for the user."""
        waits: dict[tuple[str, str], list[_Wait]] = {}
        for timing in sorted(self._timings(), key=lambda timing: timing["at"]):
            at, kind = timing["at"], timing["kind"]
            failed = bool(timing["degraded"]) or not timing["ok"]
            if kind == "chat" and timing["tier"] and (timing.get("ttft_ms") is not None or failed):
                waits.setdefault(("chat", timing["tier"]), []).append(_Wait(at, timing.get("ttft_ms"), failed))
            if timing.get("route") == "llm" and timing.get("route_ms") is not None:
                waits.setdefault(("routing", ""), []).append(_Wait(at, timing["route_ms"], False))
            if kind == "voice" and timing.get("total_ms") is not None:
                waits.setdefault(("voice", ""), []).append(_Wait(at, timing["total_ms"], False))
        moment = now or datetime.now(UTC)
        found = (_slowdown(series, tier, rows[-_SERIES_KEPT:], moment) for (series, tier), rows in waits.items())
        return [slowdown for slowdown in found if slowdown is not None]

    @synchronized
    def recent(self, limit: int = 25) -> list[dict[str, object]]:
        return list(self._traces[-limit:])[::-1]

    @synchronized
    def summary(self, limit: int = 100, since: datetime | None = None) -> dict[str, object]:
        """Medians, not means: one 300s ultra turn should not describe the other ninety-nine.
        With `since`, only the turns from then on: the traces outlive a restart."""
        window = self._traces[-limit:]
        if since is not None:
            window = [trace for trace in window if _at_or_after(trace.get("at"), since)]
        if not window:
            return {"turns": 0}
        chat = [t for t in window if t.get("kind") == "chat"]
        commands = [t for t in window if t.get("kind") == "command"]

        def median(values: list[int]) -> int | None:
            numbers = sorted(v for v in values if isinstance(v, int))
            if not numbers:
                return None
            middle = len(numbers) // 2
            if len(numbers) % 2:
                return numbers[middle]
            return (numbers[middle - 1] + numbers[middle]) // 2

        def pick(rows: list[dict[str, object]], key: str) -> list[int]:
            return [row.get(key) for row in rows if isinstance(row.get(key), int)]  # type: ignore[misc]

        llm_routed = sum(1 for t in window if t.get("route_source") == "llm")
        return {
            "turns": len(window),
            "chat_turns": len(chat),
            "command_turns": len(commands),
            "median_total_ms": median(pick(window, "total_ms")),
            "median_route_ms": median(pick(window, "route_ms")),
            "median_tool_ms": median(pick(commands, "tool_ms")),
            "median_ttft_ms": median(pick(chat, "ttft_ms")),
            "median_chat_total_ms": median(pick(chat, "total_ms")),
            # The share of turns that paid an LLM round-trip only to classify the request.
            "llm_routed": llm_routed,
            "llm_routed_pct": round(100.0 * llm_routed / len(window), 1),
            "degraded": sum(1 for t in window if t.get("degraded")),
            "failed": sum(1 for t in window if t.get("ok") is False),
        }

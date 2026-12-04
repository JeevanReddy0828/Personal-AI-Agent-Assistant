from __future__ import annotations

import json
import math
import re
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from laptop_agent.failures import record_failure
from laptop_agent.storage import synchronized

REDACTED = "[redacted]"

_SECRET_PATTERNS = (
    re.compile(r"\bnvapi-[A-Za-z0-9_\-]+"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
)
_BEARER = re.compile(r"\b(Bearer)\s+[^\s'\"]+", re.IGNORECASE)
_ASSIGNED = re.compile(r"\b(password|passcode)(\s*[=:]\s*)[^\s'\"&;,]+", re.IGNORECASE)
_TOKEN_CANDIDATE = re.compile(r"[A-Za-z0-9_\-+=]{32,}")


def _looks_random(token: str) -> bool:
    # A key or hash mixes letters and digits with few separators and spreads over many
    # characters; a long snake_case or kebab-case name does not.
    if not (any(c.isdigit() for c in token) and any(c.isalpha() for c in token)):
        return False
    if sum(c in "-_" for c in token) / len(token) > 0.1:
        return False
    counts = {c: token.count(c) for c in set(token)}
    entropy = -sum(n / len(token) * math.log2(n / len(token)) for n in counts.values())
    return entropy >= 3.0


def redact(value: Any) -> Any:
    """`value` with obvious secrets replaced by `[redacted]`, through dicts and lists."""
    if isinstance(value, str):
        for pattern in _SECRET_PATTERNS:
            value = pattern.sub(REDACTED, value)
        value = _BEARER.sub(rf"\1 {REDACTED}", value)
        value = _ASSIGNED.sub(rf"\1\2{REDACTED}", value)
        return _TOKEN_CANDIDATE.sub(lambda m: REDACTED if _looks_random(m.group()) else m.group(), value)
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def _typed_username(value: Any) -> str:
    # The sign-in form's username box is where people paste their password by mistake, and a
    # failed attempt is exactly that case: keep two characters, enough to tell a typo of a
    # known name from noise, never the rest. A hash would not do: unsalted, a short password
    # is recovered from it by brute force.
    text = str(value or "")
    return f"{text[:2]}... ({len(text)} chars)" if len(text) > 2 else "..."


@dataclass(frozen=True)
class AuditEvent:
    event_type: str
    payload: dict[str, Any]
    created_at: str


class AuditLogger:
    def __init__(self, path: Path) -> None:
        self.path = path

    # The audit log is append-only and was never rotated, so it grew for the life of the
    # install. Every approval, every risky action, forever. Rotating keeps one previous
    # generation, which is what an audit trail is actually read for - what happened
    # recently - without turning a local app into a disk-space problem.
    MAX_BYTES = 8 * 1024 * 1024

    def _rotate_if_large(self) -> None:
        try:
            if self.path.exists() and self.path.stat().st_size >= self.MAX_BYTES:
                previous = self._previous()
                previous.unlink(missing_ok=True)
                self.path.replace(previous)
        except OSError as exc:  # never let housekeeping lose the event being recorded
            record_failure("audit/rotate", exc, path=str(self.path))

    @synchronized
    def record(self, event_type: str, **payload: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._rotate_if_large()
        payload = redact(payload)
        if event_type == "signin_failed" and "username" in payload:
            payload["username"] = _typed_username(payload["username"])
        event = AuditEvent(
            event_type=event_type,
            payload=payload,
            created_at=datetime.now(UTC).isoformat(),
        )
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(event), sort_keys=True, default=str) + "\n")

    def _previous(self) -> Path:
        return self.path.with_suffix(self.path.suffix + ".1")

    @synchronized
    def tail(self, limit: int = 50) -> list[dict[str, Any]]:
        # Both generations, oldest first. Rotation moves the whole file aside, so straight
        # after one the current file holds a handful of lines and the rest of what the
        # caller asked for is in the previous generation - reading only `path` silently
        # returned however few had landed since. The default call is tail(50), so the
        # audit view went nearly empty for a while every time the log rotated.
        limit = max(1, limit)
        lines: deque[str] = deque(maxlen=limit)
        for path in (self._previous(), self.path):
            try:
                with path.open("r", encoding="utf-8", errors="replace") as handle:
                    lines.extend(handle)
            except FileNotFoundError:
                continue
            except OSError as exc:
                record_failure("audit/tail", exc, path=str(path))
        events: list[dict[str, Any]] = []
        for line in lines:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return events

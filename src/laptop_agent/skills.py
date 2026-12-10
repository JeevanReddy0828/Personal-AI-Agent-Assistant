"""Skills saved from finished runs: `skill save <name>` keeps the steps of the newest agent run
or workflow that worked, and `skill run <name>` plays them again as a workflow.

A skill is only the commands, never the results: each step goes through `handle()` again when it
runs, so it is routed, limited by the account and asked about at its own risk exactly as if it
were typed. Only steps that succeeded are kept, a step that ran another skill or workflow is
left out, and a skill holds at most MAX_STEPS.

`said()` turns plain words into those commands: "run my morning routine" (only when a skill of
that name is saved), "run my morning routine every day at 8am" (a scheduled `skill run`), "save
that as a skill called morning routine" and "what skills do I have".
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from laptop_agent.storage import atomic_write_text, read_json

MAX_STEPS = 20
_NAME = re.compile(r"[a-z0-9][a-z0-9 _-]{0,39}")
_NESTED = re.compile(r"^\s*(?:skill|workflow|autopilot|agent|delegate|multi)\b", re.IGNORECASE)


def skill_name(raw: str) -> str | None:
    name = " ".join(raw.strip().lower().split())
    return name if _NAME.fullmatch(name) else None


_RUN = re.compile(
    r"^\s*(?:please\s+)?(?P<verb>run|do|start|schedule)\s+(?:my\s+|the\s+)?(?P<rest>.+?)\s*[.!]*$", re.IGNORECASE
)
_WHEN = re.compile(
    r"\s+(?P<when>(?:every|each|daily|hourly|weekdays|weekends)\b.*"
    r"|on\s+(?:mon|tue|wed|thu|fri|sat|sun|week)[a-z]*\b.*)$",
    re.IGNORECASE,
)
_SAVE = re.compile(
    r"^\s*(?:please\s+)?(?:save|keep|remember)\s+(?:that|this|it|the\s+last\s+(?:run|workflow))\s+as\s+"
    r"(?:(?:a|my)\s+)?(?:(?:skill|routine)\s+(?:called|named)\s+(?P<named>.+?)|(?P<name>.+?)\s+(?:skill|routine))"
    r"\s*[.!]*$",
    re.IGNORECASE,
)
_LIST = re.compile(
    r"^\s*(?:(?:what|which)\s+skills\s+do\s+i\s+have|(?:list|show)\s+(?:me\s+)?(?:all\s+)?my\s+skills"
    r"|what\s+are\s+my\s+skills)\s*[?.!]*$",
    re.IGNORECASE,
)


def said(text: str, names: Callable[[], list[str]]) -> str | None:
    """The skill command plain words stand for, or None. Running one needs its exact saved name,
    so "run my errands" is only a skill when "errands" is one, and anything else is left alone."""
    if _LIST.match(text):
        return "skills"
    saved = _SAVE.match(text)
    if saved:
        name = skill_name(saved["named"] or saved["name"] or "")
        return f"skill save {name}" if name else None
    asked = _RUN.match(text)
    if not asked:
        return None
    rest, when = asked["rest"], None
    timed = _WHEN.search(rest)
    if timed:
        when = re.sub(r"^each\b", "every", timed["when"].strip(), flags=re.IGNORECASE)
        rest = rest[: timed.start()]
    if asked["verb"].lower() == "schedule" and when is None:
        return None
    saved_names = names()
    for candidate in (rest, re.sub(r"\s+(?:skill|routine)$", "", rest, flags=re.IGNORECASE)):
        name = skill_name(candidate)
        if name in saved_names:
            return f"schedule {when} :: skill run {name}" if when else f"skill run {name}"
    return None


def replayable(steps: list[object]) -> list[str]:
    """The commands of the steps that worked, in order, without ones that start another run."""
    commands: list[str] = []
    for step in steps:
        if not isinstance(step, dict) or step.get("status") != "ok":
            continue
        command = str(step.get("command") or "").strip()
        if command and not _NESTED.match(command):
            commands.append(command)
    return commands[:MAX_STEPS]


class SkillStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict[str, dict[str, object]]:
        data = read_json(self.path, {})
        skills = data.get("skills") if isinstance(data, dict) else None
        return skills if isinstance(skills, dict) else {}

    def _write(self, skills: dict[str, dict[str, object]]) -> None:
        atomic_write_text(self.path, json.dumps({"skills": skills}, indent=2))

    def save(self, name: str, commands: list[str], source: str) -> dict[str, object]:
        skills = self._read()
        entry: dict[str, object] = {
            "commands": commands,
            "source": source,
            "saved_at": datetime.now(UTC).isoformat(),
        }
        skills[name] = entry
        self._write(skills)
        return entry

    def get(self, name: str) -> dict[str, object] | None:
        return self._read().get(name)

    def names(self) -> list[str]:
        return sorted(self._read())

    def entries(self) -> list[dict[str, object]]:
        """Each skill with its name, steps, source and when it was saved, for the page."""
        return [{"name": name, **entry} for name, entry in sorted(self._read().items()) if isinstance(entry, dict)]

    def forget(self, name: str) -> bool:
        skills = self._read()
        if skills.pop(name, None) is None:
            return False
        self._write(skills)
        return True

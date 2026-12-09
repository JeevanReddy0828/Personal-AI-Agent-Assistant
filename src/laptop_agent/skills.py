"""Skills saved from finished runs: `skill save <name>` keeps the steps of the newest agent run
or workflow that worked, and `skill run <name>` plays them again as a workflow.

A skill is only the commands, never the results: each step goes through `handle()` again when it
runs, so it is routed, limited by the account and asked about at its own risk exactly as if it
were typed. Only steps that succeeded are kept, a step that ran another skill or workflow is
left out, and a skill holds at most MAX_STEPS. Proof of concept.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from laptop_agent.storage import atomic_write_text, read_json

MAX_STEPS = 20
_NAME = re.compile(r"[a-z0-9][a-z0-9 _-]{0,39}")
_NESTED = re.compile(r"^\s*(?:skill|workflow|autopilot|agent|delegate|multi)\b", re.IGNORECASE)


def skill_name(raw: str) -> str | None:
    name = " ".join(raw.strip().lower().split())
    return name if _NAME.fullmatch(name) else None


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

    def forget(self, name: str) -> bool:
        skills = self._read()
        if skills.pop(name, None) is None:
            return False
        self._write(skills)
        return True

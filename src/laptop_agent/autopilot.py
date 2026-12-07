from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from laptop_agent.failures import record_failure
from laptop_agent.storage import StoreUnreadable, atomic_write_text, read_json, synchronized

SAFE_PREFIXES = (
    "help",
    "memory",
    "audit",
    "agents",
    "briefing",
    "reminders",
    "tasks",
    "workflow status",
    "knowledge list",
    "knowledge stats",
    "recall ",
    "ask knowledge ",
    "scan files ",
    "read file ",
    "summarize file ",
    "extract text ",
    "file info ",
    "extract tables ",
)


@dataclass(frozen=True)
class AutopilotStep:
    index: int
    command: str
    status: str
    message: str


class AutopilotPlanner:
    """Small deterministic goal planner for unattended safe work."""

    def plan(self, goal: str) -> list[str]:
        lowered = goal.lower()
        if any(term in lowered for term in ("day", "morning", "brief", "status", "catch me up")):
            return ["briefing", "reminders due", "tasks", "agents", "knowledge stats"]
        if any(term in lowered for term in ("project", "code", "repo", "health", "workspace")):
            return ["scan files .", "tasks", "workflow status", "knowledge stats", "audit"]
        if any(term in lowered for term in ("knowledge", "memory", "what do you know")):
            return ["knowledge stats", "knowledge list", "memory"]
        return ["briefing", "tasks", "knowledge stats"]

    @staticmethod
    def is_safe_command(command: str) -> bool:
        lowered = command.strip().lower()
        return lowered in {"knowledge", "reminders due", "agent runs", "agent last"} or any(
            lowered.startswith(prefix) if prefix.endswith(" ") else lowered == prefix for prefix in SAFE_PREFIXES
        )


class AutopilotTracker:
    def __init__(self, path: Path, max_runs: int = 30) -> None:
        self.path = path
        self.max_runs = max_runs
        self._runs: list[dict[str, object]] = []
        self._next_run = 1
        self._load()

    @synchronized
    def record_run(self, goal: str, steps: list[AutopilotStep]) -> dict[str, object]:
        blocked = sum(1 for step in steps if step.status == "blocked")
        failed = sum(1 for step in steps if step.status == "failed")
        ok = sum(1 for step in steps if step.status == "ok")
        run = {
            "run": self._next_run,
            "goal": goal,
            "created_at": datetime.now(UTC).isoformat(),
            "step_count": len(steps),
            "ok_count": ok,
            "failed_count": failed,
            "blocked_count": blocked,
            "status": "blocked" if blocked else "failed" if failed else "ok",
            "steps": [step.__dict__ for step in steps],
        }
        self._next_run += 1
        self._runs.append(run)
        if len(self._runs) > self.max_runs:
            self._runs = self._runs[-self.max_runs :]
        self._save()
        return run

    @synchronized
    def latest(self) -> dict[str, object] | None:
        return self._runs[-1] if self._runs else None

    @synchronized
    def all_runs(self) -> list[dict[str, object]]:
        return list(self._runs)

    @synchronized
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = read_json(self.path, {})
        except OSError as exc:
            record_failure("autopilot.load", exc, path=str(self.path))
            self._unreadable = True
            return
        except ValueError:
            return
        self._unreadable = False
        if not isinstance(data, dict):
            return
        runs = data.get("runs")
        if isinstance(runs, list):
            self._runs = [run for run in runs if isinstance(run, dict)][-self.max_runs :]
        try:
            self._next_run = max(int(data.get("next_run", 1)), self._infer_next_run())
        except (TypeError, ValueError):
            self._next_run = self._infer_next_run()

    @synchronized
    def _save(self) -> None:
        if getattr(self, "_unreadable", False):
            raise StoreUnreadable("autopilot history", self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            self.path, json.dumps({"next_run": self._next_run, "runs": self._runs[-self.max_runs :]}, indent=2)
        )

    @synchronized
    def _infer_next_run(self) -> int:
        numbers = []
        for run in self._runs:
            try:
                numbers.append(int(run.get("run", 0)))
            except (TypeError, ValueError):
                continue
        return (max(numbers) + 1) if numbers else 1


def parse_autopilot_steps(expression: str) -> list[str]:
    return [item.strip() for item in re.split(r"\s*;;\s*", expression) if item.strip()]

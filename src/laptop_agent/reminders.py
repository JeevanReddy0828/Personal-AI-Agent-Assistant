from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from laptop_agent.failures import record_failure
from laptop_agent.storage import atomic_write_text, read_json, synchronized


class RemindersUnreadable(RuntimeError):
    """The reminders file exists but cannot be read right now (locked, permission denied).

    Not `StorageDamaged`: the web server answers that one as damaged sign-in storage."""


@dataclass(frozen=True)
class Reminder:
    id: int
    message: str
    due_at: str
    done: bool = False
    created_at: str = ""


class ReminderStore:
    """Persistent local reminder list.

    It schedules no OS notifications itself: the interfaces deliver what is due. The web
    page polls `/api/reminders` and raises a card, a chime, a browser notification and -
    in voice mode - speech; the CLI prints due reminders from a background thread. Until
    that existed nothing ever read `due()` on its own, so a reminder was stored, confirmed
    and then never reminded anyone.
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    @synchronized
    def add(self, due_at: str, message: str) -> dict[str, object]:
        due = self._parse_due_at(due_at)
        cleaned = message.strip()
        if not cleaned:
            return {"ok": False, "reason": "message is required"}
        store = self._load()
        reminder = Reminder(
            id=int(store["next_id"]),
            message=cleaned,
            due_at=due.isoformat(),
            created_at=datetime.now(UTC).isoformat(),
        )
        store["next_id"] = int(store["next_id"]) + 1
        store["reminders"].append(reminder.__dict__)
        self._save(store)
        return {"ok": True, "reminder": reminder.__dict__}

    @synchronized
    def list(self, include_done: bool = False, include_paused: bool = False) -> list[dict[str, object]]:
        """A paused timer is left out unless asked for: every reader of what is due (the page,
        Telegram, the CLI) takes a past `due_at` as ringing."""
        reminders = self._load()["reminders"]
        filtered = [
            item
            for item in reminders
            if (include_done or not item.get("done")) and (include_paused or "paused_left" not in item)
        ]
        return sorted(filtered, key=lambda item: str(item.get("due_at", "")))

    @synchronized
    def due(self, now: datetime | None = None) -> list[dict[str, object]]:
        current = now or datetime.now(UTC)
        due_items = []
        for item in self.list(include_done=False):
            try:
                due_at = datetime.fromisoformat(str(item.get("due_at", "")))
            except ValueError:
                continue
            if due_at <= current:
                due_items.append(item)
        return due_items

    @synchronized
    def complete(self, reminder_id: int) -> bool:
        store = self._load()
        changed = False
        for item in store["reminders"]:
            if int(item.get("id", 0)) == reminder_id and not item.get("done"):
                item["done"] = True
                item["completed_at"] = datetime.now(UTC).isoformat()
                changed = True
                break
        if changed:
            self._save(store)
        return changed

    @synchronized
    def remove(self, reminder_id: int) -> dict[str, object] | None:
        """Delete one reminder outright; returns what was removed, or None."""
        store = self._load()
        for index, item in enumerate(store["reminders"]):
            if int(item.get("id", 0)) == reminder_id:
                removed = store["reminders"].pop(index)
                self._save(store)
                return removed
        return None

    @synchronized
    def move(self, reminder_id: int, to: datetime) -> dict[str, object] | None:
        """Give an active reminder a new time, earlier or later; returns it, or None if there is none.
        Not a snooze: it is not counted as one."""
        store = self._load()
        for item in store["reminders"]:
            if int(item.get("id", 0)) == reminder_id and not item.get("done"):
                item["due_at"] = to.astimezone(UTC).isoformat()
                item.pop("paused_left", None)
                self._save(store)
                return dict(item)
        return None

    @synchronized
    def pause(self, reminder_id: int, left_seconds: int) -> dict[str, object] | None:
        """Hold an active reminder with this much time left; it is due nowhere until resumed."""
        store = self._load()
        for item in store["reminders"]:
            if int(item.get("id", 0)) == reminder_id and not item.get("done"):
                item["paused_left"] = max(1, int(left_seconds))
                self._save(store)
                return dict(item)
        return None

    @synchronized
    def resume(self, reminder_id: int, due: datetime) -> dict[str, object] | None:
        """Run a paused reminder again, due at ``due``."""
        return self.move(reminder_id, due)

    @synchronized
    def snooze(self, reminder_id: int, until: datetime) -> dict[str, object] | None:
        """Move an active reminder to a later instant; returns it, or None if there is none."""
        store = self._load()
        for item in store["reminders"]:
            if int(item.get("id", 0)) == reminder_id and not item.get("done"):
                item["due_at"] = until.astimezone(UTC).isoformat()
                item.pop("paused_left", None)
                item["snoozed"] = int(item.get("snoozed", 0) or 0) + 1
                self._save(store)
                return dict(item)
        return None

    @staticmethod
    def _parse_due_at(value: str) -> datetime:
        cleaned = value.strip().replace("Z", "+00:00")
        if "T" not in cleaned and " " in cleaned:
            cleaned = cleaned.replace(" ", "T", 1)
        parsed = datetime.fromisoformat(cleaned)
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        return parsed.astimezone(UTC)

    @synchronized
    def _load(self) -> dict[str, object]:
        if not self.path.exists():
            return {"next_id": 1, "reminders": []}
        try:
            data = read_json(self.path, {})
        except OSError as exc:
            # Read as empty, the next add or complete saved that empty list over every real
            # reminder. Raising stops both: nothing is shown as "none" and nothing is saved.
            record_failure("reminders.load", exc, path=str(self.path))
            raise RemindersUnreadable(
                f"Your reminders could not be read ({type(exc).__name__}), so nothing was changed. "
                f"Check that {self.path.name} is not open in another program, then try again."
            ) from exc
        if not isinstance(data, dict):
            return {"next_id": 1, "reminders": []}
        reminders = data.get("reminders")
        data["reminders"] = (
            [r for r in reminders if isinstance(r, dict) and isinstance(r.get("id"), int)]
            if isinstance(reminders, list)
            else []
        )
        try:
            data["next_id"] = max(int(data.get("next_id", 1)), self._infer_next_id(data["reminders"]))
        except (TypeError, ValueError):
            data["next_id"] = self._infer_next_id(data["reminders"])
        return data

    @synchronized
    def _save(self, store: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(store, indent=2, sort_keys=True))

    @staticmethod
    def _infer_next_id(reminders: list[object]) -> int:
        ids = []
        for item in reminders:
            if not isinstance(item, dict):
                continue
            try:
                ids.append(int(item.get("id", 0)))
            except (TypeError, ValueError):
                continue
        return (max(ids) + 1) if ids else 1

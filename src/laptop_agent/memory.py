from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from laptop_agent.storage import atomic_write_text, read_json, synchronized

_KEY_SHAPE = re.compile(r"[^a-z0-9]+")


def _normalized(key: str) -> str:
    """How a key reads, ignoring spelling of the separator.

    `remember` stores whatever shape the phrasing produced — "favourite editor" from one
    sentence, "favorite_color" from another — so forgetting has to match on the words.
    """
    return _KEY_SHAPE.sub(" ", (key or "").lower()).strip()


# Everything the store keeps, with the empty value each starts from. A file written before
# a section existed simply loads it empty.
_SECTIONS: dict[str, Any] = {"profile": {}, "preferences": {}, "notes": [], "lists": {}, "corrections": []}

# One list, however it is called: "grocery list" and "shopping list" are the same list.
_LIST_ALIASES = {
    "grocery": "shopping",
    "groceries": "shopping",
    "shop": "shopping",
    "to do": "todo",
    "to-do": "todo",
    "todos": "todo",
    "things to do": "todo",
    "task": "todo",
    "tasks": "todo",
}
# Every name that is a list without the word "list" after it ("add milk to groceries").
KNOWN_LISTS = frozenset(_LIST_ALIASES) | frozenset(_LIST_ALIASES.values())


def list_name(name: str) -> str:
    cleaned = _normalized(re.sub(r"\blists?\b", " ", name or ""))
    return _LIST_ALIASES.get(cleaned, cleaned)


class MemoryStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, Any] = {key: type(default)() for key, default in _SECTIONS.items()}
        self.load()

    @synchronized
    def load(self) -> None:
        if not self.path.exists():
            return
        loaded = read_json(self.path, {})
        if isinstance(loaded, dict):
            self._data = {
                key: loaded.get(key) if isinstance(loaded.get(key), type(default)) else type(default)()
                for key, default in _SECTIONS.items()
            }

    @synchronized
    def lists(self) -> dict[str, list[str]]:
        return {name: list(items) for name, items in self._data.setdefault("lists", {}).items() if items}

    @synchronized
    def list_items(self, name: str) -> list[str]:
        return list(self._data.setdefault("lists", {}).get(list_name(name), []))

    @synchronized
    def add_to_list(self, name: str, items: list[str]) -> list[str]:
        """Add items, skipping any already there; returns the ones actually added."""
        current = self._data.setdefault("lists", {}).setdefault(list_name(name), [])
        present = {_normalized(item) for item in current}
        added = []
        for item in items:
            cleaned = item.strip()
            if cleaned and _normalized(cleaned) not in present:
                current.append(cleaned)
                present.add(_normalized(cleaned))
                added.append(cleaned)
        if added:
            self.save()
        return added

    @synchronized
    def remove_from_list(self, name: str, item: str) -> str | None:
        """Remove the item that reads like `item`; returns it, or None if nothing does."""
        current = self._data.setdefault("lists", {}).get(list_name(name), [])
        wanted = _normalized(item)
        found = next((entry for entry in current if _normalized(entry) == wanted), None)
        if found is None:
            found = next((entry for entry in current if wanted and wanted in _normalized(entry)), None)
        if found is not None:
            current.remove(found)
            self.save()
        return found

    @synchronized
    def clear_list(self, name: str) -> int:
        removed = len(self._data.setdefault("lists", {}).pop(list_name(name), []))
        if removed:
            self.save()
        return removed

    @synchronized
    def corrections(self) -> list[dict[str, Any]]:
        rows = self._data.setdefault("corrections", [])
        return [
            dict(row) for row in rows if isinstance(row, dict) and {"number", "question", "right", "made"} <= row.keys()
        ]

    @synchronized
    def keep_correction(self, row: dict[str, Any], same: Callable[[dict[str, Any]], bool], kept: int) -> dict[str, Any]:
        rows = self.corrections()
        numbered = {**row, "number": max((int(old["number"]) for old in rows), default=0) + 1}
        self._data["corrections"] = [*(old for old in rows if not same(old)), numbered][-kept:]
        self.save()
        return numbered

    @synchronized
    def forget_correction(self, number: int) -> dict[str, Any] | None:
        rows = self.corrections()
        gone = next((row for row in rows if row["number"] == number), None)
        if gone is not None:
            self._data["corrections"] = [row for row in rows if row is not gone]
            self.save()
        return gone

    @synchronized
    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(self._data, indent=2, sort_keys=True))

    @synchronized
    def set_profile_value(self, key: str, value: str) -> None:
        self._data.setdefault("profile", {})[key] = value
        self.save()

    @synchronized
    def set_profile_values(self, values: dict[str, str]) -> None:
        """Several facts in one write, so a failure stores none of them rather than some."""
        self._data.setdefault("profile", {}).update(values)
        self.save()

    @synchronized
    def forget_profile_value(self, key: str) -> str | None:
        """Remove one remembered fact; returns the key removed, or None if there was none.

        Anything it is told, it could never be told to drop again — there was no way to
        remove a fact once saved, so a wrong answer or a stray write stayed in "what do you
        remember about me?" forever.
        """
        profile = self._data.setdefault("profile", {})
        wanted = _normalized(key)
        if not wanted:
            return None
        for existing in list(profile):
            if _normalized(existing) == wanted:
                del profile[existing]
                self.save()
                return existing
        return None

    @synchronized
    def get_profile(self) -> dict[str, Any]:
        return dict(self._data.get("profile", {}))

    @synchronized
    def add_note(self, note: str) -> None:
        self._data.setdefault("notes", []).append(note)
        self.save()

    @synchronized
    def forget_notes(self, words: str) -> list[str]:
        """Drop every note containing all of these words; returns what was dropped.

        Notes could be added and never removed, so something said in passing - a parking
        spot, a door code - stayed in every answer about the user for good.
        """
        # Only words that say something: "forget the" must not match every note with "the".
        filler = {
            "the",
            "a",
            "an",
            "my",
            "i",
            "that",
            "it",
            "to",
            "of",
            "on",
            "in",
            "at",
            "is",
            "was",
            "me",
            "about",
            "and",
            "or",
            "for",
            "this",
            "what",
            "told",
            "you",
            "said",
        }
        wanted = [word for word in _normalized(words).split() if word not in filler]
        notes = self._data.setdefault("notes", [])

        def holding(required: list[str]) -> list[Any]:
            return [
                note for note in notes if required and all(word in _normalized(str(note)).split() for word in required)
            ]

        # Every word first. Only "where", "when" or "who" may then go: each stands for the answer a note
        # holds - "forget where i parked" finds "i parked on level 3". "how" and "why" are a note's own
        # words, so a repeated "forget how i file my taxes" once dropped "i file my taxes on friday"
        # in place of the note already gone (Codex's review).
        dropped = holding(wanted)
        if not dropped and re.match(r"(?:where|when|who)\s+(?:i|my|we|our|you|your|did|do|does)\b", _normalized(words)):
            dropped = holding(wanted[1:])
        if dropped:
            self._data["notes"] = [note for note in notes if note not in dropped]
            self.save()
        return [str(note) for note in dropped]

    @synchronized
    def forget_last_note(self) -> str | None:
        """Drop the newest note; returns it, or None when there are none."""
        notes = self._data.setdefault("notes", [])
        if not notes:
            return None
        dropped = str(notes.pop())
        self.save()
        return dropped

    @synchronized
    def dump(self) -> dict[str, Any]:
        return dict(self._data)

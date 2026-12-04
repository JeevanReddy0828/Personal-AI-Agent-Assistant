from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from laptop_agent.reminders import ReminderStore, RemindersUnreadable


class ReminderStoreTests(unittest.TestCase):
    def test_add_list_and_persist(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "reminders.json"
            store = ReminderStore(path)
            added = store.add("2026-06-20 09:30", "Call Alex")
            self.assertTrue(added["ok"])

            reopened = ReminderStore(path)
            reminders = reopened.list()

            self.assertEqual(len(reminders), 1)
            self.assertEqual(reminders[0]["message"], "Call Alex")
            self.assertEqual(reminders[0]["id"], 1)

    def test_move_gives_a_new_time_and_is_not_a_snooze(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            store = ReminderStore(Path(raw) / "reminders.json")
            store.add("2026-06-20 09:00", "Dentist")
            moved = store.move(1, datetime(2026, 6, 19, 16, tzinfo=UTC))  # earlier is allowed too
            self.assertEqual((moved["message"], moved["due_at"]), ("Dentist", "2026-06-19T16:00:00+00:00"))
            self.assertNotIn("snoozed", moved)
            store.complete(1)
            self.assertIsNone(store.move(1, datetime(2026, 6, 21, tzinfo=UTC)))  # a finished one stays put
            self.assertIsNone(store.move(9, datetime(2026, 6, 21, tzinfo=UTC)))

    def test_due_and_complete(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            store = ReminderStore(Path(raw) / "reminders.json")
            store.add("2026-06-10 09:00", "Past")
            store.add("2026-06-20 09:00", "Future")

            due = store.due(datetime(2026, 6, 16, tzinfo=UTC))
            self.assertEqual([item["message"] for item in due], ["Past"])
            self.assertTrue(store.complete(1))
            self.assertEqual(store.due(datetime(2026, 6, 16, tzinfo=UTC)), [])

    def test_corrupt_storage_falls_back_to_empty(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "reminders.json"
            path.write_text("not json", encoding="utf-8")
            store = ReminderStore(path)
            self.assertEqual(store.list(), [])

    def test_an_unreadable_file_is_reported_and_never_overwritten(self) -> None:
        # A locked or permission-denied file loaded as an empty list, recorded nothing, and
        # the next add saved that empty list plus one over every real reminder.
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "reminders.json"
            store = ReminderStore(path)
            store.add("2026-06-20 09:30", "Call Alex")
            before = path.read_text(encoding="utf-8")
            with (
                mock.patch("laptop_agent.reminders.read_json", side_effect=PermissionError("locked")),
                mock.patch("laptop_agent.reminders.record_failure") as record,
            ):
                with self.assertRaises(RemindersUnreadable) as raised:
                    store.list()
                self.assertIn("could not be read", str(raised.exception))
                with self.assertRaises(RemindersUnreadable):
                    store.add("2026-06-21 09:30", "Buy milk")
                with self.assertRaises(RemindersUnreadable):
                    store.complete(1)
            self.assertEqual(path.read_text(encoding="utf-8"), before)
            self.assertEqual(record.call_args.args[0], "reminders.load")
            self.assertEqual(record.call_args.kwargs.get("path"), str(path))
            self.assertEqual([item["message"] for item in store.list()], ["Call Alex"])

    def test_invalid_date_raises_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            store = ReminderStore(Path(raw) / "reminders.json")
            with self.assertRaises(ValueError):
                store.add("tomorrow", "Call Alex")


if __name__ == "__main__":
    unittest.main()

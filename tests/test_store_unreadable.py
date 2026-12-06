"""A store whose file could not be read must not save over it.

Seven stores caught `OSError` from `read_json` and carried on empty, so a scan holding the file
at startup left Jarvis with no scheduled jobs, pipeline or knowledge - and the next change wrote
that empty store over the real file (the 2026-12-06 audit). Only reminders refused.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from laptop_agent.autopilot import AutopilotTracker
from laptop_agent.jobs import JobTracker
from laptop_agent.knowledge import KnowledgeBase
from laptop_agent.reasoning import AgentRunTracker
from laptop_agent.scheduler import SchedulerStore
from laptop_agent.storage import StoreUnreadable
from laptop_agent.tasks import TaskTracker
from laptop_agent.workflows import WorkflowTracker

_LOCKED = PermissionError(32, "The process cannot access the file because it is being used")
_RUNS = {"next_run": 2, "runs": [{"run": 1, "goal": "kept"}]}


class UnreadableStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _written(self, name: str, data: dict) -> Path:
        path = Path(self.tmp.name) / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_a_change_after_a_failed_read_leaves_the_file_alone(self) -> None:
        job = {"id": 1, "kind": "command", "spec": "tasks", "schedule": {"kind": "interval", "seconds": 3600}}
        cases = [
            ("scheduler", "s.json", {"next_id": 2, "jobs": [job]}, SchedulerStore,
             lambda s: s.add("command", "briefing", "hourly", datetime.now(UTC))),
            ("jobs", "j.json", {"next_id": 2, "jobs": [{"id": 1, "company": "Kept"}]}, JobTracker,
             lambda s: s.set_resume("new resume")),
            ("tasks", "t.json", _RUNS, lambda p: TaskTracker(storage_path=p), lambda s: s.record_run([])),
            ("autopilot", "a.json", _RUNS, AutopilotTracker, lambda s: s.record_run("goal", [])),
            ("workflows", "w.json", _RUNS, WorkflowTracker, lambda s: s.record_run([])),
            ("reasoning", "r.json", _RUNS, AgentRunTracker, lambda s: s._save()),
            ("knowledge", "k.json", {"next_id": 2, "documents": [{"id": 1, "source": "kept", "text": "x"}]},
             KnowledgeBase, lambda s: s.add("new", "some text")),
        ]  # fmt: skip
        for module, name, data, make, change in cases:
            with self.subTest(module):
                path = self._written(name, data)
                before = path.read_bytes()
                with mock.patch(f"laptop_agent.{module}.read_json", side_effect=_LOCKED):
                    store = make(path)
                    with self.assertRaises(StoreUnreadable):
                        change(store)
                self.assertEqual(path.read_bytes(), before)

    def test_a_read_that_works_again_saves_again(self) -> None:
        path = self._written("s.json", {"next_id": 1, "jobs": []})
        with mock.patch("laptop_agent.scheduler.read_json", side_effect=_LOCKED):
            store = SchedulerStore(path)
        store.add("command", "tasks", "hourly", datetime.now(UTC))
        self.assertEqual(len(SchedulerStore(path).list_jobs()), 1)

    def test_a_claim_that_could_not_be_saved_is_released(self) -> None:
        # Left in _running, the job was skipped by every later tick until a restart.
        path = self._written("s.json", {"next_id": 1, "jobs": []})
        store = SchedulerStore(path)
        store.add("command", "tasks", "every 30 minutes", datetime(2026, 6, 16, 9, tzinfo=UTC))
        later = datetime(2026, 6, 16, 10, tzinfo=UTC)
        with mock.patch("laptop_agent.scheduler.read_json", side_effect=_LOCKED):
            with self.assertRaises(StoreUnreadable):
                store.claim_due_jobs(later)
        self.assertEqual([job.spec for job in store.claim_due_jobs(later)], ["tasks"])

    def test_a_job_that_cannot_be_read_is_kept_not_erased(self) -> None:
        broken = {"id": 7, "kind": "command", "spec": "x", "schedule": {"kind": "daily", "hour": "seven"}}
        path = self._written("s.json", {"next_id": 8, "jobs": [broken]})
        store = SchedulerStore(path)
        self.assertEqual(store.list_jobs(), [])
        store.add("command", "tasks", "hourly", datetime.now(UTC))
        saved = json.loads(path.read_text(encoding="utf-8"))["jobs"]
        self.assertIn(broken, saved)
        self.assertEqual(len(saved), 2)


if __name__ == "__main__":
    unittest.main()

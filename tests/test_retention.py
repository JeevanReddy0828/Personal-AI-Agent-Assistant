from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from laptop_agent.retention import Policy, sweep, sweep_uploads


class ArtifactRetentionTests(unittest.TestCase):
    """One day of use left 7.1MB of generated images and a temp directory with one
    folder per attachment, forever. A local-first app that quietly eats a user's disk
    is a bug they only notice once it is large."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name)
        self.images = self.data / "images"
        self.images.mkdir()

    def make(self, name: str, age_days: float = 0.0, size: int = 100) -> Path:
        path = self.images / name
        path.write_bytes(b"x" * size)
        stamp = time.time() - age_days * 86400
        import os

        os.utime(path, (stamp, stamp))
        return path

    def policy(self, keep_newest=3, max_age_days=7) -> tuple[Policy, ...]:
        return (Policy("images", (".png",), keep_newest=keep_newest, max_age_days=max_age_days),)

    def test_recent_files_are_kept_however_many_there_are(self) -> None:
        for index in range(10):
            self.make(f"new{index}.png", age_days=0.5)
        sweep(self.data, self.policy())
        self.assertEqual(len(list(self.images.glob("*.png"))), 10)

    def test_the_newest_are_kept_however_old_they_are(self) -> None:
        for index in range(6):
            self.make(f"old{index}.png", age_days=400)
        outcome = sweep(self.data, self.policy(keep_newest=3))
        self.assertEqual(len(list(self.images.glob("*.png"))), 3)
        self.assertEqual(outcome["removed"]["images"], 3)

    def test_a_file_type_we_do_not_write_is_never_touched(self) -> None:
        keeper = self.images / "notes.txt"
        keeper.write_text("mine", encoding="utf-8")
        import os

        stale = time.time() - 400 * 86400
        os.utime(keeper, (stale, stale))
        for index in range(6):
            self.make(f"old{index}.png", age_days=400)
        sweep(self.data, self.policy(keep_newest=0))
        self.assertTrue(keeper.exists(), "a file the app does not generate must survive")

    def test_a_missing_folder_is_not_an_error(self) -> None:
        self.assertEqual(sweep(self.data / "nowhere", self.policy())["removed"], {})

    def test_it_reports_what_it_freed(self) -> None:
        for index in range(5):
            self.make(f"old{index}.png", age_days=400, size=1000)
        outcome = sweep(self.data, self.policy(keep_newest=1))
        self.assertEqual(outcome["freed_bytes"], 4000)


class UploadSweepTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.uploads = Path(self._tmp.name)

    def folder(self, name: str, age_hours: float) -> Path:
        path = self.uploads / name
        path.mkdir()
        (path / "file.bin").write_bytes(b"x")
        import os

        stamp = time.time() - age_hours * 3600
        os.utime(path, (stamp, stamp))
        return path

    def test_stale_upload_folders_are_removed(self) -> None:
        old = self.folder("upload_old", age_hours=48)
        fresh = self.folder("upload_fresh", age_hours=1)
        self.assertEqual(sweep_uploads(self.uploads, max_age_hours=24), 1)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    def test_only_our_own_scratch_folders_are_considered(self) -> None:
        stranger = self.folder("someone_elses_data", age_hours=500)
        sweep_uploads(self.uploads, max_age_hours=1)
        self.assertTrue(stranger.exists(), "only folders this app creates may be removed")

    def test_a_loose_file_is_left_alone(self) -> None:
        loose = self.uploads / "upload_notes.txt"
        loose.write_text("x", encoding="utf-8")
        sweep_uploads(self.uploads, max_age_hours=0)
        self.assertTrue(loose.exists())

    def test_a_voice_clip_left_by_a_crash_is_removed(self) -> None:
        import os

        clip = self.uploads / "voice_abc123.wav"
        clip.write_bytes(b"x")
        stamp = time.time() - 48 * 3600
        os.utime(clip, (stamp, stamp))
        recent = self.uploads / "voice_now.wav"
        recent.write_bytes(b"x")
        self.assertEqual(sweep_uploads(self.uploads, max_age_hours=24), 1)
        self.assertFalse(clip.exists())
        self.assertTrue(recent.exists(), "a clip still being transcribed must survive")


class AuditRotationTests(unittest.TestCase):
    """The audit log was append-only with no rotation, so it grew for the life of the
    install — every approval and risky action, forever."""

    def test_the_log_rotates_once_it_is_large(self) -> None:
        from laptop_agent.audit import AuditLogger

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            logger = AuditLogger(path)
            logger.MAX_BYTES = 2_000
            for index in range(200):
                logger.record("approval", action=f"thing {index}", padding="y" * 40)
            self.assertTrue(path.exists())
            self.assertTrue(path.with_suffix(".jsonl.1").exists(), "no previous generation kept")
            self.assertLess(path.stat().st_size, 20_000)

    def test_events_are_still_readable_after_rotation(self) -> None:
        """`tail` read only the current file, so straight after a rotation it returned
        however few lines had landed since and said nothing about it. The old assertion
        was `tail(5) == 5`, which passed or failed on byte arithmetic alone: six records
        fit a generation on Windows so it passed there, four fit in CI so it failed. The
        real call is `tail(50)`, so the audit view went nearly empty after every rotation.
        Assert against what is actually on disk instead of a number that depends on how
        long a timestamp happens to be."""
        from laptop_agent.audit import AuditLogger

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            logger = AuditLogger(path)
            logger.MAX_BYTES = 1_000
            for index in range(120):
                logger.record("approval", action=f"thing {index}", padding="y" * 40)

            def line_count(target: Path) -> int:
                if not target.exists():
                    return 0
                return len(target.read_text(encoding="utf-8").strip().splitlines())

            current = line_count(path)
            kept = current + line_count(path.with_suffix(".jsonl.1"))
            self.assertGreater(kept, current, "rotation kept no previous generation")

            recent = logger.tail(5)
            self.assertEqual(len(recent), 5)
            self.assertIn("thing 119", str(recent[-1]))

            # The regression itself: asking for more than the current generation holds
            # has to reach back into the rotated one.
            deep = logger.tail(kept)
            self.assertEqual(
                len(deep),
                kept,
                f"tail stopped at the current generation: got {len(deep)} of {kept}",
            )
            self.assertGreater(len(deep), current, "the rotated generation was not read")
            self.assertIn("thing 119", str(deep[-1]), "newest event is not last")
            actions = [event["payload"]["action"] for event in deep]
            self.assertEqual(actions, sorted(actions, key=lambda a: int(a.split()[1])), "events came back out of order")
            self.assertEqual(len(logger.tail(kept + 50)), kept, "invented events beyond the log")


class AuditRedactionTests(unittest.TestCase):
    """The audit log kept every value as given: a password typed into the username box,
    a key in an approval preview, a token in an agent's command - all on disk for good."""

    def _recorded(self, event_type: str, **payload: object) -> tuple[dict, str]:
        from laptop_agent.audit import AuditLogger

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            logger = AuditLogger(path)
            logger.record(event_type, **payload)
            raw = path.read_text(encoding="utf-8")
            return logger.tail(1)[0]["payload"], raw

    def test_secrets_in_values_are_redacted(self) -> None:
        secrets = [
            "nvapi-" + "Ab3dE" * 8,
            "sk-" + "proj" + "Q9x" * 10,
            "ghp_" + "A1b2C3d4E5" * 4,
            "github_pat_" + "11AB" * 10,
            "Bearer eyJhbGciOiJIUzI1NiJ9.abc",
            "s3cr3tPassw0rd!",
            "7f9c2ba4e88f827d616045507605853ed73b8093f6efbc88",
            "Zm9vYmFyQmF6UXV4MTIzNDU2Nzg5MGFiY2RlZmdoaWp",
        ]
        payload, raw = self._recorded(
            "approval",
            preview=f"curl -H 'Authorization: {secrets[4]}' -d key={secrets[0]} {secrets[6]}",
            command=f"set OPENAI={secrets[1]} && git clone https://{secrets[2]}@github.com/x/y",
            reason=f"login password={secrets[5]} and {secrets[3]}",
            nested={"items": [f"passcode: {secrets[5]}", secrets[7]]},
        )
        for secret in secrets:
            self.assertNotIn(secret, raw)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", raw)
        self.assertIn("[redacted]", payload["preview"])
        self.assertIn("password=[redacted]", payload["reason"])

    def test_ordinary_values_are_kept(self) -> None:
        kept = {
            "action": "write_file",
            "preview": "C:/Users/someone/Documents/projects/quarterly-report-2026/summary_notes.txt",
            "command": "run_tests_for_the_reminders_module_and_the_audit_logger",
            "reason": "the task-list and desk-lamp notes",
            "file": "quarterly-financial-report-2026-final-draft-v2",
            "job": "job00000000000000000000000000000000000042",
        }
        payload, _ = self._recorded("approval", approved=True, **kept)
        for key, value in kept.items():
            self.assertEqual(payload[key], value)
        self.assertIs(payload["approved"], True)

    def test_a_failed_sign_in_keeps_only_a_prefix_of_what_was_typed(self) -> None:
        typed = "hunter2-correct-horse"
        payload, raw = self._recorded("signin_failed", client="127.0.0.1", username=typed)
        self.assertNotIn(typed, raw)
        self.assertNotIn("correct-horse", raw)
        self.assertTrue(str(payload["username"]).startswith("hu"))
        self.assertEqual(payload["client"], "127.0.0.1")
        signed_in, _ = self._recorded("signin", username="jeevan")
        self.assertEqual(signed_in["username"], "jeevan")


class CommandLengthTests(unittest.TestCase):
    """A 300,000-character message was accepted and spent 41.5s in the advisor."""

    def test_an_enormous_message_is_refused_with_a_way_forward(self) -> None:
        import asyncio

        from test_orchestrator import OrchestratorTests

        from laptop_agent.agents.common import MAX_COMMAND_CHARS

        with tempfile.TemporaryDirectory() as raw:
            o = OrchestratorTests.build(OrchestratorTests(), Path(raw))
            result = asyncio.run(o.handle("x" * (MAX_COMMAND_CHARS + 1)))
            self.assertFalse(result.ok)
            self.assertIn("summarize file", result.message)
            self.assertEqual(result.data["limit"], MAX_COMMAND_CHARS)

    def test_a_normal_message_is_untouched(self) -> None:
        import asyncio

        from test_orchestrator import OrchestratorTests

        with tempfile.TemporaryDirectory() as raw:
            o = OrchestratorTests.build(OrchestratorTests(), Path(raw))
            self.assertTrue(asyncio.run(o.handle("memory")).ok)


if __name__ == "__main__":
    unittest.main()

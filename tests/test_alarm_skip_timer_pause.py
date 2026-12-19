"""Skipping one day of a repeating alarm, and pausing a timer.

Both were open since 2026-10-13: "turn off my alarm for tomorrow" ran `reminder stop tomorrow`,
which stopped nothing, "cancel tomorrow's alarm" looked for a reminder about "tomorrow's", and
"pause the timer" reached the chat model, which cannot pause one."""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from test_everyday_requests import Everyday

from laptop_agent.planner import HeuristicPlannerProvider
from laptop_agent.reminders import ReminderStore
from laptop_agent.scheduler import SchedulerStore


class SchedulerSkipTests(unittest.TestCase):
    def test_a_skipped_day_does_not_fire_and_the_next_day_does(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "schedule.json"
            store = SchedulerStore(path)
            made = datetime(2026, 12, 14, 20, tzinfo=UTC)  # a Monday evening
            job = store.add("command", "reminder add now Alarm", "daily at 07:00", made)
            self.assertTrue(store.skip_day(job.id, date(2026, 12, 15), today=date(2026, 12, 14)))
            reopened = SchedulerStore(path)  # the skip is kept on disk
            self.assertEqual(reopened.due_jobs(datetime(2026, 12, 15, 7, 1, tzinfo=UTC)), [])
            self.assertEqual(
                [found.id for found in reopened.due_jobs(datetime(2026, 12, 16, 7, 1, tzinfo=UTC))], [job.id]
            )

    def test_past_skips_are_dropped_and_an_unknown_job_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            store = SchedulerStore(Path(raw) / "schedule.json")
            job = store.add("command", "reminder add now Alarm", "daily at 07:00", datetime(2026, 12, 1, tzinfo=UTC))
            store.skip_day(job.id, date(2026, 12, 2), today=date(2026, 12, 1))
            store.skip_day(job.id, date(2026, 12, 20), today=date(2026, 12, 18))
            self.assertEqual(store.list_jobs()[0].skip_dates, ("2026-12-20",))
            self.assertFalse(store.skip_day(99, date(2026, 12, 20), today=date(2026, 12, 18)))

    def test_a_skip_keeps_a_job_another_process_added(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "schedule.json"
            made = datetime(2026, 12, 14, 20, tzinfo=UTC)
            first = SchedulerStore(path)
            alarm = first.add("command", "reminder add now Alarm", "daily at 07:00", made)
            second = SchedulerStore(path)  # the web app, loaded before the CLI adds a job
            first.add("command", "reminder add now Water", "daily at 09:00", made)
            self.assertTrue(second.skip_day(alarm.id, date(2026, 12, 15), today=date(2026, 12, 14)))
            self.assertEqual(
                [job.spec for job in SchedulerStore(path).list_jobs()],
                ["reminder add now Alarm", "reminder add now Water"],
            )


class AgentSkipIsGuardedTests(unittest.TestCase):
    def test_a_tainted_run_is_asked_before_it_skips_an_alarm(self) -> None:
        from laptop_agent import supervisor

        self.assertEqual(supervisor.group_of("alarm skip tomorrow")[0], "guarded")
        self.assertEqual(supervisor.group_of("alarm 7am")[0], "safe")


class ReminderPauseStoreTests(unittest.TestCase):
    def test_a_paused_reminder_is_never_due_until_resumed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            store = ReminderStore(Path(raw) / "reminders.json")
            store.add("2026-06-20 09:00", "Timer (10 minutes)")
            paused = store.pause(1, 420)
            self.assertEqual(paused["paused_left"], 420)
            later = datetime(2026, 6, 21, tzinfo=UTC)
            # Every reader of what is due (the page, Telegram, the CLI) sees nothing to deliver.
            self.assertEqual((store.due(later), store.list()), ([], []))
            self.assertEqual([item["id"] for item in store.list(include_paused=True)], [1])
            resumed = store.resume(1, later)
            self.assertNotIn("paused_left", resumed)
            self.assertEqual([item["id"] for item in store.due(later)], [1])


class AlarmSkipTests(unittest.TestCase):
    def job(self, everyday: Everyday):
        return next(job for job in everyday.orchestrator.context.scheduler.list_jobs() if job.spec.endswith("Alarm"))

    def test_skipping_tomorrow_keeps_the_repeat(self) -> None:
        tomorrow = datetime.now().astimezone().date() + timedelta(days=1)
        for text in ("skip my alarm tomorrow", "turn off my alarm for tomorrow", "cancel tomorrow's alarm"):
            with self.subTest(text), tempfile.TemporaryDirectory() as tmp:
                everyday = Everyday(Path(tmp))
                self.assertTrue(everyday.say("wake me up every day at 7am", stream=False)[0].ok)
                result, ran = everyday.say(text, stream=False)
                self.assertEqual(ran, "alarm skip tomorrow")
                self.assertTrue(result.ok and "tomorrow" in result.message, result.message)
                self.assertEqual(self.job(everyday).skip_dates, (tomorrow.isoformat(),))
                self.assertTrue(self.job(everyday).enabled)
                skipped = f"not {tomorrow:%a} {tomorrow.day} {tomorrow:%b}"
                self.assertIn(skipped, everyday.say("what alarms do i have", stream=False)[0].message)
                self.assertIn(skipped, everyday.say("when is my alarm", stream=False)[0].message)
                self.assertEqual(
                    everyday.say("what reminders do i have tomorrow", stream=False)[0].message,
                    "You have no reminders for tomorrow.",
                )

    def test_a_one_off_alarm_that_day_is_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            everyday = Everyday(Path(tmp))
            self.assertTrue(everyday.say("set an alarm for 7am tomorrow", stream=False)[0].ok)
            result, _ = everyday.say("cancel tomorrow's alarm", stream=False)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(everyday.orchestrator.context.reminders.list(), [])

    def test_a_day_with_no_alarm_is_said(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            everyday = Everyday(Path(tmp))
            self.assertFalse(everyday.say("skip my alarm tomorrow", stream=False)[0].ok)
            everyday.say("wake me up on weekdays at 6:30", stream=False)
            saturday = everyday.say("no alarm on saturday", stream=False)
            self.assertEqual(saturday[1], "alarm skip saturday")
            self.assertFalse(saturday[0].ok)
            self.assertIn("no alarm", saturday[0].message.lower())
            self.assertEqual(self.job(everyday).skip_dates, ())

    def test_a_personal_account_skips_its_alarm(self) -> None:
        from laptop_agent.access import acting_as
        from laptop_agent.accounts import Principal

        with tempfile.TemporaryDirectory() as tmp, acting_as(Principal("p1", "family", "personal")):
            everyday = Everyday(Path(tmp))
            everyday.say("wake me up every day at 7am", stream=False)
            result, ran = everyday.say("skip my alarm tomorrow", stream=False)
            self.assertEqual((ran, result.ok), ("alarm skip tomorrow", True), result.message)
            self.assertEqual(len(self.job(everyday).skip_dates), 1)

    def test_typed_as_commands_they_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            everyday = Everyday(Path(tmp))
            everyday.say("wake me up every day at 7am", stream=False)
            result, ran = everyday.say("alarm skip saturday", stream=False)
            self.assertEqual((ran, result.ok), ("alarm skip saturday", True), result.message)
            everyday.say("set a timer for 10 minutes", stream=False)
            result, ran = everyday.say("timer pause", stream=False)
            self.assertEqual((ran, result.ok), ("timer pause", True), result.message)

    def test_today_after_the_alarm_rang_is_not_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            everyday = Everyday(Path(tmp))
            now = datetime.now().astimezone()
            if now.hour == 0 and now.minute < 2:
                self.skipTest("too close to midnight to set an alarm that has already rung today")
            everyday.orchestrator.context.scheduler.add(
                "command", "reminder add now Alarm", "daily at 00:00", now - timedelta(days=2)
            )
            result = everyday.say("skip my alarm today", stream=False)[0]
            self.assertFalse(result.ok, result.message)
            self.assertEqual(self.job(everyday).skip_dates, ())


class TimerPauseTests(unittest.TestCase):
    def item(self, everyday: Everyday) -> dict:
        return everyday.orchestrator.context.reminders.list(include_paused=True)[0]

    def test_pause_and_resume_keep_the_time_left(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            everyday = Everyday(Path(tmp))
            everyday.say("set a timer for 10 minutes called pasta", stream=False)
            paused, ran = everyday.say("pause the pasta timer", stream=False)
            self.assertEqual(ran, "timer pause pasta")
            self.assertTrue(paused.ok and paused.message.startswith("Paused the pasta timer"), paused.message)
            self.assertTrue(590 <= self.item(everyday)["paused_left"] <= 600)
            far = datetime.now().astimezone() + timedelta(days=1)
            self.assertEqual(everyday.orchestrator.context.reminders.due(far), [])
            left = everyday.say("how much time is left on my timer", stream=False)[0].message
            self.assertIn("paused", left)
            self.assertIn("minutes", left)
            again, _ = everyday.say("pause the timer", stream=False)
            self.assertFalse(again.ok)
            self.assertIn("already paused", again.message)
            resumed, ran = everyday.say("resume the timer", stream=False)
            self.assertEqual(ran, "timer resume")
            self.assertTrue(resumed.ok, resumed.message)
            due = datetime.fromisoformat(str(self.item(everyday)["due_at"]))
            self.assertTrue(580 <= (due - datetime.now().astimezone()).total_seconds() <= 600)
            self.assertNotIn("paused_left", self.item(everyday))

    def test_nothing_to_pause_or_resume_is_said(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            everyday = Everyday(Path(tmp))
            self.assertEqual(everyday.say("pause the timer", stream=False)[0].message, "No timer is running.")
            self.assertEqual(everyday.say("unpause the timer", stream=False)[0].message, "No timer is paused.")

    def test_a_paused_timer_can_still_be_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            everyday = Everyday(Path(tmp))
            everyday.say("set a timer for 10 minutes called pasta", stream=False)
            everyday.say("pause the pasta timer", stream=False)
            self.assertTrue(everyday.say("cancel the pasta timer", stream=False)[0].ok)
            self.assertEqual(everyday.orchestrator.context.reminders.list(include_paused=True), [])
            everyday.say("set a timer for 5 minutes", stream=False)
            everyday.say("pause the timer", stream=False)
            self.assertTrue(everyday.say("cancel all my timers", stream=False)[0].ok)
            self.assertEqual(everyday.orchestrator.context.reminders.list(include_paused=True), [])

    def test_only_timer_and_alarm_requests_are_taken(self) -> None:
        router = HeuristicPlannerProvider()
        for text in (
            "how do i pause a timer on my phone",
            "should i skip breakfast tomorrow",
            "restart the timer",
            "skip my workout tomorrow",
        ):
            with self.subTest(text):
                command = router.plan(text, "", {}).command or ""
                self.assertFalse(command.startswith(("timer pause", "timer resume", "alarm skip")), command)


if __name__ == "__main__":
    unittest.main()

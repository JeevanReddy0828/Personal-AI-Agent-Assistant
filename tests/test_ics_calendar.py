from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from test_everyday_requests import Everyday

from laptop_agent.briefing import Section, parse_format
from laptop_agent.failures import FAILURES
from laptop_agent.safety import RiskLevel
from laptop_agent.tools.ics_calendar import CalendarTool, on_day, parse

LOCAL = timezone(timedelta(hours=-5))
DAY = date(2026, 12, 8)  # a Tuesday


def ics(*events: str) -> str:
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + "".join(events) + "END:VCALENDAR\r\n"


def vevent(*lines: str) -> str:
    return "BEGIN:VEVENT\r\n" + "".join(line + "\r\n" for line in lines) + "END:VEVENT\r\n"


def recorded() -> list[str]:
    return [str(entry["where"]) for entry in FAILURES.recent(5)]


def titles(text: str, day: date = DAY) -> list[str]:
    return [str(item["summary"]) for item in on_day(parse(text, LOCAL), day, LOCAL)]


class ParseTests(unittest.TestCase):
    def test_a_folded_escaped_event_in_utc_is_read_in_local_time(self) -> None:
        text = ics(
            vevent(
                "DTSTART:20261208T150000Z",
                "DTEND:20261208T160000Z",
                "SUMMARY:Design review\\, round 2 with the",
                "  team",
                "LOCATION:Room 4",
            )
        )
        (item,) = on_day(parse(text, LOCAL), DAY, LOCAL)
        self.assertEqual(
            item,
            {
                "summary": "Design review, round 2 with the team",
                "all_day": False,
                "location": "Room 4",
                "start": "10:00",
            },
        )

    def test_all_day_events_come_first_and_a_multi_day_one_covers_each_day(self) -> None:
        text = ics(
            vevent("DTSTART:20261208T130000Z", "SUMMARY:Standup"),
            vevent("DTSTART;VALUE=DATE:20261207", "DTEND;VALUE=DATE:20261210", "SUMMARY:Offsite"),
            vevent("DTSTART;VALUE=DATE:20261209", "DTEND;VALUE=DATE:20261210", "SUMMARY:Tomorrow only"),
        )
        self.assertEqual(titles(text), ["Offsite", "Standup"])
        self.assertEqual(titles(text, date(2026, 12, 10)), [], "an all-day DTEND is the day after it ends")

    def test_a_zone_it_cannot_load_is_recorded_and_read_as_local(self) -> None:
        text = ics(vevent("DTSTART;TZID=Eastern Standard Time:20261208T090000", "SUMMARY:Outlook meeting"))
        (item,) = on_day(parse(text, LOCAL), DAY, LOCAL)
        self.assertEqual(item["start"], "09:00")
        self.assertIn("calendar/zone", recorded())


class RepeatTests(unittest.TestCase):
    def test_weekly_on_named_days_every_other_week(self) -> None:
        text = ics(vevent("DTSTART:20261201T140000Z", "RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH", "SUMMARY:1:1"))
        self.assertEqual(titles(text, date(2026, 12, 1)), ["1:1"])
        self.assertEqual(titles(text, date(2026, 12, 3)), ["1:1"])
        self.assertEqual(titles(text, DAY), [], "the off week")
        self.assertEqual(titles(text, date(2026, 12, 15)), ["1:1"])

    def test_count_until_and_exdate_end_or_skip_a_repeat(self) -> None:
        daily = vevent("DTSTART:20261206T140000Z", "RRULE:FREQ=DAILY;COUNT=3", "SUMMARY:Course")
        self.assertEqual(titles(ics(daily)), ["Course"], "the third of three")
        self.assertEqual(titles(ics(daily), date(2026, 12, 9)), [])
        until = vevent("DTSTART:20261201T140000Z", "RRULE:FREQ=DAILY;UNTIL=20261207T235959Z", "SUMMARY:Sprint")
        self.assertEqual(titles(ics(until)), [])
        skipped = vevent("DTSTART:20261201T140000Z", "RRULE:FREQ=WEEKLY", "EXDATE:20261208T140000Z", "SUMMARY:Gym")
        self.assertEqual(titles(ics(skipped)), [])
        self.assertEqual(titles(ics(skipped), date(2026, 12, 15)), ["Gym"])

    def test_monthly_and_yearly_on_the_start_day(self) -> None:
        text = ics(
            vevent("DTSTART;VALUE=DATE:20260908", "RRULE:FREQ=MONTHLY", "SUMMARY:Rent"),
            vevent("DTSTART;VALUE=DATE:19991208", "RRULE:FREQ=YEARLY", "SUMMARY:Birthday"),
        )
        self.assertEqual(titles(text), ["Rent", "Birthday"])
        self.assertEqual(titles(text, date(2026, 12, 9)), [])

    def test_a_repeat_it_cannot_read_is_left_out_and_recorded(self) -> None:
        text = ics(vevent("DTSTART:20261201T140000Z", "RRULE:FREQ=MONTHLY;BYDAY=2TU", "SUMMARY:Board"))
        self.assertEqual(titles(text), [])
        self.assertIn("calendar/rule", recorded())


class _Gate:
    def __init__(self) -> None:
        self.requests: list[object] = []

    def require(self, request: object) -> None:
        self.requests.append(request)


class ToolTests(unittest.TestCase):
    def test_no_address_says_how_to_connect_one(self) -> None:
        result = CalendarTool(None).events(DAY, LOCAL)
        self.assertFalse(result.ok)
        self.assertTrue(result.data["missing"])
        self.assertIn("CALENDAR_ICS_URL", result.message)

    def test_a_webcal_link_is_read_over_https_as_a_medium_network_read(self) -> None:
        asked: list[str] = []
        gate = _Gate()

        def fetch(url: str) -> str:
            asked.append(url)
            return ics(vevent("DTSTART:20261208T150000Z", "SUMMARY:Review"))

        tool = CalendarTool("webcal://calendar.example/private.ics", approval_gate=gate, fetch=fetch)  # type: ignore[arg-type]
        result = tool.events(DAY, LOCAL)
        self.assertTrue(result.ok)
        self.assertEqual(asked, ["https://calendar.example/private.ics"])
        self.assertEqual([request.risk for request in gate.requests], [RiskLevel.MEDIUM])  # type: ignore[attr-defined]
        self.assertEqual(result.message, "- 10:00 AM: Review")
        self.assertNotIn("calendar.example", result.message, "the private address is never shown back")

    def test_a_dead_link_and_a_page_that_is_not_a_calendar_each_say_so(self) -> None:
        def dead(url: str) -> str:
            raise OSError("offline")

        FAILURES.clear()
        offline = CalendarTool("https://x/c.ics", fetch=dead).events(DAY, LOCAL)
        self.assertEqual(offline.message, "Couldn't reach the calendar just now.")
        page = CalendarTool("https://x/c.ics", fetch=lambda url: "<html>sign in</html>").events(DAY, LOCAL)
        self.assertEqual(page.message, "That address did not return a calendar.")
        self.assertEqual(recorded(), ["calendar/fetch", "calendar/fetch"])


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.everyday = Everyday(Path(self._tmp.name), llm="none")
        self.orchestrator = self.everyday.orchestrator
        now = datetime.now().astimezone()
        tomorrow = (now + timedelta(days=1)).replace(hour=9, minute=30).strftime("%Y%m%dT%H%M%S")
        today = now.replace(hour=11, minute=0).strftime("%Y%m%dT%H%M%S")
        feed = ics(vevent(f"DTSTART:{tomorrow}", "SUMMARY:Dentist"), vevent(f"DTSTART:{today}", "SUMMARY:Lunch"))
        self.orchestrator._calendar_tool_cache = CalendarTool("https://x/c.ics", fetch=lambda url: feed)

    def tearDown(self) -> None:
        for thread in threading.enumerate():
            if thread.name.startswith("briefing"):
                thread.join(10)
        self._tmp.cleanup()

    def test_asking_what_is_on_the_calendar_tomorrow_reads_tomorrow(self) -> None:
        result, ran = self.everyday.say("what's on my calendar tomorrow?")
        self.assertEqual(ran, "calendar tomorrow")
        self.assertEqual(result.message, "**Tomorrow on your calendar**\n- 9:30 AM: Dentist")

    def test_the_whole_sentence_is_matched_never_the_word(self) -> None:
        for text in ("what's on my calendar", "show me my calendar", "what's on my calendar today?"):
            self.assertEqual(self.everyday.say(text)[1], "calendar", text)
        result, _ran = self.everyday.say("calendar")
        self.assertEqual(result.message, "**Today on your calendar**\n- 11:00 AM: Lunch")
        for text in ("my calendar is a mess", "i hate calendars", "the calendar app is slow"):
            self.assertNotIn("calendar", self.everyday.say(text)[1] or "", text)

    def test_the_briefing_carries_the_calendar_by_default_once_one_is_connected(self) -> None:
        self.assertEqual(parse_format("calendar, weather")[0][0], Section("calendar"))
        result, ran = self.everyday.say("briefing")
        self.assertEqual(ran, "briefing")
        self.assertIn("**Calendar**\n- 11:00 AM: Lunch", result.message)
        self.assertNotIn("Dentist", result.message)
        self.assertLess(result.message.index("**Reminders**"), result.message.index("**Calendar**"))


if __name__ == "__main__":
    unittest.main()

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
from laptop_agent.tools.ics_calendar import CACHE_SECONDS, CalendarTool, day_label, next_event, on_day, parse, week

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

    def test_outlooks_windows_zone_names_are_read_as_their_real_zones(self) -> None:
        text = ics(vevent('DTSTART;TZID="Pacific Standard Time":20261208T090000', "SUMMARY:Outlook meeting"))
        (item,) = on_day(parse(text, LOCAL), DAY, LOCAL)
        self.assertEqual(item["start"], "12:00", "9 AM Pacific is noon at UTC-5")

    def test_an_offset_style_zone_name_is_read_at_that_offset_and_recorded(self) -> None:
        FAILURES.clear()
        text = ics(vevent('DTSTART;TZID="(UTC+05:30) Chennai, Kolkata":20261208T200000', "SUMMARY:Call home"))
        (item,) = on_day(parse(text, LOCAL), DAY, LOCAL)
        self.assertEqual(item["start"], "09:30")
        self.assertIn("calendar/zone", recorded())

    def test_a_zone_it_cannot_load_is_recorded_and_read_as_local(self) -> None:
        FAILURES.clear()
        text = ics(vevent("DTSTART;TZID=Somewhere Standard Time:20261208T090000", "SUMMARY:Unknown zone"))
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

    def test_monthly_on_a_numbered_or_last_weekday(self) -> None:
        text = ics(
            vevent("DTSTART:20261110T140000Z", "RRULE:FREQ=MONTHLY;BYDAY=2TU", "SUMMARY:Board"),
            vevent("DTSTART:20261127T140000Z", "RRULE:FREQ=MONTHLY;BYDAY=-1FR", "SUMMARY:Payday"),
        )
        self.assertEqual(titles(text), ["Board"], "8 December is the second Tuesday")
        self.assertEqual(titles(text, date(2026, 12, 1)), [], "the first Tuesday")
        self.assertEqual(titles(text, date(2026, 12, 25)), ["Payday"], "the last Friday")
        self.assertEqual(titles(text, date(2026, 12, 18)), [])

    def test_a_repeat_it_cannot_read_is_left_out_and_recorded(self) -> None:
        FAILURES.clear()
        text = ics(vevent("DTSTART:20261201T140000Z", "RRULE:FREQ=MONTHLY;BYSETPOS=2;BYDAY=TU", "SUMMARY:Board"))
        self.assertEqual(titles(text), [])
        yearly = ics(vevent("DTSTART:20261126T140000Z", "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=4TH", "SUMMARY:Thanks"))
        self.assertEqual(titles(yearly, date(2027, 11, 26)), [], "a yearly weekday is not guessed as a date")
        self.assertIn("calendar/rule", recorded())

    def test_a_moved_instance_replaces_its_slot_and_a_cancelled_one_disappears(self) -> None:
        series = vevent("UID:sync-1", "DTSTART:20261201T150000Z", "RRULE:FREQ=WEEKLY", "SUMMARY:Sync")
        moved = vevent("UID:sync-1", "RECURRENCE-ID:20261208T150000Z", "DTSTART:20261208T190000Z", "SUMMARY:Sync")
        cancelled = vevent(
            "UID:sync-1",
            "RECURRENCE-ID:20261215T150000Z",
            "DTSTART:20261215T150000Z",
            "STATUS:CANCELLED",
            "SUMMARY:Sync",
        )
        events = parse(ics(series, moved, cancelled), LOCAL)
        self.assertEqual([item["start"] for item in on_day(events, DAY, LOCAL)], ["14:00"], "once, at the new time")
        self.assertEqual(on_day(events, date(2026, 12, 15), LOCAL), [])
        self.assertEqual(titles(ics(series, moved, cancelled), date(2026, 12, 22)), ["Sync"])

    def test_a_cancelled_one_off_event_is_left_out(self) -> None:
        self.assertEqual(titles(ics(vevent("DTSTART:20261208T150000Z", "STATUS:CANCELLED", "SUMMARY:Off"))), [])


class SpanTests(unittest.TestCase):
    def test_the_week_lists_only_days_with_something_on_them(self) -> None:
        text = ics(
            vevent("DTSTART:20261208T150000Z", "SUMMARY:Review"),
            vevent("DTSTART;VALUE=DATE:20261211", "SUMMARY:Holiday"),
            vevent("DTSTART:20261216T150000Z", "SUMMARY:Too late"),
        )
        days = week(parse(text, LOCAL), DAY, LOCAL)
        self.assertEqual(
            [(day.isoformat(), [i["summary"] for i in items]) for day, items in days],
            [("2026-12-08", ["Review"]), ("2026-12-11", ["Holiday"])],
        )
        self.assertEqual(day_label(date(2026, 12, 11), DAY), "Friday 11 Dec")

    def test_the_next_event_skips_what_has_started_and_all_day_entries(self) -> None:
        text = ics(
            vevent("DTSTART:20261208T140000Z", "SUMMARY:Started"),
            vevent("DTSTART;VALUE=DATE:20261209", "SUMMARY:Holiday"),
            vevent("DTSTART:20261209T150000Z", "SUMMARY:Review", "LOCATION:Room 4"),
        )
        now = datetime(2026, 12, 8, 9, 30, tzinfo=LOCAL)
        item = next_event(parse(text, LOCAL), now, LOCAL)
        self.assertEqual((item or {}).get("summary"), "Review")
        result = CalendarTool("https://x/c.ics", fetch=lambda url: text).next(now, LOCAL)
        self.assertEqual(result.message, "Tomorrow at 10:00 AM: Review (Room 4)")
        empty = CalendarTool("https://x/c.ics", fetch=lambda url: ics()).next(now, LOCAL)
        self.assertEqual(empty.message, "Nothing coming up on the calendar in the next month.")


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


class FeedTests(unittest.TestCase):
    def test_several_links_are_merged_and_a_dead_one_does_not_hide_the_rest(self) -> None:
        feeds = {
            "https://a/c.ics": ics(vevent("DTSTART:20261208T150000Z", "SUMMARY:Work")),
            "https://b/c.ics": ics(vevent("DTSTART:20261208T130000Z", "SUMMARY:Family")),
        }

        def fetch(url: str) -> str:
            if url not in feeds:
                raise OSError("offline")
            return feeds[url]

        tool = CalendarTool("https://a/c.ics, webcal://b/c.ics  https://dead/c.ics", fetch=fetch)
        self.assertEqual(tool.urls, ["https://a/c.ics", "https://b/c.ics", "https://dead/c.ics"])
        self.assertEqual(tool.events(DAY, LOCAL).message, "- 8:00 AM: Family\n- 10:00 AM: Work")

    def test_the_feed_is_fetched_once_a_quarter_hour(self) -> None:
        fetched: list[str] = []
        moment = [1000.0]

        def fetch(url: str) -> str:
            fetched.append(url)
            return ics(vevent("DTSTART:20261208T150000Z", "SUMMARY:Review"))

        tool = CalendarTool("https://x/c.ics", fetch=fetch, now=lambda: moment[0])
        tool.events(DAY, LOCAL)
        tool.week(DAY, LOCAL)
        moment[0] += CACHE_SECONDS - 1
        tool.events(DAY, LOCAL)
        self.assertEqual(len(fetched), 1)
        moment[0] += 2
        tool.events(DAY, LOCAL)
        self.assertEqual(len(fetched), 2)

    def test_a_failed_fetch_is_not_cached(self) -> None:
        answers = [OSError("offline"), ics(vevent("DTSTART:20261208T150000Z", "SUMMARY:Review"))]

        def fetch(url: str) -> str:
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        tool = CalendarTool("https://x/c.ics", fetch=fetch, now=lambda: 0.0)
        self.assertFalse(tool.events(DAY, LOCAL).ok)
        self.assertTrue(tool.events(DAY, LOCAL).ok)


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

    def test_this_week_and_the_next_meeting_are_their_own_commands(self) -> None:
        for text in (
            "what's on my calendar this week",
            "what do i have this week?",
            "show me my schedule for this week",
        ):
            self.assertEqual(self.everyday.say(text)[1], "calendar week", text)
        for text in ("what's my next meeting?", "what's next on my calendar"):
            self.assertEqual(self.everyday.say(text)[1], "calendar next", text)
        for text in ("when is my next appointment", "when's my next meeting", "when is my dentist appointment"):
            result, _ran = self.everyday.say(text)
            self.assertTrue(result.message.startswith("**Next on your calendar**\n"), (text, result.message))
        self.assertIn("Tomorrow at 9:30 AM: Dentist", self.everyday.say("when is my dentist appointment")[0].message)
        result, _ran = self.everyday.say("when is my piano lesson")
        self.assertIn("I don't know when your piano lesson is", result.message, "nothing by that name")
        result, _ran = self.everyday.say("calendar week")
        self.assertTrue(result.message.startswith("**This week on your calendar**\n"))
        self.assertIn("9:30 AM: Dentist", result.message)
        result, _ran = self.everyday.say("calendar next")
        self.assertTrue(result.message.startswith("**Next on your calendar**\n"))
        for text in ("my next meeting was a disaster", "the next meeting of the club is friday"):
            self.assertNotEqual(self.everyday.say(text)[1], "calendar next", text)

    def test_with_no_calendar_the_week_and_next_say_so_honestly(self) -> None:
        self.orchestrator._calendar_tool_cache = CalendarTool(None)
        for text in ("calendar week", "calendar next"):
            result, _ran = self.everyday.say(text)
            self.assertIn("no calendar is connected", result.message, text)

    def test_the_briefing_carries_the_calendar_by_default_once_one_is_connected(self) -> None:
        self.assertEqual(parse_format("calendar, weather")[0][0], Section("calendar"))
        result, ran = self.everyday.say("briefing")
        self.assertEqual(ran, "briefing")
        self.assertIn("**Calendar**\n- 11:00 AM: Lunch", result.message)
        self.assertNotIn("Dentist", result.message)
        self.assertLess(result.message.index("**Reminders**"), result.message.index("**Calendar**"))


if __name__ == "__main__":
    unittest.main()

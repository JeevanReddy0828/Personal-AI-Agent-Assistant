"""`calendar [today|tomorrow|week|next]` and the briefing's calendar section, from ICS links.

Google Calendar, Outlook and iCloud each give a private "secret address in iCal format": a
URL anyone holding it can read, so it lives in `.env` as CALENDAR_ICS_URL (several, separated
by spaces or commas) and is never shown back. Reading it is a network read (MEDIUM, like the
weather), cached for a quarter of an hour so the briefing and a question share one fetch.

The parser is the stdlib only: it unfolds lines, reads each VEVENT's start, end, summary and
location, and expands the everyday repeats - DAILY, WEEKLY (with BYDAY), MONTHLY on a day of the
month or a weekday ("2TU", "-1FR"), and YEARLY on the start's own day, with INTERVAL, COUNT, UNTIL
and EXDATE. A moved or cancelled instance (RECURRENCE-ID) replaces its slot in the series, and
Outlook's Windows zone names ("Pacific Standard Time") are read as their IANA zones. A repeat it
cannot read (BYSETPOS, a yearly weekday) is left out and recorded rather than guessed.
"""

from __future__ import annotations

import re
import time as clock
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo

from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult

Fetch = Callable[[str], str]
_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_MAX_DAYS = 3700  # how far a COUNT is walked: ten years of a daily repeat
_UNSUPPORTED = ("BYSETPOS", "BYWEEKNO", "BYYEARDAY", "BYHOUR", "BYMINUTE")
CACHE_SECONDS = 900.0
# Outlook and Exchange write Windows zone names; these are CLDR's windowsZones defaults.
_WINDOWS_ZONES = {
    "Dateline Standard Time": "Etc/GMT+12",
    "UTC-11": "Etc/GMT+11",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "Alaskan Standard Time": "America/Anchorage",
    "Pacific Standard Time": "America/Los_Angeles",
    "Pacific Standard Time (Mexico)": "America/Tijuana",
    "US Mountain Standard Time": "America/Phoenix",
    "Mountain Standard Time": "America/Denver",
    "Central Standard Time": "America/Chicago",
    "Central America Standard Time": "America/Guatemala",
    "Central Standard Time (Mexico)": "America/Mexico_City",
    "Canada Central Standard Time": "America/Regina",
    "Eastern Standard Time": "America/New_York",
    "US Eastern Standard Time": "America/Indiana/Indianapolis",
    "SA Pacific Standard Time": "America/Bogota",
    "Atlantic Standard Time": "America/Halifax",
    "Newfoundland Standard Time": "America/St_Johns",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Argentina Standard Time": "America/Argentina/Buenos_Aires",
    "UTC": "UTC",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Romance Standard Time": "Europe/Paris",
    "Central European Standard Time": "Europe/Warsaw",
    "W. Central Africa Standard Time": "Africa/Lagos",
    "GTB Standard Time": "Europe/Bucharest",
    "E. Europe Standard Time": "Europe/Chisinau",
    "FLE Standard Time": "Europe/Kiev",
    "Israel Standard Time": "Asia/Jerusalem",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Egypt Standard Time": "Africa/Cairo",
    "Turkey Standard Time": "Europe/Istanbul",
    "Russian Standard Time": "Europe/Moscow",
    "Arab Standard Time": "Asia/Riyadh",
    "Arabian Standard Time": "Asia/Dubai",
    "Iran Standard Time": "Asia/Tehran",
    "Pakistan Standard Time": "Asia/Karachi",
    "India Standard Time": "Asia/Kolkata",
    "Sri Lanka Standard Time": "Asia/Colombo",
    "Nepal Standard Time": "Asia/Kathmandu",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "SE Asia Standard Time": "Asia/Bangkok",
    "China Standard Time": "Asia/Shanghai",
    "Singapore Standard Time": "Asia/Singapore",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "E. Australia Standard Time": "Australia/Brisbane",
    "Cen. Australia Standard Time": "Australia/Adelaide",
    "W. Australia Standard Time": "Australia/Perth",
    "New Zealand Standard Time": "Pacific/Auckland",
}
_OFFSET_NAME = re.compile(r"\(UTC(?:(?P<sign>[+-])(?P<h>\d\d):(?P<m>\d\d))?\)")


def _fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "laptop-agent-calendar"})
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - the user's own link
        return response.read().decode("utf-8", errors="replace")


@dataclass(frozen=True)
class Event:
    summary: str
    start: datetime | date
    end: datetime | date | None
    location: str = ""
    rule: dict[str, str] | None = None
    exdates: frozenset[date] = frozenset()
    uid: str = ""
    recurrence: date | None = None

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _split_property(line: str) -> tuple[str, str]:
    """Name and parameters, then the value, at the first colon outside quotes: Outlook quotes zone
    names such as TZID="(UTC+05:30) Chennai", whose own colon split the line in the wrong place."""
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ":" and not quoted:
            return line[:index], line[index + 1 :]
    return line, ""


def _unescape(value: str) -> str:
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m[1] in "nN" else m[1], value).strip()


def _zone(name: str | None, local: tzinfo) -> tzinfo:
    if not name:
        return local
    name = name.strip().strip('"')
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(_WINDOWS_ZONES.get(name, name))
    except Exception as exc:  # an unknown name, or no tzdata on Windows
        offset = _OFFSET_NAME.search(name)
        if offset:
            # "(UTC-05:00) Eastern Time (US & Canada)": right except across a clock change.
            record_failure("calendar/zone", exc, zone=name, read_as="fixed offset")
            minutes = int(offset["h"] or 0) * 60 + int(offset["m"] or 0)
            return timezone(timedelta(minutes=-minutes if offset["sign"] == "-" else minutes))
        record_failure("calendar/zone", exc, zone=name)
        return local


def _moment(params: dict[str, str], value: str, local: tzinfo) -> datetime | date | None:
    value = value.strip()
    try:
        if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
            return datetime.strptime(value[:8], "%Y%m%d").date()
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=_zone(params.get("TZID"), local))
    except ValueError as exc:
        record_failure("calendar/date", exc, value=value)
        return None


def _day(moment: datetime | date, local: tzinfo) -> date:
    return moment.astimezone(local).date() if isinstance(moment, datetime) else moment


def parse(text: str, local: tzinfo) -> list[Event]:
    """Every event, with a moved or cancelled instance of a series taking that instance's slot."""
    events: list[Event] = []
    cancelled: set[tuple[str, date]] = set()
    fields: dict[str, object] | None = None
    exdates: set[date] = set()
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            fields, exdates = {}, set()
            continue
        if line == "END:VEVENT":
            start = fields.get("start") if fields is not None else None
            if fields is not None and isinstance(start, (datetime, date)):
                end = fields.get("end")
                rule = fields.get("rule")
                recurrence = fields.get("recurrence")
                event = Event(
                    summary=str(fields.get("summary") or "(no title)"),
                    start=start,
                    end=end if isinstance(end, (datetime, date)) else None,
                    location=str(fields.get("location") or ""),
                    rule=rule if isinstance(rule, dict) and not recurrence else None,
                    exdates=frozenset(exdates),
                    uid=str(fields.get("uid") or ""),
                    recurrence=recurrence if isinstance(recurrence, date) else None,
                )
                if fields.get("status") != "CANCELLED":
                    events.append(event)
                elif event.recurrence is not None:
                    cancelled.add((event.uid, event.recurrence))
            fields = None
            continue
        if fields is None or ":" not in line:
            continue
        head, value = _split_property(line)
        name, *raw_params = head.split(";")
        params = dict(part.split("=", 1) for part in raw_params if "=" in part)
        name = name.upper()
        if name == "SUMMARY":
            fields["summary"] = _unescape(value)
        elif name == "LOCATION":
            fields["location"] = _unescape(value)
        elif name in ("DTSTART", "DTEND"):
            fields["start" if name == "DTSTART" else "end"] = _moment(params, value, local)
        elif name == "UID":
            fields["uid"] = value.strip()
        elif name == "STATUS":
            fields["status"] = value.strip().upper()
        elif name == "RECURRENCE-ID":
            moment = _moment(params, value, local)
            if moment is not None:
                fields["recurrence"] = _day(moment, local)
        elif name == "RRULE":
            fields["rule"] = dict(part.split("=", 1) for part in value.split(";") if "=" in part)
        elif name == "EXDATE":
            for item in value.split(","):
                moment = _moment(params, item, local)
                if moment is not None:
                    exdates.add(_day(moment, local))
    return _apply_overrides(events, cancelled)


def _apply_overrides(events: list[Event], cancelled: set[tuple[str, date]]) -> list[Event]:
    """A series loses each instance that was moved (it is listed again as its own event) or
    cancelled; without this a moved meeting showed twice, at the old time and the new."""
    taken: dict[str, set[date]] = {}
    for uid, day in cancelled:
        taken.setdefault(uid, set()).add(day)
    for event in events:
        if event.recurrence is not None and event.uid:
            taken.setdefault(event.uid, set()).add(event.recurrence)
    return [
        replace(event, exdates=event.exdates | taken[event.uid]) if event.rule and event.uid in taken else event
        for event in events
    ]


def _matches(rule: dict[str, str], first: date, day: date) -> bool:
    interval = int(rule["INTERVAL"]) if rule.get("INTERVAL", "").isdigit() else 1
    freq = rule.get("FREQ", "")
    if freq == "DAILY":
        return (day - first).days % interval == 0
    if freq == "WEEKLY":
        days = {_DAYS[d[-2:]] for d in rule.get("BYDAY", "").split(",") if d[-2:] in _DAYS} or {first.weekday()}
        weeks = ((day - timedelta(days=day.weekday())) - (first - timedelta(days=first.weekday()))).days // 7
        return day.weekday() in days and weeks % interval == 0
    if freq == "MONTHLY":
        months = (day.year - first.year) * 12 + day.month - first.month
        if months % interval:
            return False
        if rule.get("BYDAY"):
            return any(_nth_weekday(spec, day) for spec in rule["BYDAY"].split(","))
        wanted = {int(d) for d in rule.get("BYMONTHDAY", "").split(",") if d.isdigit()} or {first.day}
        return day.day in wanted
    if freq == "YEARLY":
        return (day.month, day.day) == (first.month, first.day) and (day.year - first.year) % interval == 0
    return False


def _nth_weekday(spec: str, day: date) -> bool:
    """`TU` (every Tuesday of the month), `2TU` (the second), `-1FR` (the last Friday)."""
    found = re.fullmatch(r"([+-]?\d)?(MO|TU|WE|TH|FR|SA|SU)", spec.strip())
    if not found or day.weekday() != _DAYS[found[2]]:
        return False
    if not found[1]:
        return True
    nth = int(found[1])
    if nth > 0:
        return (day.day - 1) // 7 + 1 == nth
    following = date(day.year + day.month // 12, day.month % 12 + 1, 1)
    return ((following - day).days - 1) // 7 + 1 == -nth


def _repeats_on(event: Event, day: date, local: tzinfo) -> bool:
    rule = event.rule or {}
    first = _day(event.start, local)
    if day < first or day in event.exdates:
        return False
    if any(key in rule for key in _UNSUPPORTED) or (rule.get("FREQ") == "YEARLY" and "BYDAY" in rule):
        record_failure("calendar/rule", "repeat not read", rule=";".join(f"{k}={v}" for k, v in rule.items()))
        return False
    until = rule.get("UNTIL")
    if until:
        end = _moment({}, until, local)
        if end is not None and day > _day(end, local):
            return False
    if not _matches(rule, first, day):
        return False
    count = rule.get("COUNT", "")
    if count.isdigit():
        if (day - first).days > _MAX_DAYS:
            return False
        seen = sum(1 for n in range((day - first).days + 1) if _matches(rule, first, first + timedelta(days=n)))
        return seen <= int(count)
    return True


def on_day(events: list[Event], day: date, local: tzinfo) -> list[dict[str, object]]:
    """The events that happen on `day`, all-day ones first, then by start time."""
    found: list[tuple[bool, time, dict[str, object]]] = []
    for event in events:
        first = _day(event.start, local)
        if event.rule:
            happens = _repeats_on(event, day, local)
        else:
            last = _day(event.end, local) if event.end is not None else first
            if event.all_day and event.end is not None and last > first:
                last -= timedelta(days=1)  # an all-day DTEND is the day after it ends
            happens = first <= day <= last
        if not happens:
            continue
        item: dict[str, object] = {"summary": event.summary, "all_day": event.all_day, "location": event.location}
        when = time.min
        if isinstance(event.start, datetime):
            when = event.start.astimezone(local).time()
            item["start"] = when.strftime("%H:%M")
        found.append((not event.all_day, when, item))
    found.sort(key=lambda entry: (entry[0], entry[1]))
    return [item for _timed, _when, item in found]


def _clock(start: str) -> str:
    hour, minute = (int(part) for part in start.split(":"))
    return datetime(2000, 1, 1, hour, minute).strftime("%I:%M %p").lstrip("0")


def event_line(item: dict[str, object]) -> str:
    where = f" ({item['location']})" if item.get("location") else ""
    if item.get("all_day"):
        return f"- All day: {item['summary']}{where}"
    return f"- {_clock(str(item['start']))}: {item['summary']}{where}"


def week(events: list[Event], first: date, local: tzinfo, days: int = 7) -> list[tuple[date, list[dict[str, object]]]]:
    """Each day from `first` that has something on it, with its events."""
    spans = ((first + timedelta(days=n), on_day(events, first + timedelta(days=n), local)) for n in range(days))
    return [(day, items) for day, items in spans if items]


def next_event(
    events: list[Event], now: datetime, local: tzinfo, horizon: int = 30, words: tuple[str, ...] = ()
) -> dict[str, object] | None:
    """The first timed event that has not started yet, within `horizon` days; with `words`, the
    first event (all-day ones too) whose title holds every one of them."""
    today = now.astimezone(local)
    for n in range(horizon + 1):
        day = today.date() + timedelta(days=n)
        for item in on_day(events, day, local):
            title = str(item["summary"]).lower()
            if words and not all(word in title for word in words):
                continue
            if item.get("all_day") and not words:
                continue
            if n == 0 and not item.get("all_day") and str(item["start"]) <= today.strftime("%H:%M"):
                continue
            return {**item, "day": day.isoformat()}
    return None


def day_label(day: date, today: date) -> str:
    if day == today:
        return "Today"
    if day == today + timedelta(days=1):
        return "Tomorrow"
    return f"{day:%A} {day.day} {day:%b}"


class CalendarTool:
    def __init__(
        self,
        url: str | None,
        approval_gate: ApprovalGate | None = None,
        fetch: Fetch = _fetch,
        now: Callable[[], float] = clock.monotonic,
    ) -> None:
        self.urls = [_https(part) for part in re.split(r"[\s,]+", url or "") if part]
        self._gate = approval_gate
        self._fetch = fetch
        self._now = now
        self._cache: tuple[float, list[str]] | None = None

    def _feeds(self) -> list[str] | ToolResult:
        if not self.urls:
            return ToolResult.failure(
                "No calendar is connected. Put your calendar's private iCal address in .env as "
                "CALENDAR_ICS_URL (Google: Settings > your calendar > Secret address in iCal format).",
                missing=True,
            )
        if self._gate is not None:
            self._gate.require(
                ApprovalRequest(
                    action="Read your calendar",
                    risk=RiskLevel.MEDIUM,
                    reason="The calendar is fetched from its iCal address over the network.",
                )
            )
        if self._cache is not None and self._now() - self._cache[0] < CACHE_SECONDS:
            return self._cache[1]
        feeds: list[str] = []
        problem = "Couldn't reach the calendar just now."
        for url in self.urls:
            try:
                text = self._fetch(url)
            except Exception as exc:
                record_failure("calendar/fetch", exc)
                continue
            if "BEGIN:VCALENDAR" not in text:
                record_failure("calendar/fetch", "the address did not return a calendar")
                problem = "That address did not return a calendar."
                continue
            feeds.append(text)
        if not feeds:
            return ToolResult.failure(problem)
        self._cache = (self._now(), feeds)
        return feeds

    def _events(self, local: tzinfo) -> list[Event] | ToolResult:
        feeds = self._feeds()
        if isinstance(feeds, ToolResult):
            return feeds
        return [event for text in feeds for event in parse(text, local)]

    def events(self, day: date, local: tzinfo) -> ToolResult:
        found = self._events(local)
        if isinstance(found, ToolResult):
            return found
        items = on_day(found, day, local)
        return ToolResult.success(
            "\n".join(event_line(item) for item in items) if items else "Nothing on the calendar.",
            events=items,
            day=day.isoformat(),
        )

    def week(self, today: date, local: tzinfo) -> ToolResult:
        found = self._events(local)
        if isinstance(found, ToolResult):
            return found
        days = week(found, today, local)
        lines = [
            f"**{day_label(day, today)}**\n" + "\n".join(event_line(item) for item in items) for day, items in days
        ]
        return ToolResult.success(
            "\n\n".join(lines) if lines else "Nothing on the calendar this week.",
            days=[{"day": day.isoformat(), "events": items} for day, items in days],
        )

    def next(self, now: datetime, local: tzinfo, words: tuple[str, ...] = ()) -> ToolResult:
        found = self._events(local)
        if isinstance(found, ToolResult):
            return found
        horizon = 90 if words else 30
        item = next_event(found, now, local, horizon, words)
        if item is None:
            return ToolResult.success(
                f"Nothing {'like that ' if words else ''}coming up on the calendar in the next "
                f"{'three months' if words else 'month'}.",
                event=None,
            )
        day = date.fromisoformat(str(item["day"]))
        where = f" ({item['location']})" if item.get("location") else ""
        label = day_label(day, now.astimezone(local).date())
        when = f"{label}, all day" if item.get("all_day") else f"{label} at {_clock(str(item['start']))}"
        return ToolResult.success(f"{when}: {item['summary']}{where}", event=item)


def _https(url: str) -> str:
    return "https://" + url[len("webcal://") :] if url.lower().startswith("webcal://") else url

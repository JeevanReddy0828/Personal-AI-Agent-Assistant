"""`calendar [today|tomorrow]` and the briefing's calendar section, read from an ICS link.

Google Calendar, Outlook and iCloud each give a private "secret address in iCal format": a
URL anyone holding it can read, so it lives in `.env` as CALENDAR_ICS_URL and is never shown
back. Reading it is a network read (MEDIUM, like the weather). The parser is the stdlib only:
it unfolds lines, reads each VEVENT's start, end, summary and location, and expands the
everyday repeats - DAILY, WEEKLY (with BYDAY), MONTHLY and YEARLY on the start's own day, with
INTERVAL, COUNT, UNTIL and EXDATE. A repeat it cannot read (BYSETPOS, "the 2nd Tuesday") is
left out and recorded rather than guessed. Proof of concept.
"""

from __future__ import annotations

import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult

Fetch = Callable[[str], str]
_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_MAX_DAYS = 3700  # how far a COUNT is walked: ten years of a daily repeat
_UNSUPPORTED = ("BYSETPOS", "BYWEEKNO", "BYYEARDAY", "BYHOUR", "BYMINUTE")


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


def _unescape(value: str) -> str:
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m[1] in "nN" else m[1], value).strip()


def _zone(name: str | None, local: tzinfo) -> tzinfo:
    if not name:
        return local
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception as exc:  # a Windows zone name, or no tzdata on Windows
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
    events: list[Event] = []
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
                events.append(
                    Event(
                        summary=str(fields.get("summary") or "(no title)"),
                        start=start,
                        end=end if isinstance(end, (datetime, date)) else None,
                        location=str(fields.get("location") or ""),
                        rule=rule if isinstance(rule, dict) else None,
                        exdates=frozenset(exdates),
                    )
                )
            fields = None
            continue
        if fields is None or ":" not in line:
            continue
        head, value = line.split(":", 1)
        name, *raw_params = head.split(";")
        params = dict(part.split("=", 1) for part in raw_params if "=" in part)
        name = name.upper()
        if name == "SUMMARY":
            fields["summary"] = _unescape(value)
        elif name == "LOCATION":
            fields["location"] = _unescape(value)
        elif name in ("DTSTART", "DTEND"):
            fields["start" if name == "DTSTART" else "end"] = _moment(params, value, local)
        elif name == "RRULE":
            fields["rule"] = dict(part.split("=", 1) for part in value.split(";") if "=" in part)
        elif name == "EXDATE":
            for item in value.split(","):
                moment = _moment(params, item, local)
                if moment is not None:
                    exdates.add(_day(moment, local))
    return events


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
        wanted = {int(d) for d in rule.get("BYMONTHDAY", "").split(",") if d.isdigit()} or {first.day}
        return day.day in wanted and months % interval == 0
    if freq == "YEARLY":
        return (day.month, day.day) == (first.month, first.day) and (day.year - first.year) % interval == 0
    return False


def _repeats_on(event: Event, day: date, local: tzinfo) -> bool:
    rule = event.rule or {}
    first = _day(event.start, local)
    if day < first or day in event.exdates:
        return False
    if any(key in rule for key in _UNSUPPORTED) or (rule.get("FREQ") == "MONTHLY" and "BYDAY" in rule):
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


def event_line(item: dict[str, object]) -> str:
    where = f" ({item['location']})" if item.get("location") else ""
    if item.get("all_day"):
        return f"- All day: {item['summary']}{where}"
    hour, minute = (int(part) for part in str(item["start"]).split(":"))
    clock = datetime(2000, 1, 1, hour, minute).strftime("%I:%M %p").lstrip("0")
    return f"- {clock}: {item['summary']}{where}"


class CalendarTool:
    def __init__(self, url: str | None, approval_gate: ApprovalGate | None = None, fetch: Fetch = _fetch) -> None:
        self.url = (url or "").strip()
        if self.url.lower().startswith("webcal://"):
            self.url = "https://" + self.url[len("webcal://") :]
        self._gate = approval_gate
        self._fetch = fetch

    def events(self, day: date, local: tzinfo) -> ToolResult:
        if not self.url:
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
        try:
            text = self._fetch(self.url)
        except Exception as exc:
            record_failure("calendar/fetch", exc)
            return ToolResult.failure("Couldn't reach the calendar just now.")
        if "BEGIN:VCALENDAR" not in text:
            record_failure("calendar/fetch", "the address did not return a calendar")
            return ToolResult.failure("That address did not return a calendar.")
        items = on_day(parse(text, local), day, local)
        return ToolResult.success(
            "\n".join(event_line(item) for item in items) if items else "Nothing on the calendar.",
            events=items,
            day=day.isoformat(),
        )

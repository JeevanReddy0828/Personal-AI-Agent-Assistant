from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable

from laptop_agent.safety import ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult

# WMO weather interpretation codes (Open-Meteo) -> plain English.
_WMO = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "freezing fog",
    51: "light drizzle",
    53: "drizzle",
    55: "heavy drizzle",
    56: "freezing drizzle",
    57: "freezing drizzle",
    61: "light rain",
    63: "rain",
    65: "heavy rain",
    66: "freezing rain",
    67: "freezing rain",
    71: "light snow",
    73: "snow",
    75: "heavy snow",
    77: "snow grains",
    80: "light showers",
    81: "showers",
    82: "violent showers",
    85: "snow showers",
    86: "snow showers",
    95: "thunderstorm",
    96: "thunderstorm with hail",
    99: "thunderstorm with hail",
}

# An HTTP transport fetches a URL and returns parsed JSON. Injectable so the success
# path is unit-tested offline, per the websearch/research pattern.
HttpJson = Callable[[str], dict]


def _urllib_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "laptop-agent/1.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


# The words around a place that are not the place. `weather in london`, typed as a
# command, reached the geocoder as "in london" - and then, trimmed by the fallback below,
# as "in"; `weather today` asked it for a town called Today. Every caller gets this, the
# direct command, the instant router and the LLM router alike.
# A day named with the place: "austin on saturday" reached the geocoder whole, so "how hot will
# it be in austin on saturday" found no place. At the start only before "in/at/for/near", since
# Friday Harbor is a town.
_PART_OF_DAY = r"(?:\s+(?:morning|afternoon|evening|night))?"
_DAY_NAME = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_WEEKDAY = rf"(?:(?:on\s+)?(?:this|next|coming)\s+|on\s+)?{_DAY_NAME}{_PART_OF_DAY}"
# At the end, only a weekday said as a day: Mount Sunday is a peak (Codex's review of #251). A bare
# "tokyo friday" stays whole, and the geocoder's fallback without the last word finds Tokyo.
_DAY_SAID = (
    rf"(?:(?:on\s+)?(?:this|next|coming)\s+|on\s+){_DAY_NAME}{_PART_OF_DAY}"
    rf"|{_DAY_NAME}\s+(?:morning|afternoon|evening|night)"
)
_PLACE_HEAD = re.compile(
    r"^(?:(?:the\s+)?(?:weather|forecast|temperature)|like|in|for|at|near|around|of|today|tonight"
    r"|tomorrow|now|right\s+now|this\s+(?:morning|afternoon|evening|week|weekend)|next\s+week"
    rf"|{_WEEKDAY}(?=\s+(?:in|at|for|near)\s))\s+",
    re.IGNORECASE,
)
_PLACE_TAIL = re.compile(
    rf"(?:^|\s+)(?:today|tonight|tomorrow{_PART_OF_DAY}|now|right\s+now|currently|outside|like|please|at\s+the\s+moment"
    r"|this\s+(?:morning|afternoon|evening|week|weekend)|next\s+week|for\s+the\s+week|(?:on|over)\s+the\s+weekend"
    rf"|{_DAY_SAID}|(?:for|over)\s+the\s+next\s+(?:few|couple(?:\s+of)?|\d+)\s+days)\s*$",
    re.IGNORECASE,
)
_NOT_A_PLACE = {
    "in",
    "for",
    "at",
    "near",
    "around",
    "of",
    "the",
    "like",
    "here",
    "there",
    "outside",
    "my area",
    "my location",
    "where i am",
    "me",
    "home",
    "my place",
    "my city",
}


def clean_place(text: str) -> str:
    """The place a weather request names, or '' when it names none."""
    place = (text or "").strip().strip("?.!,'\"")
    previous = None
    while previous != place:
        previous = place
        place = _PLACE_HEAD.sub("", place)
        place = _PLACE_TAIL.sub("", place).strip(" ?.!,'\"")
    return "" if place.lower() in _NOT_A_PLACE else place


def _r(value: object) -> object:
    try:
        return round(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return value


class WeatherTool:
    """Real current conditions + multi-day forecast via Open-Meteo (free, no API key)."""

    GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
    FORECAST = "https://api.open-meteo.com/v1/forecast"

    def __init__(self, transport: HttpJson | None = None, approval_gate: ApprovalGate | None = None) -> None:
        self._get = transport or _urllib_json
        self._gate = approval_gate

    def forecast(self, location: str, days: int = 3) -> ToolResult:
        place = clean_place(location)
        if not place:
            return ToolResult.failure("Where? Try 'weather in Austin'.")
        if self._gate is not None:  # network read -> MEDIUM, like web search / research
            self._gate.require(
                ApprovalRequest(
                    action=f"Look up the weather for {place}",
                    risk=RiskLevel.MEDIUM,
                    reason="A weather lookup calls an external service over the network.",
                )
            )
        # Open-Meteo's geocoder matches a bare city best, so fall back from the full
        # string to forms without a trailing state/country code, e.g. "Austin TX" -> "Austin".
        candidates = [place]
        trimmed = re.sub(r"[,\s]+[A-Za-z]{2,}$", "", place).strip()
        if trimmed and trimmed != place:
            candidates.append(trimmed)
        if "," in place:
            head = place.split(",", 1)[0].strip()
            if head and head not in candidates:
                candidates.append(head)
        matches: list = []
        for candidate in candidates:
            try:
                geo = self._get(f"{self.GEOCODE}?name={urllib.parse.quote(candidate)}&count=1&language=en&format=json")
            except Exception as exc:  # pragma: no cover - network failure path.
                return ToolResult.failure(f"Couldn't reach the weather service: {exc}", retry="network")
            matches = geo.get("results") or []
            if matches:
                break
        if not matches:
            return ToolResult.failure(f"I couldn't find a place called '{place}'.")
        spot = matches[0]
        label = ", ".join(str(part) for part in (spot.get("name"), spot.get("admin1"), spot.get("country")) if part)
        url = (
            f"{self.FORECAST}?latitude={spot['latitude']}&longitude={spot['longitude']}"
            "&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
            f"&timezone=auto&forecast_days={max(1, min(days, 7))}&temperature_unit=fahrenheit&wind_speed_unit=mph"
        )
        try:
            data = self._get(url)
        except Exception as exc:  # pragma: no cover - network failure path.
            return ToolResult.failure(f"Couldn't reach the weather service: {exc}", retry="network")

        current = data.get("current") or {}
        code = _safe_int(current.get("weather_code"))
        now_desc = _WMO.get(code, "unknown conditions")
        daily = data.get("daily") or {}
        times = daily.get("time") or []
        codes = daily.get("weather_code") or []
        highs = daily.get("temperature_2m_max") or []
        lows = daily.get("temperature_2m_min") or []
        precip = daily.get("precipitation_probability_max") or []
        out_days = []
        for i, day in enumerate(times):
            out_days.append(
                {
                    "date": day,
                    "summary": _WMO.get(_safe_int(codes[i] if i < len(codes) else None), "unknown"),
                    "high": highs[i] if i < len(highs) else None,
                    "low": lows[i] if i < len(lows) else None,
                    "precip_chance": precip[i] if i < len(precip) else None,
                }
            )

        lines = [
            f"**{label}** — {now_desc}, {_r(current.get('temperature_2m'))}°F "
            f"(feels like {_r(current.get('apparent_temperature'))}°F), "
            f"humidity {current.get('relative_humidity_2m')}%, wind {_r(current.get('wind_speed_10m'))} mph."
        ]
        for day in out_days:
            chance = f", {day['precip_chance']}% precip" if day["precip_chance"] is not None else ""
            lines.append(f"- {day['date']}: {day['summary']}, high {_r(day['high'])}° / low {_r(day['low'])}°F{chance}")
        return ToolResult.success(
            "\n".join(lines),
            location=label,
            current={**current, "description": now_desc},
            daily=out_days,
        )


def _safe_int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return -1

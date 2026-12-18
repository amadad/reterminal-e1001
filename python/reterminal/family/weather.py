"""Keyless Open-Meteo weather export and display-safe summary for the Now card.

The header shows only slow values: the day's high and low, and the next rain or
snow window. Current temperature and sky condition are left out on purpose. They
change at most device polls, and each change costs the panel a full refresh.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone as dt_timezone
import json
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from reterminal.family.local_source import write_private_json

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
PRECIP_PROBABILITY = 40  # percent; the first hour at or above this is the window
EVENING_HOUR = 18  # from here the kitchen plans for tomorrow
_SNOW_CODES = {71, 73, 75, 77, 85, 86}  # WMO weather codes


def _default_fetch(url: str) -> dict:
    with urlopen(url, timeout=10) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Open-Meteo did not return a JSON object")
    return data


def _next_precip_window(
    hourly: dict, day: date, now_local: datetime, zone: ZoneInfo,
) -> tuple[str | None, str | None]:
    """First hour on `day` that has not ended and is likely wet: (kind, ISO start)."""
    times = hourly.get("time") or []
    probs = hourly.get("precipitation_probability") or []
    codes = hourly.get("weather_code") or []
    for index, raw_time in enumerate(times):
        if index >= len(probs):
            break
        prob = probs[index]
        if not isinstance(prob, (int, float)) or prob < PRECIP_PROBABILITY:
            continue
        try:
            slot = datetime.fromisoformat(str(raw_time)).replace(tzinfo=zone)
        except ValueError:
            continue
        if slot.date() != day or slot + timedelta(hours=1) <= now_local:
            continue
        code = codes[index] if index < len(codes) else None
        return ("Snow" if code in _SNOW_CODES else "Rain"), slot.isoformat()
    return None, None


def export_weather(
    output: Path,
    *,
    latitude: float,
    longitude: float,
    timezone: str = "America/New_York",
    units: str = "fahrenheit",
    now: datetime | None = None,
    fetch_json: Callable[[str], dict] | None = None,
) -> dict:
    """Fetch one day's high/low and next precip window from Open-Meteo; write atomically.

    The day is today, or tomorrow from EVENING_HOUR. An invalid response raises
    before the write, so the previous file stays in place.
    """
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Latitude/longitude out of range")
    if units not in {"fahrenheit", "celsius"}:
        raise ValueError("Units must be 'fahrenheit' or 'celsius'")
    zone = ZoneInfo(timezone)
    instant = now.astimezone(zone) if now is not None else datetime.now(zone)
    day = instant.date() + timedelta(days=1 if instant.hour >= EVENING_HOUR else 0)

    query = urlencode({
        # Two decimals (about 1 km) match the forecast grid. More precision would
        # send a house-level position to a public service for no better forecast.
        "latitude": f"{latitude:.2f}",
        "longitude": f"{longitude:.2f}",
        "hourly": "precipitation_probability,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min",
        "temperature_unit": units,
        "timezone": timezone,
        "forecast_days": 2,
    })
    raw = (fetch_json or _default_fetch)(f"{OPEN_METEO_URL}?{query}")
    try:
        daily = raw["daily"]
        index = daily["time"].index(day.isoformat())
        high = round(float(daily["temperature_2m_max"][index]))
        low = round(float(daily["temperature_2m_min"][index]))
        hourly = raw.get("hourly")
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as exc:
        raise ValueError("Incomplete Open-Meteo forecast payload") from exc

    precip_kind, precip_at = _next_precip_window(
        hourly if isinstance(hourly, dict) else {}, day, instant, zone,
    )
    payload = {
        "checked_at": instant.isoformat(),
        "timezone": timezone,
        "units": units,
        "date": day.isoformat(),
        "high": high,
        "low": low,
        "precip_kind": precip_kind,
        "precip_at": precip_at,
    }
    write_private_json(output, payload)
    return payload


def read_weather_summary(
    path: Path | None,
    *,
    now: datetime | None = None,
    max_age_hours: float = 3.0,
) -> str | None:
    """Return a compact, display-safe weather line if the local export exists and is fresh.

    The line is computed against `now`, not the export time: a forecast for a
    past day is dropped, a window that has ended is dropped, and a window in
    progress reads "now" so steady rain does not change the header each hour.
    """
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        checked = datetime.fromisoformat(str(data["checked_at"]).replace("Z", "+00:00"))
        if checked.tzinfo is None:
            return None
        clock = now or datetime.now(dt_timezone.utc)
        if clock.tzinfo is None:
            clock = clock.replace(tzinfo=checked.tzinfo)
        if (clock - checked).total_seconds() > max_age_hours * 3600:
            return None
        days_ahead = (date.fromisoformat(str(data["date"])) - clock.astimezone(checked.tzinfo).date()).days
        high = int(data["high"])
        low = int(data["low"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if days_ahead not in (0, 1):
        return None

    line = f"H {high}°/L {low}°"
    if days_ahead == 1:
        line = f"Tomorrow {line}"
    kind, raw_start = data.get("precip_kind"), data.get("precip_at")
    try:
        start = datetime.fromisoformat(raw_start) if isinstance(raw_start, str) else None
    except ValueError:
        start = None
    if kind in {"Rain", "Snow"} and start is not None and start.tzinfo is not None \
            and clock < start + timedelta(hours=1):
        line += f" · {kind} {'now' if start <= clock else start.strftime('%-I %p')}"
    return line

"""Tests for keyless Open-Meteo weather export and Now-card weather strip."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from http.client import IncompleteRead
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from reterminal.cli.app import app
from reterminal.family import weather
from reterminal.family.calendar import CalendarItem
from reterminal.family.weather import export_weather, read_weather_summary
from reterminal.providers.calendar import CalendarProvider, render_calendar
from reterminal.providers.manifest import ProviderEntry, build_providers, FeedManifest

NY = ZoneInfo("America/New_York")
MORNING = datetime(2026, 12, 3, 8, 30, tzinfo=NY)
# A public landmark (Times Square). Never put a household position in a test.
PLACE = {"latitude": 40.758, "longitude": -73.9855}


def forecast(**hourly_for_hour: int) -> dict:
    """Two days of Open-Meteo shape. `h14=65` sets today's 14:00 rain chance."""
    times = [f"2026-12-0{day}T{hour:02d}:00" for day in (3, 4) for hour in range(24)]
    probs = [0] * 48
    codes = [3] * 48
    for key, value in hourly_for_hour.items():
        index = int(key[1:])
        probs[index] = value
        codes[index] = 61
    return {
        "daily": {"time": ["2026-12-03", "2026-12-04"],
                  "temperature_2m_max": [48.2, 52.4], "temperature_2m_min": [33.8, 40.1]},
        "hourly": {"time": times, "precipitation_probability": probs, "weather_code": codes},
    }


def export(tmp_path: Path, sample: dict, now: datetime = MORNING, **kwargs) -> Path:
    dest = tmp_path / "weather.json"
    export_weather(dest, **PLACE, now=now, fetch_json=lambda _url: sample, **kwargs)
    return dest


def test_summary_has_only_slow_values(tmp_path: Path):
    dest = export(tmp_path, forecast(h14=65))
    payload = json.loads(dest.read_text())
    assert payload["date"] == "2026-12-03"
    assert (payload["high"], payload["low"]) == (48, 34)
    assert payload["precip_at"] == "2026-12-03T14:00:00-05:00"
    # No current temperature or sky condition: they would refresh the panel all day.
    assert "temp" not in payload and "condition" not in payload
    assert read_weather_summary(dest, now=MORNING + timedelta(minutes=30)) == "H 48°/L 34° · Rain 2 PM"


def test_summary_without_rain_and_with_snow(tmp_path: Path):
    assert read_weather_summary(export(tmp_path, forecast()), now=MORNING) == "H 48°/L 34°"
    snow = forecast(h14=80)
    snow["hourly"]["weather_code"][14] = 73
    assert read_weather_summary(export(tmp_path, snow), now=MORNING) == "H 48°/L 34° · Snow 2 PM"


def test_rain_in_progress_reads_now_and_does_not_change_each_hour(tmp_path: Path):
    wet = forecast(h14=70, h15=70, h16=70)
    at_1420 = MORNING.replace(hour=14, minute=20)
    at_1520 = MORNING.replace(hour=15, minute=20)
    first = read_weather_summary(export(tmp_path, wet, now=at_1420), now=at_1420 + timedelta(minutes=5))
    second = read_weather_summary(export(tmp_path, wet, now=at_1520), now=at_1520 + timedelta(minutes=5))
    assert first == second == "H 48°/L 34° · Rain now"


def test_reader_drops_a_window_that_ended_after_the_export(tmp_path: Path):
    dest = export(tmp_path, forecast(h9=90))
    assert read_weather_summary(dest, now=MORNING) == "H 48°/L 34° · Rain 9 AM"
    assert read_weather_summary(dest, now=MORNING.replace(hour=9, minute=10)) == "H 48°/L 34° · Rain now"
    assert read_weather_summary(dest, now=MORNING.replace(hour=10, minute=5)) == "H 48°/L 34°"


def test_evening_export_describes_tomorrow(tmp_path: Path):
    evening = MORNING.replace(hour=18, minute=5)
    dest = export(tmp_path, forecast(h38=60), now=evening)  # index 38 = tomorrow 14:00
    assert json.loads(dest.read_text())["date"] == "2026-12-04"
    assert read_weather_summary(dest, now=evening) == "Tomorrow H 52°/L 40° · Rain 2 PM"
    # After midnight the same forecast is for today, so the label goes.
    after_midnight = evening.replace(hour=20) + timedelta(hours=4, minutes=30)
    assert read_weather_summary(dest, now=after_midnight, max_age_hours=12) == "H 52°/L 40° · Rain 2 PM"


def test_stale_missing_invalid_and_past_day_files_give_no_summary(tmp_path: Path):
    dest = export(tmp_path, forecast())
    assert read_weather_summary(dest, now=MORNING + timedelta(hours=4)) is None
    assert read_weather_summary(dest, now=MORNING + timedelta(days=1), max_age_hours=48) is None
    assert read_weather_summary(tmp_path / "absent.json", now=MORNING) is None
    assert read_weather_summary(None, now=MORNING) is None
    dest.write_text("not json")
    assert read_weather_summary(dest, now=MORNING) is None
    dest.write_text(json.dumps({"checked_at": MORNING.isoformat(), "high": 48}))
    assert read_weather_summary(dest, now=MORNING) is None


def test_request_sends_coarse_coordinates_only(tmp_path: Path):
    urls = []
    export_weather(tmp_path / "weather.json", **PLACE, now=MORNING,
                   fetch_json=lambda url: urls.append(url) or forecast())
    query = parse_qs(urlparse(urls[0]).query)
    assert query["latitude"] == ["40.76"] and query["longitude"] == ["-73.99"]
    assert "current" not in query


@pytest.mark.parametrize("sample", [
    {}, [], {"daily": []}, {"daily": {"time": ["2026-12-03"]}},
    {"daily": {"time": ["2026-12-01"], "temperature_2m_max": [1], "temperature_2m_min": [0]}},
    {"daily": {"time": ["2026-12-03"], "temperature_2m_max": [None], "temperature_2m_min": [0]}},
])
def test_invalid_forecast_keeps_previous_file(tmp_path: Path, sample):
    dest = tmp_path / "weather.json"
    dest.write_text("last good")
    with pytest.raises(ValueError, match="Incomplete"):
        export_weather(dest, **PLACE, now=MORNING, fetch_json=lambda _url: sample)
    assert dest.read_text() == "last good"
    assert list(tmp_path.iterdir()) == [dest]


def test_cli_failure_is_nonzero_and_clean(monkeypatch, tmp_path: Path):
    args = ["weather-export", "--destination", str(tmp_path / "weather.json"),
            "--latitude", "40.758", "--longitude", "-73.9855"]
    # The CLI uses the real clock, so this forecast covers the real today and tomorrow.
    today = datetime.now(NY).date()
    live = {"daily": {"time": [today.isoformat(), (today + timedelta(days=1)).isoformat()],
                      "temperature_2m_max": [48, 52], "temperature_2m_min": [34, 40]}}
    monkeypatch.setattr(weather, "_default_fetch", lambda _url: live)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert {"date", "high", "low"} <= json.loads(result.stdout).keys()

    def truncated(_url):
        raise IncompleteRead(b"")

    monkeypatch.setattr(weather, "_default_fetch", truncated)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert "previous source retained" in result.output


def test_manifest_weather_key_is_watched_and_reaches_the_provider(tmp_path: Path):
    entry = ProviderEntry.from_dict({
        "type": "calendar", "path": str(tmp_path / "calendar.json"),
        "weather": str(tmp_path / "weather.json"), "slot": 0,
    })
    assert tmp_path / "weather.json" in entry.source_paths()
    provider = build_providers(FeedManifest([entry]))[0].provider
    assert isinstance(provider, CalendarProvider)
    assert provider.weather == tmp_path / "weather.json"
    without = build_providers(FeedManifest([ProviderEntry.from_dict({"type": "calendar"})]))[0]
    assert without.weather is None


def test_render_calendar_accepts_optional_weather_strip():
    today = date(2026, 12, 3)
    items = [CalendarItem(time="3:30pm", label="Soccer", who="kid1")]
    base = render_calendar(items, [], today=today)
    with_weather = render_calendar(items, [], today=today, weather_summary="H 48°/L 34° · Rain 2 PM")
    assert with_weather.size == (800, 480)
    assert with_weather.mode == "1"
    assert with_weather.tobytes() != base.tobytes()
    # No summary means no pixel change: a missing or stale file cannot alter the card.
    assert render_calendar(items, [], today=today, weather_summary=None).tobytes() == base.tobytes()

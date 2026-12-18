"""Read-only Google Calendar acquisition into a local display source."""

import json
import subprocess
from http.client import HTTPException
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

import typer

from reterminal.cli._typer_app import app
from reterminal.family.calendar_export import CalendarSelectionError, export_calendar
from reterminal.family.weather import export_weather


@app.command("calendar-export")
def calendar_export(
    destination: Path = typer.Option(..., "--destination", help="Local JSON source to replace atomically"),
    config_dir: Path = typer.Option(..., "--config-dir", help="Explicit gws account configuration directory"),
    calendar: str = typer.Option("Family", help="Exact calendar name or calendar ID"),
    days: int = typer.Option(21, min=1, max=366, help="Calendar days including all of today"),
    timezone: str = typer.Option("America/New_York", help="Display timezone"),
    gws: str = typer.Option("gws", help="Installed gws executable"),
):
    """Read a complete calendar window; retain the previous file on upstream failure."""
    try:
        payload = export_calendar(destination, config_dir=config_dir, calendar=calendar,
                                  days=days, timezone=timezone, gws=gws)
    except CalendarSelectionError as exc:
        # Configuration only, no calendar content: log it so the cause is visible.
        typer.echo(f"Calendar export failed: {exc}; previous source retained.", err=True)
        raise typer.Exit(1) from exc
    except (OSError, ValueError, TypeError, ZoneInfoNotFoundError, subprocess.SubprocessError) as exc:
        # Do not dump subprocess stdout/stderr; these can include private source data.
        typer.echo(f"Calendar export failed ({type(exc).__name__}); previous source retained.", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps({"destination": str(destination.expanduser()),
                          "checked_at": payload["checked_at"], "events": len(payload["events"])}))


@app.command("weather-export")
def weather_export(
    destination: Path = typer.Option(..., "--destination", help="Local JSON weather file to replace atomically"),
    latitude: float = typer.Option(..., "--latitude", help="Location latitude (-90..90)"),
    longitude: float = typer.Option(..., "--longitude", help="Location longitude (-180..180)"),
    timezone: str = typer.Option("America/New_York", help="IANA timezone"),
    units: str = typer.Option("fahrenheit", help="Temperature unit: fahrenheit or celsius"),
):
    """Fetch the keyless Open-Meteo high/low and rain window for the Now card."""
    try:
        payload = export_weather(
            destination,
            latitude=latitude,
            longitude=longitude,
            timezone=timezone,
            units=units,
        )
    except (OSError, ValueError, TypeError, HTTPException, ZoneInfoNotFoundError) as exc:
        typer.echo(f"Weather export failed ({type(exc).__name__}); previous source retained.", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps({
        "destination": str(destination.expanduser()),
        "checked_at": payload["checked_at"],
        "date": payload["date"],
        "high": payload["high"],
        "low": payload["low"],
    }))

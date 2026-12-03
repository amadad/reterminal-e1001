"""Export only the school fields approved for the household display."""

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import typer

from reterminal.cli._typer_app import app
from reterminal.family.grades import export_grades
from reterminal.family.school_summary import school_summary


@app.command("grades-export")
def grades_export(source: Path = typer.Option(...), destination: Path = typer.Option(...)):
    """Write a private quarter summary from a student's existing dated snapshots."""
    try:
        report = export_grades(source.expanduser(), destination.expanduser())
    except (ValueError, OSError) as exc:
        typer.echo("Grades export failed; previous projection retained.", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Checked {report.checked_on} · {len(report.courses)} courses")


@app.command("school-summary")
def school_summary_command(
    grades: Path | None = typer.Option(None),
    archive: Path | None = typer.Option(None),
    timezone: str = typer.Option("America/New_York"),
):
    """Read posted and in-progress marks, upcoming assignments, scores and Classroom flags as JSON."""
    zone = ZoneInfo(timezone)
    result = school_summary(grades, archive, datetime.now(zone).date(), zone)
    typer.echo(json.dumps(result, ensure_ascii=False))

"""Source-labelled school records shared by the CLI and Madad's local MCP adapter."""

from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from reterminal.family.grades import GRADE_MAX_AGE_DAYS, read_grades
from reterminal.family.schoolwork import read_schoolwork


def source(name: str, checked: date | None, today: date, expires: date | None = None) -> dict:
    result = {"source": name, "checked_on": checked.isoformat() if checked else None}
    if checked is None or checked > today:
        return {**result, "status": "unavailable"}
    until = expires or checked + timedelta(days=GRADE_MAX_AGE_DAYS)
    return {
        **result,
        "status": "current" if today <= until else "stale",
        "fresh_through": until.isoformat(),
    }


def school_summary(grades: Path | None, archive: Path | None, today: date, zone: ZoneInfo) -> dict:
    marks = {**source("Infinite Campus · quarter grades", None, today), "courses": []}
    if grades:
        try:
            report = read_grades(grades, last_good=True)
        except (OSError, ValueError):
            report = None
        if report and report.checked_on <= today:
            marks = {
                **source(marks["source"], report.checked_on, today, report.fresh_through),
                "current_quarter": report.term,
                "previous_quarter": report.previous_term,
                "courses": [asdict(c) for c in report.courses],
            }
    work = (
        read_schoolwork(archive, today=today, timezone=zone)
        if archive and archive.is_dir()
        else None
    )
    campus = source("Infinite Campus · assignments", work.campus_date if work else None, today)
    classroom = source(
        "Google Classroom · submission flags", work.classroom_date if work else None, today
    )
    return {
        "as_of": today.isoformat(),
        "grades": marks,
        "assignments": {
            **campus,
            "upcoming": [asdict(r) for r in work.due] if work else [],
            "recent_scores": [asdict(r) for r in work.assessments] if work else [],
        },
        "classroom": {
            **classroom,
            "flagged_missing": [asdict(r) for r in work.classroom_flags] if work else [],
        },
    }

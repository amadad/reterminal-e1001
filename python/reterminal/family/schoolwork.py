"""Dated, display-safe schoolwork from the household's two school exports."""

import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from reterminal.family.grades import GRADE_MAX_AGE_DAYS

ASSESSMENT = re.compile(r"\b(?:quiz(?:zes)?|tests?|exams?|midterms?)\b", re.I)
PREPARATION = re.compile(r"\b(?:review|practice|study guide|corrections?|retake form)\b", re.I)


@dataclass(frozen=True)
class WorkItem:
    title: str
    course: str
    detail: str
    due_on: str | None = None


@dataclass(frozen=True)
class Schoolwork:
    campus_date: date | None
    classroom_date: date | None
    due: tuple[WorkItem, ...]
    assessments: tuple[WorkItem, ...]
    classroom_flags: tuple[WorkItem, ...]


def _snapshot(directory: Path, kind: str, today: date, expected: type):
    candidates = []
    for path in directory.glob(f"*-{kind}-????-??-??.json"):
        try:
            stamp = date.fromisoformat(path.stem[-10:])
        except ValueError:
            continue
        if stamp <= today:
            candidates.append((stamp, path))
    for stamp, path in sorted(candidates, reverse=True):
        try:
            data = json.loads(path.read_text())
            if isinstance(data, expected):
                return stamp, data
        except (ValueError, OSError):
            continue
    return None, None


def read_schoolwork(directory: Path, *, today: date, timezone: ZoneInfo) -> Schoolwork:
    campus_date, records = _snapshot(directory, "infinite-campus-assignments", today, list)
    classroom_date, classroom = _snapshot(directory, "google-classroom", today, dict)
    due = []
    scores = []
    flags = []
    if campus_date and today - campus_date <= timedelta(days=GRADE_MAX_AGE_DAYS):
        for row in records:
            if not isinstance(row, dict) or row.get("dropped") or row.get("active") is False:
                continue
            title, course = row.get("assignmentName"), row.get("courseName")
            if not isinstance(title, str) or not isinstance(course, str) or not title.strip():
                continue
            try:
                raw_due = row["dueDate"]
                due_at = datetime.fromisoformat(raw_due.replace("Z", "+00:00"))
                day = due_at.astimezone(timezone).date() if due_at.tzinfo else due_at.date()
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            score = row.get("scorePoints")
            if (today <= day <= today + timedelta(days=7) and score is None
                    and row.get("score") in (None, "") and not row.get("turnedIn")):
                due.append((day, WorkItem(title, course, day.strftime("%a %-d"), day.isoformat())))
            if (today - timedelta(days=21) <= day <= today
                    and (row.get("hasQuiz") or ASSESSMENT.search(title))
                    and not PREPARATION.search(title) and not row.get("notGraded")):
                try:
                    points, total = float(score), float(row["totalPoints"])
                except (ValueError, TypeError, KeyError):
                    continue
                if math.isfinite(points) and math.isfinite(total) and total > 0:
                    scores.append((day, WorkItem(title, course, f"{points:g}/{total:g}", day.isoformat())))
    if classroom_date and today - classroom_date <= timedelta(days=GRADE_MAX_AGE_DAYS):
        queues = classroom.get("queues")
        missing = queues.get("missing") if isinstance(queues, dict) else None
        if isinstance(missing, list):
            for row in missing:
                if isinstance(row, dict) and isinstance(row.get("title"), str) and row["title"].strip():
                    flags.append(WorkItem(row["title"], str(row.get("className") or ""), ""))
        else:
            classroom_date = None
    due.sort(key=lambda pair: pair[0])
    scores.sort(key=lambda pair: pair[0], reverse=True)
    return Schoolwork(campus_date, classroom_date, tuple(item for _, item in due),
                      tuple(item for _, item in scores), tuple(flags))

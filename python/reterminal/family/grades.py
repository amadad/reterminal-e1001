"""Display-safe projection of dated Infinite Campus grade snapshots."""

import json
import math
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path

from reterminal.family.local_source import write_private_json

SNAPSHOT = re.compile(r".+-infinite-campus-grades-(\d{4}-\d{2}-\d{2})\.json$")
# The school fetch runs Sunday and Wednesday. Allow the four-day gap plus a day.
GRADE_MAX_AGE_DAYS = 5


@dataclass(frozen=True)
class CourseMark:
    course: str
    mark: str | None
    previous_mark: str | None = None


@dataclass(frozen=True)
class GradeReport:
    checked_on: date
    term: str
    ends_on: date
    courses: tuple[CourseMark, ...]
    previous_term: str | None = None

    @property
    def fresh_through(self) -> date:
        return min(self.ends_on, self.checked_on + timedelta(days=GRADE_MAX_AGE_DAYS))


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing grade report label")
    return " ".join(value.split())


def _objects(value: object) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("Invalid grade report records")
    return value


def _date(value: object) -> date:
    return date.fromisoformat(_text(value))


def _quarter_mark(course: dict, *, posted_only: bool = False) -> str | None:
    raw_tasks = course.get("gradingTasks")
    tasks = [
        task
        for task in _objects([] if raw_tasks is None else raw_tasks)
        if task.get("taskName") == "Quarter Grade"
    ]
    if len(tasks) > 1:
        raise ValueError("Ambiguous quarter grade")
    if tasks:
        for field in (("score",) if posted_only else ("score", "progressScore", "progressPercent")):
            value = tasks[0].get(field)
            if value is None or value == "":
                continue
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                raise ValueError("Invalid quarter mark")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("Invalid numeric mark")
            mark = _text(str(value))
            return mark.rstrip("%") + "%" if field == "progressPercent" else mark
    return None


def _project(data: object, checked: date) -> GradeReport:
    terms = [
        (enrollment, term)
        for enrollment in _objects(data)
        for term in _objects(enrollment.get("terms"))
        if _date(term.get("startDate")) <= checked <= _date(term.get("endDate"))
    ]
    if len(terms) != 1:
        raise ValueError("Snapshot must identify one quarter containing the check date")
    enrollment, term = terms[0]
    previous_terms = [
        t for t in enrollment["terms"]
        if _date(t.get("endDate")) < _date(term.get("startDate"))
        and t.get("termScheduleID") == term.get("termScheduleID")
    ]
    previous = max(previous_terms, key=lambda t: _date(t["endDate"]), default=None)
    prior_courses = _objects(previous["courses"]) if previous else []

    def previous_mark(course: dict) -> str | None:
        for key in ("sectionID", "courseID", "courseName"):
            value = course.get(key)
            if value is None:
                continue
            matches = [c for c in prior_courses if c.get(key) == value]
            if len(matches) == 1:
                return _quarter_mark(matches[0], posted_only=True)
            if matches or (key == "courseID" and any(c.get(key) is not None for c in prior_courses)):
                return None
        return None

    courses = tuple(
        CourseMark(_text(c.get("courseName")), _quarter_mark(c), previous_mark(c))
        for c in _objects(term.get("courses"))
    )
    if not courses:
        raise ValueError("Quarter contains no course records")
    return GradeReport(checked, _text(term.get("termName")), _date(term.get("endDate")), courses,
                       _text(previous["termName"]) if previous else None)


def read_grades(path: Path, *, last_good: bool = False) -> GradeReport:
    """Read a student's archive, dated snapshot, or display-safe projection."""
    if path.is_dir():
        snapshots = sorted(
            (
                (match[1], file)
                for file in path.glob("*-infinite-campus-grades-*.json")
                if (match := SNAPSHOT.fullmatch(file.name))
            ),
            reverse=True,
        )
        for index, (stamp, file) in enumerate(snapshots):
            if index + 1 < len(snapshots) and stamp == snapshots[index + 1][0]:
                raise ValueError("Multiple grades snapshots for the same date")
            try:
                return read_grades(file)
            except (OSError, ValueError):
                if not last_good:
                    raise
        raise ValueError("No valid dated grades snapshot available")
    data = json.loads(path.read_text(encoding="utf-8"))
    match = SNAPSHOT.fullmatch(path.name)
    if match:
        return _project(data, _date(match[1]))
    if not isinstance(data, dict):
        raise ValueError("Invalid grades projection")
    checked, ends = _date(data.get("checked_on")), _date(data.get("ends_on"))
    courses = []
    for course in _objects(data.get("courses")):
        if "mark" not in course:
            raise ValueError("Missing quarter mark field")
        mark = course["mark"]
        prior = course.get("previous_mark")
        courses.append(
            CourseMark(_text(course.get("course")), None if mark is None else _text(mark),
                       None if prior is None else _text(prior))
        )
    if not courses or ends < checked:
        raise ValueError("Incomplete grades projection")
    previous_term = data.get("previous_term")
    return GradeReport(checked, _text(data.get("term")), ends, tuple(courses),
                       _text(previous_term) if previous_term is not None else None)


def export_grades(source: Path, destination: Path) -> GradeReport:
    if source.resolve() == destination.resolve() or SNAPSHOT.fullmatch(destination.name):
        raise ValueError("Destination must be a separate display projection")
    report = read_grades(source)
    write_private_json(
        destination,
        {
            **asdict(report),
            "checked_on": report.checked_on.isoformat(),
            "ends_on": report.ends_on.isoformat(),
        },
    )
    return report

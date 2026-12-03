"""Resolve a configured student and ask the existing school-data reader for its projection."""

import json
import os
import shutil
import subprocess
from pathlib import Path

from typing_extensions import TypedDict


class SchoolResult(TypedDict):
    student: str
    as_of: str
    grades: dict[str, object]
    assignments: dict[str, object]
    classroom: dict[str, object]


def get_school_summary(student: str = "") -> SchoolResult:
    """Read a configured student's quarter grades, next seven days of due work, recent test/quiz
    scores and Classroom missing flags. Each source has its own check date and freshness status.
    Reads local exports only. Omit the name when exactly one student is configured."""
    config_path = os.environ.get("MADAD_SCHOOL_CONFIG")
    if not config_path:
        raise ValueError("Set MADAD_SCHOOL_CONFIG to the private student source map.")
    config = Path(config_path).expanduser()
    students = json.loads(config.read_text())["students"]
    matches = [
        name
        for name in students
        if not student.strip() or name.casefold() == student.strip().casefold()
    ]
    if len(matches) != 1:
        raise ValueError("Specify one configured student by name.")
    name = matches[0]
    entry = students[name]
    reader = os.environ.get("MADAD_SCHOOL_READER") or shutil.which("reterminal")
    if not reader:
        raise ValueError("Configure MADAD_SCHOOL_READER to use the installed reterminal CLI.")
    command = [reader, "school-summary", "--timezone", entry.get("timezone", "America/New_York")]
    for key in ("grades", "archive"):
        if entry.get(key):
            command.extend(["--" + key, str(config.parent / Path(entry[key]).expanduser())])
    try:
        response = subprocess.run(command, capture_output=True, text=True, check=True, timeout=25)
        return {"student": name, **json.loads(response.stdout)}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError("The local school reader could not produce a summary.") from exc

"""Grades scene backed by the household's separate school fetch."""

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from reterminal.family.grades import read_grades
from reterminal.family.schoolwork import read_schoolwork
from reterminal.payloads import JSONValue
from reterminal.providers.manifest import register_provider
from reterminal.render.grades import render_grades
from reterminal.render.kitchen import render_notice
from reterminal.scenes import SceneSpec


class GradesProvider:
    name = "grades"

    def __init__(self, config: Mapping[str, JSONValue]):
        path, student = config.get("path"), config.get("student")
        if (
            not isinstance(path, str)
            or not path.strip()
            or not isinstance(student, str)
            or not student.strip()
        ):
            raise ValueError("grades requires a source path and student display name")
        self.path = Path(path).expanduser()
        self.student = student.strip()
        self.archive = Path(config["schoolwork"]).expanduser() if config.get("schoolwork") else None
        self.zone = ZoneInfo(config.get("timezone", "America/New_York"))

    def fetch(self) -> list[SceneSpec]:
        today = datetime.now(self.zone).date()
        schoolwork = read_schoolwork(self.archive, today=today, timezone=self.zone) if self.archive else None
        try:
            image = render_grades(
                read_grades(self.path, last_good=True), self.student, today=today, schoolwork=schoolwork
            )
        except (OSError, ValueError):
            image = render_notice("School", "Grades unavailable", "Check the latest school export.")
        return [
            SceneSpec(
                id="grades",
                kind="prerendered",
                title="Quarter grades",
                priority=95,
                prerendered=image,
            )
        ]


register_provider("grades", GradesProvider)

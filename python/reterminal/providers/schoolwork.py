from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from reterminal.family.schoolwork import read_schoolwork
from reterminal.payloads import JSONValue
from reterminal.providers.manifest import register_provider
from reterminal.render.kitchen import render_notice
from reterminal.render.schoolwork import render_schoolwork
from reterminal.scenes import SceneSpec


class SchoolworkProvider:
    name = "schoolwork"

    def __init__(self, config: Mapping[str, JSONValue]):
        path, tz = config.get("path"), config.get("timezone")
        if not isinstance(path, str) or not path or not isinstance(tz, str) or not tz:
            raise ValueError("schoolwork requires a student archive path and the school's timezone")
        self.directory = Path(path).expanduser()
        self.timezone = ZoneInfo(tz)

    def fetch(self) -> list[SceneSpec]:
        today = datetime.now(self.timezone).date()
        try:
            report = read_schoolwork(self.directory, today=today, timezone=self.timezone)
            image = render_schoolwork(report, today)
        except (OSError, ValueError):
            image = render_notice("Schoolwork", "Schoolwork unavailable", "Check the latest school archive.")
        return [SceneSpec(id="schoolwork", kind="prerendered", title="Schoolwork", priority=90,
                          prerendered=image)]


register_provider("schoolwork", SchoolworkProvider)

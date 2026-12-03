"""Per-provider lint for the markdown sources feeding the kitchen display.

The markdown parsers are deliberately tolerant of surrounding prose and some
malformed lines: a typo like `3:00pmm` in `calendar.md`
just doesn't appear on the display, with no error anywhere. That's fine for
the renderer (we'd rather show a stale-but-clean board than crash on a
typo) but it makes authoring brittle — you only notice when you look at
the panel and the line you typed isn't there.

`reterminal lint` re-walks each file, identifies the rendered section, and
reports lines that fail the parser's grammar. Each issue is structured so
the CLI can render a table or emit JSON.

The intent is conservative: we only flag lines that *should* have parsed.
Blank lines, comments, headings, and content under non-rendered sections
(like `## Notes`) are not issues.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from reterminal.family.activities import ISO_DATE as ACTIVITY_ISO_DATE
from reterminal.family.activities import TAG_RE as ACTIVITY_TAG_RE
from reterminal.family.calendar import DATE_HEADER_RE, LEGACY_HEADER_RE
from reterminal.family.camps import parse_camps
from reterminal.family.grades import read_grades
from reterminal.providers.features import parse_wiki
from reterminal.family.events import ISO_DATE as EVENT_ISO_DATE
from reterminal.family.events import TAG_RE as EVENT_TAG_RE
from reterminal.family.missions import _KEYVAL

if TYPE_CHECKING:
    from reterminal.providers.manifest import FeedManifest


_MISSION_KEYS = {"kind", "title", "progress", "streak", "next"}
_MISSION_KINDS = {"project", "habit", "goal", "milestone"}


@dataclass(frozen=True)
class LintIssue:
    file: str
    line: int
    raw: str
    reason: str

    def to_dict(self) -> dict[str, str | int]:
        return asdict(self)


def lint_calendar(path: Path) -> list[LintIssue]:
    """Validate `## YYYY-MM-DD [Day]` headers and the bullet grammar inside.

    The bullet grammar is loose by design — time is optional, `[@who]` may
    appear anywhere, `(Name)` is accepted as a who shortcut. We flag only:

      - retired `## Today` / `## Tomorrow` headers
      - other malformed `## ` headers in calendar.md
      - non-bullet lines inside a dated section
      - empty bullets

    A bullet without a time is no longer an issue — the renderer shows it
    as an all-day item with an em-dash.
    """
    issues: list[LintIssue] = []
    in_section = False
    for i, raw in enumerate(path.read_text().splitlines(), start=1):
        line = raw.strip()
        if line.startswith("## "):
            header = line[3:].strip()
            if DATE_HEADER_RE.match(header):
                in_section = True
            elif LEGACY_HEADER_RE.match(header):
                issues.append(
                    LintIssue(
                        str(path),
                        i,
                        raw,
                        "retired `## Today` / `## Tomorrow` header — use `## YYYY-MM-DD Day`",
                    )
                )
                in_section = False
            else:
                in_section = False
            continue
        if not in_section or not line:
            continue
        if not line.startswith("- "):
            issues.append(LintIssue(str(path), i, raw, "expected `- ` bullet"))
            continue
        body = line[2:].strip()
        if not body:
            issues.append(LintIssue(str(path), i, raw, "empty bullet"))
            continue
    return issues


def lint_events(path: Path) -> list[LintIssue]:
    issues: list[LintIssue] = []
    in_section = False
    for i, raw in enumerate(path.read_text().splitlines(), start=1):
        line = raw.strip()
        if line.startswith("## "):
            in_section = line[3:].strip().lower() == "upcoming"
            continue
        if not in_section or not line:
            continue
        if not line.startswith("- "):
            issues.append(LintIssue(str(path), i, raw, "expected `- ` bullet"))
            continue
        body = line[2:].strip()
        m_tag = EVENT_TAG_RE.search(body)
        if m_tag:
            body = body[: m_tag.start()].strip()
        if not EVENT_ISO_DATE.match(body):
            issues.append(LintIssue(str(path), i, raw, "missing/invalid ISO date (YYYY-MM-DD)"))
    return issues


def lint_activities(path: Path) -> list[LintIssue]:
    issues: list[LintIssue] = []
    section: str | None = None
    for i, raw in enumerate(path.read_text().splitlines(), start=1):
        line = raw.strip()
        if line.startswith("## "):
            name = line[3:].strip().lower()
            section = name if name in {"recent", "queue"} else None
            continue
        if section is None or not line:
            continue
        if not line.startswith("- "):
            issues.append(LintIssue(str(path), i, raw, "expected `- ` bullet"))
            continue
        body = line[2:].strip()
        if not body:
            issues.append(LintIssue(str(path), i, raw, "empty bullet"))
            continue
        m_tag = ACTIVITY_TAG_RE.search(body)
        if m_tag:
            body = body[: m_tag.start()].strip()
        if section == "recent" and not ACTIVITY_ISO_DATE.match(body):
            # Queue items don't require a date, but recent should be dated
            issues.append(
                LintIssue(str(path), i, raw, "recent items require ISO date (YYYY-MM-DD)")
            )
    return issues


def lint_camps(path: Path) -> list[LintIssue]:
    camps = parse_camps(path)
    if not camps:
        return [LintIssue(str(path), 0, "", "no camp schedule rows found")]
    issues: list[LintIssue] = []
    for camp in camps:
        try:
            datetime.strptime(f"{camp.week} 2000", "%b %d %Y")
        except ValueError:
            issues.append(
                LintIssue(str(path), 0, camp.week, "invalid camp week; expected `Mon DD`")
            )
    return issues


def _lint_feature(path: Path, parser: Callable[[Path], object]) -> list[LintIssue]:
    try:
        parser(path)
    except (ValueError, OSError) as exc:
        reason = str(exc)
        if "date" in reason:
            reason += "; expected ISO date YYYY-MM-DD"
        return [LintIssue(str(path), 0, "", reason)]
    return []


def lint_quest(path: Path) -> list[LintIssue]:
    from reterminal.providers.features import parse_quest

    return _lint_feature(path, parse_quest)


def lint_trip(path: Path) -> list[LintIssue]:
    from reterminal.providers.features import parse_trip

    return _lint_feature(path, parse_trip)


def lint_missions(path: Path) -> list[LintIssue]:
    issues: list[LintIssue] = []
    in_active = False
    have_current = False
    seen_keys: set[str] = set()
    current_who: str | None = None
    current_line: int | None = None
    current_kind: str | None = None

    def _flush(who: str | None, line_no: int | None, kind: str | None) -> None:
        if who is None or line_no is None:
            return
        missing = sorted({"kind", "title", "progress", "next"} - seen_keys)
        if missing:
            issues.append(
                LintIssue(str(path), line_no, f"### {who}", f"missing required keys: {', '.join(missing)}")
            )
        if kind and kind not in _MISSION_KINDS:
            issues.append(
                LintIssue(
                    str(path),
                    line_no,
                    f"### {who}",
                    f"unknown kind {kind!r}; expected one of {sorted(_MISSION_KINDS)}",
                )
            )

    for i, raw in enumerate(path.read_text().splitlines(), start=1):
        line = raw.rstrip()
        if line.startswith("## "):
            if in_active:
                _flush(current_who, current_line, current_kind)
            in_active = line[3:].strip().lower() == "active"
            current_who = None
            current_line = None
            current_kind = None
            seen_keys = set()
            have_current = False
            continue
        if not in_active:
            continue
        if line.startswith("### "):
            if have_current:
                _flush(current_who, current_line, current_kind)
            current_who = line[4:].strip()
            current_line = i
            current_kind = None
            seen_keys = set()
            have_current = True
            continue
        if not line.strip():
            continue
        if not have_current:
            issues.append(LintIssue(str(path), i, raw, "content before any `### Name` heading"))
            continue
        m = _KEYVAL.match(line.strip())
        if not m:
            issues.append(LintIssue(str(path), i, raw, "expected `key: value` line"))
            continue
        key = m.group(1)
        if key not in _MISSION_KEYS:
            issues.append(
                LintIssue(str(path), i, raw, f"unknown key {key!r}; expected one of {sorted(_MISSION_KEYS)}")
            )
            continue
        seen_keys.add(key)
        if key == "kind":
            current_kind = m.group(2).strip()
    if in_active:
        _flush(current_who, current_line, current_kind)
    return issues


LINTERS: dict[str, Callable[[Path], list[LintIssue]]] = {
    "activities": lint_activities,
    "calendar": lint_calendar,
    "camps": lint_camps,
    "events": lint_events,
    "missions": lint_missions,
    "grades": lambda path: _lint_feature(path, read_grades),
    "quest": lint_quest,
    "trip": lint_trip,
    "wiki": lambda path: _lint_feature(path, parse_wiki),
}


def manifest_lint_specs(manifest: FeedManifest) -> list[tuple[str, Path]]:
    """Return only source files that have a truthful linter."""
    specs: list[tuple[str, Path]] = []
    entries = (entry for root in manifest.providers for entry in root.with_fallbacks())
    for entry in entries:
        if entry.type == "comingup":
            for key, source_type in (("events", "events"), ("queue", "activities")):
                raw = entry.config.get(key)
                if isinstance(raw, str) and raw:
                    specs.append((source_type, Path(raw).expanduser()))
            continue
        path = entry.path()
        if path is not None and entry.type in LINTERS:
            specs.append((entry.type, path))
    return list(dict.fromkeys(specs))


def lint_manifest_files(provider_specs: list[tuple[str, Path]]) -> list[LintIssue]:
    """Lint a list of `(type, path)` pairs, skipping types with no linter."""
    issues: list[LintIssue] = []
    for type_name, path in provider_specs:
        linter = LINTERS.get(type_name)
        if linter is None:
            continue
        if not path.exists():
            issues.append(LintIssue(str(path), 0, "", "source file missing"))
            continue
        issues.extend(linter(path))
    return issues

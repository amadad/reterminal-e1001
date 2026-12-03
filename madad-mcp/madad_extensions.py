"""SEP-2133 MCP extensions for madad-mcp: Skills, Events, and MCP Apps."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.server.apps import APP_MIME_TYPE, Apps
from mcp.server.context import ServerRequestContext
from mcp.server.extension import Extension, MethodBinding, ResourceBinding
from mcp.server.mcpserver.resources import FunctionResource, TextResource
from mcp.shared.exceptions import MCPError
from mcp.types import ErrorData, INVALID_PARAMS, RequestParams, ToolAnnotations
from pydantic import Field

SKILLS_EXTENSION_ID = "io.modelcontextprotocol/skills"
EVENTS_EXTENSION_ID = "io.modelcontextprotocol/events"

_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)
_CSP_META = (
    '<meta http-equiv="Content-Security-Policy" '
    "content=\"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline';\">"
)


class SkillsListParams(RequestParams):
    cursor: str | None = None


class SkillsGetParams(RequestParams):
    uri: str


class EventsListParams(RequestParams):
    cursor: str | None = None


class EventsPollParams(RequestParams):
    cursor: str | None = None
    types: list[str] | None = None
    limit: int | None = Field(default=None, ge=1, le=100)


def _parse_frontmatter(raw: str) -> dict[str, str]:
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        raise ValueError("SKILL.md must begin with YAML frontmatter.")
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        val = value.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        meta[key.strip()] = val
    if not meta.get("name") or not meta.get("description"):
        raise ValueError("SKILL.md frontmatter requires name and description.")
    return meta


class SkillsExtension(Extension):
    """Serves versioned Agent Skills over SEP-2640 (`io.modelcontextprotocol/skills`)."""

    identifier = SKILLS_EXTENSION_ID

    def __init__(self, root: Path, *, ttl_ms: int = 300_000, cache_scope: str = "private") -> None:
        self._root = root
        self._ttl_ms = ttl_ms
        self._cache_scope = cache_scope
        self._skills: dict[str, dict[str, Any]] = {}
        self._resources: list[ResourceBinding] = []
        self._load()

    def _load(self) -> None:
        if not self._root.is_dir():
            return
        for skill_dir in sorted(self._root.iterdir()):
            if not skill_dir.is_dir() or skill_dir.is_symlink():
                continue
            skill_md = skill_dir / "SKILL.md"
            if not skill_md.is_file() or skill_md.is_symlink():
                continue
            slug = skill_dir.name
            raw_text = skill_md.read_text(encoding="utf-8")
            frontmatter = _parse_frontmatter(raw_text)
            entries: list[dict[str, Any]] = []
            for file_path in sorted(skill_dir.rglob("*")):
                if not file_path.is_file() or file_path.is_symlink():
                    continue
                rel = file_path.relative_to(skill_dir).as_posix()
                data = file_path.read_bytes()
                uri = f"skill://{slug}/{rel}"
                digest = "sha256:" + hashlib.sha256(data).hexdigest()
                entries.append({"uri": uri, "digest": digest, "size": len(data)})
                mime = "text/markdown" if file_path.suffix.lower() == ".md" else "text/plain"
                self._resources.append(
                    ResourceBinding(
                        resource=TextResource(
                            uri=uri,
                            name=f"{slug}/{rel}",
                            title=frontmatter["name"] if rel == "SKILL.md" else rel,
                            description=frontmatter["description"] if rel == "SKILL.md" else f"Reference for {slug}",
                            mime_type=mime,
                            text=data.decode("utf-8"),
                        )
                    )
                )
            uri = f"skill://{slug}/SKILL.md"
            self._skills[uri] = {
                "uri": uri,
                "frontmatter": frontmatter,
                "resources": entries,
            }

    def settings(self) -> dict[str, Any]:
        return {"directoryRead": False}

    def resources(self) -> list[ResourceBinding]:
        return list(self._resources)

    def methods(self) -> list[MethodBinding]:
        return [
            MethodBinding("skills/list", SkillsListParams, self._list_skills),
            MethodBinding("skills/get", SkillsGetParams, self._get_skill),
        ]

    async def _list_skills(self, _ctx: ServerRequestContext[Any, Any], _params: SkillsListParams) -> dict[str, Any]:
        return {
            "ttlMs": self._ttl_ms,
            "cacheScope": self._cache_scope,
            "skills": list(self._skills.values()),
        }

    async def _get_skill(self, _ctx: ServerRequestContext[Any, Any], params: SkillsGetParams) -> dict[str, Any]:
        skill = self._skills.get(params.uri)
        if skill is None:
            raise MCPError(ErrorData(code=INVALID_PARAMS, message=f"Unknown skill URI: {params.uri}"))
        return {
            "ttlMs": self._ttl_ms,
            "cacheScope": self._cache_scope,
            "skill": skill,
        }


def _digest(parts: list[str], size: int = 16) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:size]


def _parse_cursor(cursor: str | None) -> dict[str, str]:
    if not cursor:
        return {}
    if not cursor.startswith("v1|"):
        return {"s": cursor}
    out: dict[str, str] = {}
    for token in cursor.split("|")[1:]:
        k, sep, v = token.partition("=")
        if sep and k:
            out[k] = v
    return out


def _format_cursor(parts: dict[str, str]) -> str:
    ordered = "|".join(f"{k}={parts[k]}" for k in sorted(parts) if parts[k])
    return f"v1|{ordered}" if ordered else "v1|"


def _map_school_rows(rows: Any) -> list[dict[str, str]]:
    if not isinstance(rows, list):
        return []
    mapped: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        entry: dict[str, str] = {"title": title, "course": str(row.get("course") or "").strip()}
        due_on = str(row.get("due_on") or "").strip()
        if due_on:
            entry["dueOn"] = due_on
        mapped.append(entry)
    return mapped


class EventsExtension(Extension):
    """Cursor-based MCP Events (`io.modelcontextprotocol/events`) for proactive polling."""

    identifier = EVENTS_EXTENSION_ID

    _EVENT_TYPES = (
        {
            "type": "school.missing_changed",
            "description": "Emitted when local school exports show missing Classroom items or upcoming assignments.",
            "defaultPollMs": 21_600_000,
        },
        {
            "type": "family.calendar_updated",
            "description": "Emitted when the local family calendar export changes.",
            "defaultPollMs": 3_600_000,
        },
        {
            "type": "display.health_changed",
            "description": "Emitted when the kitchen display publisher reports delivery failures, staleness, errors, or low battery.",
            "defaultPollMs": 1_800_000,
        },
    )

    def __init__(
        self,
        *,
        get_school_summary: Callable[[], dict[str, Any]],
        get_display_status: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._get_school_summary = get_school_summary
        self._get_display_status = get_display_status

    def settings(self) -> dict[str, Any]:
        return {"poll": True}

    def methods(self) -> list[MethodBinding]:
        return [
            MethodBinding("events/list", EventsListParams, self._list_events),
            MethodBinding("events/poll", EventsPollParams, self._poll_events),
        ]

    async def _list_events(self, _ctx: ServerRequestContext[Any, Any], _params: EventsListParams) -> dict[str, Any]:
        return {"events": list(self._EVENT_TYPES)}

    async def _poll_events(self, _ctx: ServerRequestContext[Any, Any], params: EventsPollParams) -> dict[str, Any]:
        wanted = set(params.types) if params.types else {e["type"] for e in self._EVENT_TYPES}
        known = {e["type"] for e in self._EVENT_TYPES}
        unknown = wanted - known
        if unknown:
            raise MCPError(ErrorData(code=INVALID_PARAMS, message=f"Unknown event type(s): {sorted(unknown)}"))

        state = _parse_cursor(params.cursor)
        events: list[dict[str, Any]] = []
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        if "school.missing_changed" in wanted:
            school_event, school_hash = self._check_school(state.get("s"), now_iso)
            if school_hash:
                state["s"] = school_hash
            if school_event is not None:
                events.append(school_event)

        if "family.calendar_updated" in wanted:
            cal_event, cal_hash = self._check_calendar(state.get("c"), now_iso)
            if cal_hash:
                state["c"] = cal_hash
            if cal_event is not None:
                events.append(cal_event)

        if "display.health_changed" in wanted:
            disp_event, disp_hash = self._check_display(state.get("d"), now_iso)
            if disp_hash:
                state["d"] = disp_hash
            if disp_event is not None:
                events.append(disp_event)

        limit = params.limit or 50
        truncated = len(events) > limit
        events = events[:limit]
        next_poll_ms = 21_600_000 if wanted == {"school.missing_changed"} else 3_600_000
        return {
            "events": events,
            "cursor": _format_cursor(state),
            "nextPollMs": next_poll_ms,
            "truncated": truncated,
        }

    def _check_school(self, prev_hash: str | None, now_iso: str) -> tuple[dict[str, Any] | None, str | None]:
        try:
            summary = self._get_school_summary()
        except ValueError:
            return None, prev_hash
        student = str(summary.get("student") or "Student").strip() or "Student"
        classroom = summary.get("classroom") if isinstance(summary.get("classroom"), dict) else {}
        assignments = summary.get("assignments") if isinstance(summary.get("assignments"), dict) else {}
        checked_on = str(
            classroom.get("checked_on") or assignments.get("checked_on") or summary.get("as_of") or ""
        ).strip()
        missing = _map_school_rows(classroom.get("flagged_missing"))
        upcoming = _map_school_rows(assignments.get("upcoming"))
        current = _digest(
            [
                student,
                checked_on,
                *[f"{m['course']}:{m['title']}" for m in missing],
                *[f"{u['course']}:{u['title']}:{u.get('dueOn', '')}" for u in upcoming],
            ]
        )
        if current == prev_hash or (not missing and not upcoming):
            return None, current
        return (
            {
                "eventId": f"school:{student.lower()}:{current}",
                "type": "school.missing_changed",
                "occurredAt": now_iso,
                "data": {
                    "student": student,
                    "checkedOn": checked_on,
                    "missing": missing,
                    "upcoming": upcoming,
                },
            },
            current,
        )

    def _check_calendar(self, prev_hash: str | None, now_iso: str) -> tuple[dict[str, Any] | None, str | None]:
        raw_path = os.environ.get("FAMILY_CALENDAR")
        if not raw_path:
            return None, prev_hash
        cal_path = Path(raw_path).expanduser()
        if not cal_path.is_file():
            return None, prev_hash
        try:
            data = json.loads(cal_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None, prev_hash
        checked_at = str(data.get("checked_at") or "")
        start_date = str(data.get("start_date") or "")
        end_date = str(data.get("end_date") or "")
        count = len(data.get("events") or [])
        current = _digest([checked_at, start_date, end_date, str(count)])
        if prev_hash is None or current == prev_hash:
            return None, current
        return (
            {
                "eventId": f"calendar:{current}",
                "type": "family.calendar_updated",
                "occurredAt": now_iso,
                "data": {
                    "checkedAt": checked_at,
                    "startDate": start_date,
                    "endDate": end_date,
                    "eventCount": count,
                },
            },
            current,
        )

    def _check_display(self, prev_hash: str | None, now_iso: str) -> tuple[dict[str, Any] | None, str | None]:
        if self._get_display_status is None:
            return None, prev_hash
        health = self._get_display_status()
        status = str(health.get("status") or "unknown")
        delivery = str(health.get("delivery_status") or "")
        errors = [str(e) for e in (health.get("errors") or [])]
        warnings = [str(w) for w in (health.get("warnings") or [])]
        current = _digest([status, delivery, *errors, *warnings])
        if current == prev_hash or (prev_hash is None and status == "ok"):
            return None, current
        return (
            {
                "eventId": f"display:{status}:{current}",
                "type": "display.health_changed",
                "occurredAt": now_iso,
                "data": {
                    "status": status,
                    "deliveryStatus": delivery or None,
                    "batteryMv": health.get("battery_mv"),
                    "errors": errors,
                    "warnings": warnings,
                },
            },
            current,
        )


_APP_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 14px;
  font: 14px/1.45 -apple-system, BlinkMacSystemFont, "SF Pro Text", system-ui, sans-serif;
  background: var(--bg, #fcf9f6); color: var(--ink, #2c2430);
}
@media (prefers-color-scheme: dark) {
  body { background: var(--bg, #151319); color: var(--ink, #f6efe7); }
}
.head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; margin-bottom: 10px; }
h1 { font-size: 16px; margin: 0; font-weight: 600; }
.meta { font-size: 12px; color: var(--muted, #655968); }
.tabs { display: flex; gap: 6px; margin: 0 0 10px; flex-wrap: wrap; }
button.tab {
  border: 1px solid var(--border, #e6dce1); background: var(--surface, #fffcf8);
  color: inherit; border-radius: 999px; padding: 5px 11px; font: 600 12px/1 inherit; cursor: pointer;
}
button.tab[aria-selected="true"] { background: var(--accent, #69457d); color: var(--on-accent, #fffbfb); border-color: transparent; }
.card {
  background: var(--surface, #fffcf8); border: 1px solid var(--border, #e6dce1);
  border-radius: 12px; padding: 10px 12px; margin-bottom: 8px;
}
.row { display: flex; justify-content: space-between; gap: 8px; padding: 6px 0; border-top: 1px solid var(--border, #e6dce1); }
.row:first-child { border-top: 0; padding-top: 0; }
.row:last-child { padding-bottom: 0; }
.pill { font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 999px; background: var(--pill, #f1ebef); }
.warn { color: var(--bad, #b13229); }
.hidden { display: none; }
"""


def _esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _render_school_html(get_school_summary: Callable[[], dict[str, Any]]) -> str:
    try:
        data = get_school_summary()
    except ValueError as exc:
        return (
            f'<!doctype html><html><head><meta charset="utf-8">{_CSP_META}<style>{_APP_CSS}</style></head>'
            f'<body><div class="card"><strong>School summary unavailable</strong><div class="meta">{_esc(exc)}</div></div></body></html>'
        )
    student = _esc(data.get("student") or "Student")
    classroom = data.get("classroom") if isinstance(data.get("classroom"), dict) else {}
    assignments = data.get("assignments") if isinstance(data.get("assignments"), dict) else {}
    grades = data.get("grades") if isinstance(data.get("grades"), dict) else {}
    checked = _esc(classroom.get("checked_on") or assignments.get("checked_on") or data.get("as_of") or "")
    missing = _map_school_rows(classroom.get("flagged_missing"))
    upcoming = _map_school_rows(assignments.get("upcoming"))
    courses = grades.get("courses") if isinstance(grades.get("courses"), list) else []

    def rows_html(items: list[dict[str, str]], empty: str, warn: bool = False) -> str:
        if not items:
            return f'<div class="meta">{_esc(empty)}</div>'
        cls = " warn" if warn else ""
        parts = []
        for item in items[:20]:
            right = item.get("dueOn") or item.get("course") or ""
            parts.append(
                f'<div class="row"><div><div class="{cls}">{_esc(item["title"])}</div>'
                f'<div class="meta">{_esc(item["course"])}</div></div>'
                f'<span class="pill">{_esc(right)}</span></div>'
            )
        return "".join(parts)

    grade_parts = []
    for course in courses[:15]:
        if not isinstance(course, dict):
            continue
        name = _esc(course.get("course") or course.get("name") or "")
        score = _esc(course.get("current") or course.get("q2") or course.get("grade") or course.get("percent") or "")
        if name:
            grade_parts.append(f'<div class="row"><span>{name}</span><span class="pill">{score or "—"}</span></div>')
    grades_html = "".join(grade_parts) or '<div class="meta">No course grades in export.</div>'

    return (
        f'<!doctype html><html><head><meta charset="utf-8">{_CSP_META}<style>{_APP_CSS}</style></head><body>'
        f'<div class="head"><h1>{student} · School</h1><span class="meta">Checked {checked or "recently"}</span></div>'
        f'<div class="tabs" role="tablist">'
        f'<button class="tab" role="tab" aria-selected="true" data-pane="missing">Missing ({len(missing)})</button>'
        f'<button class="tab" role="tab" aria-selected="false" data-pane="upcoming">Upcoming ({len(upcoming)})</button>'
        f'<button class="tab" role="tab" aria-selected="false" data-pane="grades">Grades ({len(grade_parts)})</button>'
        f"</div>"
        f'<section class="card" id="pane-missing">{rows_html(missing, "No missing Classroom work.", warn=True)}</section>'
        f'<section class="card hidden" id="pane-upcoming">{rows_html(upcoming, "Nothing due in the next 7 days.")}</section>'
        f'<section class="card hidden" id="pane-grades">{grades_html}</section>'
        "<script>"
        "document.querySelectorAll('button.tab').forEach(b=>b.addEventListener('click',()=>{"
        "document.querySelectorAll('button.tab').forEach(x=>x.setAttribute('aria-selected',String(x===b)));"
        "document.querySelectorAll('section.card').forEach(s=>s.classList.toggle('hidden',s.id!=='pane-'+b.dataset.pane));"
        "}));"
        "</script></body></html>"
    )


def _render_clubhouse_html(latest_comparison: Callable[[], str], clubhouse_ideas: Callable[[], str]) -> str:
    try:
        comp = json.loads(latest_comparison())
    except ValueError:
        comp = {}
    try:
        ideas_doc = json.loads(clubhouse_ideas())
    except ValueError:
        ideas_doc = {}
    options = comp.get("options") if isinstance(comp, dict) and isinstance(comp.get("options"), list) else []
    ideas = ideas_doc.get("ideas") if isinstance(ideas_doc, dict) and isinstance(ideas_doc.get("ideas"), list) else []
    day = _esc(comp.get("day") or "Latest") if isinstance(comp, dict) else "Latest"
    opt_rows = "".join(
        f'<div class="row"><div><div>{_esc(o.get("title") or o.get("venue") or "Outing")}</div>'
        f'<div class="meta">{_esc(o.get("plan_start") or "")}</div></div>'
        f'<span class="pill">{_esc(o.get("venue") or "")}</span></div>'
        for o in options[:10]
        if isinstance(o, dict)
    ) or '<div class="meta">No saved outing comparison yet.</div>'
    idea_rows = "".join(
        f'<div class="row"><span>{_esc(i.get("title") or i.get("name") or i)}</span></div>'
        for i in ideas[:10]
    ) or '<div class="meta">No saved clubhouse ideas yet.</div>'
    return (
        f'<!doctype html><html><head><meta charset="utf-8">{_CSP_META}<style>{_APP_CSS}</style></head><body>'
        f'<div class="head"><h1>Family Outings &amp; Clubhouse</h1><span class="meta">{day}</span></div>'
        f'<div class="card">{opt_rows}</div>'
        f'<div class="card">{idea_rows}</div>'
        "</body></html>"
    )


def build_apps(
    *,
    get_school_summary: Callable[..., Any],
    latest_comparison: Callable[[], str],
    clubhouse_ideas: Callable[[], str],
    local_read: ToolAnnotations,
) -> Apps:
    """Create the official MCP Apps extension (`io.modelcontextprotocol/ui`) for madad-mcp."""
    apps = Apps()
    apps.tool(resource_uri="ui://madad/school", annotations=local_read, structured_output=True)(get_school_summary)
    apps.add_resource(
        FunctionResource.from_function(
            lambda: _render_school_html(get_school_summary),
            uri="ui://madad/school",
            name="school-app",
            title="School summary dashboard",
            description="Interactive zero-network HTML view of missing Classroom items, upcoming assignments, and grades.",
            mime_type=APP_MIME_TYPE,
        )
    )
    apps.add_resource(
        FunctionResource.from_function(
            lambda: _render_clubhouse_html(latest_comparison, clubhouse_ideas),
            uri="ui://madad/clubhouse",
            name="clubhouse-app",
            title="Family outings and clubhouse",
            description="Zero-network HTML view of the latest outing comparison and saved family ideas.",
            mime_type=APP_MIME_TYPE,
        )
    )
    return apps

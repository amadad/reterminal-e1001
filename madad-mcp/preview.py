"""Call the real MCP server, compare options locally and export a private kitchen edition."""

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from mcp import Client, StdioServerParameters

from family_preview import FONT_CSS, family_html
from madad_saved import card as clubhouse_card, load_clubhouse_preferences

HERE = Path(__file__).resolve().parent
DEFAULT_OUTPUT = HERE.parent / "artifacts/local/madad-mcp"


SOURCE_KEYS = (
    "FAMILY_OUTINGS",
    "MADAD_SCHOOL_CONFIG",
    "MADAD_SCHOOL_READER",
    "MADAD_FAMILY_WIKI",
    "MADAD_WIKI_TOPICS",
    "MADAD_ROUTER_URL",
    "MADAD_PLEX_URL",
    "MADAD_PLEX_TOKEN_FILE",
    "MADAD_PLEX_ACCOUNT_ID",
    "MADAD_NETFLIX_CSV",
    "MADAD_NETFLIX_DATE_FORMAT",
)


def clock(iso):
    return datetime.fromisoformat(iso).strftime("%-I:%M %p").lower()


def safe_link(url, label):
    if urlsplit(url).scheme not in {"http", "https"}:
        return escape(label)
    return f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'


def as_html(edition):
    day = date.fromisoformat(edition["day"]).strftime("%A, %B %-d")
    calendar = edition["calendar"]
    slots = ", ".join(f"{clock(w['start'])}–{clock(w['end'])}" for w in calendar["windows"])
    if not slots:
        slots = {
            "all_day_entry": "All-day calendar entry. Check availability.",
            "unknown_event_end": "An event has no end time.",
            "outside_export": "Outside the calendar export.",
        }.get(calendar["coverage"], "No matching free window.")
    parts = [
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width,initial-scale=1"><title>Family outing options</title><style>'
        + FONT_CSS
        + "*{box-sizing:border-box}body{margin:0 auto;max-width:780px;padding:30px 22px 60px;"
        "font:18px/1.5 Atkinson,system-ui;color:#21281e;background:#faf9f3}h1{font:700 clamp(36px,7vw,58px)/1.05 Atkinson,system-ui;"
        "margin:8px 0 14px}h2{font:700 28px/1.17 Atkinson,system-ui;margin:0 0 12px}h3{font-size:19px;margin:0}"
        "article,section{border-top:1px solid #8b9081;padding:19px 0}p{margin:6px 0 12px}"
        "a{color:#24523b;text-underline-offset:3px}small{color:#47503e}summary{cursor:pointer}"
        "li{margin:8px 0}.time{font-weight:650;color:#33553a}footer{margin-top:22px}</style><main>",
        f"<a href='family.html'>Family overview</a><h1>{escape(day)}</h1><p>Family calendar · {escape(slots)}</p>",
    ]
    if "search_dates" in edition and edition["search_dates"][0] != edition["search_dates"][1]:
        start, end = (date.fromisoformat(x).strftime("%b %-d") for x in edition["search_dates"])
        parts.append(f"<p>Checked {start} through {end} for an opening.</p>")
    for note in calendar["notes"]:
        parts.append(f"<p>{escape(note)}</p>")
    for event in edition["options"]:
        timing = f"{clock(event['plan_start'])}–{clock(event['plan_end'])}"
        parts.append(
            f'<article><p class="time">{escape(timing)}</p><h2>{escape(event["title"])}</h2>'
            f"<p>{escape(event['venue'])} · {safe_link(event['source'], 'Venue details')}</p>"
        )
        notes = list(event["venue_notes"])
        if event.get("visit_minutes") and event.get("drop_in"):
            notes.append(f"Drop-in · about {event['visit_minutes']} minutes")
        if notes:
            parts.append(f"<p>{escape(' · '.join(notes))}</p>")
        if event.get("meal_options"):
            parts.append("<details open><summary>Nearby zabiha food</summary><ul>")
            for place in event["meal_options"]:
                travel = (
                    f"{place['drive_minutes']} min drive"
                    if place.get("drive_minutes") is not None
                    else "Drive time unknown"
                )
                left = place.get("minutes_left")
                spare = f" · {left} min available for the meal" if left is not None else ""
                if place.get("return_minutes") is not None:
                    spare += f" · {place['return_minutes']} min back · return by {clock(place['finish_at'])}"
                parts.append(
                    f"<li><strong>{escape(place['name'])}</strong> · {escape(travel + spare)}<br>"
                    f"{escape(place['address'])} · {safe_link(place['directions'], 'Map')}<br>"
                    f"{safe_link(place['source'], 'HMS certification')} through {escape(place['expires'])}"
                    f" · {escape(', '.join(place['products']))}</li>"
                )
            parts.append("</ul></details>")
        else:
            parts.append("<p>No meal stop fits with the available evidence.</p>")
        parts.append("</article>")
    if not edition["options"]:
        parts.append("<p>No confirmed venue session fits this window.</p>")
    extras = edition["outings"]
    if extras["saved"]:
        parts.append("<section><h3>Saved family walks</h3><p>Check access before leaving.</p><ul>")
        parts.extend(
            f"<li>{escape(s['title'])} · {escape(s['time_needed'])}</li>" for s in extras["saved"]
        )
        parts.append("</ul></section>")
    if extras["leads"]:
        parts.append(
            "<details><summary>More from Treg · dates and availability need checking</summary><ul>"
        )
        parts.extend(f"<li>{safe_link(r['source'], r['title'])}</li>" for r in extras["leads"])
        parts.append("</ul></details>")
    messages = list(extras["source_errors"].values()) + edition["food_notes"]
    messages += [
        f"Outbound travel: {edition['travel']['outbound']}. Return travel: {edition['travel']['return']}. Meal allowance: {edition['meal_minutes']} minutes. Check restaurant hours, tickets and traffic.",
        f"Calendar checked {calendar['checked_at']} · Search checked {extras['checked_at']}",
    ]
    parts.extend(f"<p><small>{escape(msg)}</small></p>" for msg in messages)
    return "".join(parts) + "</main></html>"


def write_file(path, content):
    if path.is_file() and path.read_text() == content:
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        try:
            out.write(content)
            out.flush()
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def next_search_days(today, day=None):
    return [day] if day else [today + timedelta(days=offset) for offset in range(7)]


def calendar_signature(path):
    data = json.loads(path.read_text())
    relevant = {k: data[k] for k in ("timezone", "start_date", "end_date", "events")}
    return hashlib.sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()


def refresh_due(path, signature, now):
    try:
        previous = json.loads(path.read_text())
        checked = datetime.fromisoformat(previous["checked_at"])
        age = now - checked
        return (
            not timedelta(0) <= age < timedelta(hours=6)
            or checked.astimezone(now.tzinfo).date() != now.date()
            or previous.get("calendar_signature") != signature
            or (
                bool(previous["options"])
                and all(datetime.fromisoformat(o["plan_start"]) <= now for o in previous["options"])
            )
        )
    except (OSError, KeyError, ValueError, TypeError):
        return True


def home_projection(activities, media, *, liked_ids=None, hidden_ids=None):
    liked_ids = set(liked_ids or ())
    hidden_ids = set(hidden_ids or ())
    raw_cards = list(activities["activities"])
    filtered = []
    for item in raw_cards:
        idea_id = clubhouse_card("make", item["title"], "", "")["id"]
        if idea_id in hidden_ids:
            continue
        projected = dict(item)
        if idea_id in liked_ids:
            projected["clubhouse_liked"] = True
        filtered.append(projected)
    if not filtered:
        filtered = raw_cards
    data = {"activities": filtered, "checked_at": activities["checked_at"]}
    plex = media["plex"]
    if (
        plex["scope"] == "configured account"
        and plex["history_status"] == "available"
        and plex["history"]
    ):
        item = plex["history"][0]
        viewed = (
            datetime.fromisoformat(item["viewed_at"])
            .astimezone(ZoneInfo("America/New_York"))
            .date()
        )
        data["recent_plex"] = {
            "title": " · ".join(filter(None, (item.get("series"), item["title"]))),
            "viewed_on": viewed.isoformat(),
        }
    return data


async def build(args):
    output = args.output.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    now = datetime.now(ZoneInfo("America/New_York"))
    edition = None
    if args.if_due:
        active = json.loads(args.if_due.expanduser().read_text())
        managed = any(
            p.get("type") == "family_plan"
            and Path(p.get("path", "")).expanduser().resolve() == output / "comparison.json"
            for p in active["providers"]
        )
        if not managed:
            return
    signature = calendar_signature(args.calendar.expanduser())
    if args.if_due and not refresh_due(output / "comparison.json", signature, now):
        edition = json.loads((output / "comparison.json").read_text())
    settings_path = output / "mcp-client.json"
    settings = (
        json.loads(settings_path.read_text())["mcpServers"]["madad-mcp"]["env"]
        if settings_path.is_file()
        else {}
    )
    env = {**{k: settings[k] for k in (*SOURCE_KEYS, "FAMILY_TREG") if k in settings}, **os.environ}
    config = args.school_config or (output / "school-sources.json")
    if config.is_file() or args.school_config:
        env["MADAD_SCHOOL_CONFIG"] = str(config.expanduser().resolve())
    school_reader = HERE.parent / "python/.venv/bin/reterminal"
    if school_reader.is_file():
        env.setdefault("MADAD_SCHOOL_READER", str(school_reader))
    if args.plex_server:
        env["MADAD_PLEX_URL"] = args.plex_server
    if args.plex_credential:
        env["MADAD_PLEX_TOKEN_FILE"] = str(args.plex_credential.expanduser().resolve())
    env["FAMILY_CALENDAR"] = str(args.calendar.expanduser().resolve())
    walks = args.walks or (
        Path(env.get("MADAD_FAMILY_WIKI", "~/wiki/pages/madad")).expanduser()
        / "family-outing-ideas.md"
    )
    if args.walks:
        env["FAMILY_OUTINGS"] = str(args.walks.expanduser().resolve())
    elif walks.is_file():
        env.setdefault("FAMILY_OUTINGS", str(walks.resolve()))
    executable = Path(sys.executable).with_name("madad-mcp")
    server = StdioServerParameters(command=str(executable), args=[], env=env)
    async with Client(server) as client:
        manifest = await client.list_tools()

        async def call(name, **kw):
            result = await client.call_tool(name, kw)
            if result.is_error:
                raise ValueError(result.content[0].text)
            return result.structured_content

        def pin(pair):
            return {"latitude": pair[0], "longitude": pair[1]} if pair else None

        if edition is None:
            days = next_search_days(now.date(), args.day)
            for day in days:
                weekday = day.weekday() < 5
                edition = await call(
                    "compare_outing_plans",
                    day=str(day),
                    earliest=args.start or ("15:30" if weekday else "10:00"),
                    latest=args.end or ("19:00" if weekday else "17:00"),
                    minimum_minutes=args.minimum_minutes,
                    meal_minutes=args.meal_minutes,
                    search_web=not args.offline_search,
                    departure_location=pin(args.departure_pin),
                    return_location=pin(args.return_pin),
                    return_minutes=args.return_minutes,
                )
                if edition["options"]:
                    break
            edition["search_dates"] = [str(days[0]), str(day)]
            edition["checked_at"] = now.isoformat()
            edition["calendar_signature"] = signature
        edition["tools"] = [t.name for t in manifest.tools]
        edition["mcp"] = {
            "server": client.server_info.name,
            "protocol_version": client.protocol_version,
        }
        options = edition["options"]
        school = (
            await call("get_school_summary", student=args.student)
            if env.get("MADAD_SCHOOL_CONFIG")
            else None
        )
        activities = await call("find_kids_activities", minutes=20, limit=30)
        media = await call("get_viewing_activity", limit=8)
        wiki = json.loads((await client.read_resource("madad://wiki")).contents[0].text)
    fonts = output / "fonts"
    fonts.mkdir(exist_ok=True)
    for file in (HERE.parent / "python/reterminal/assets/fonts").iterdir():
        target = fonts / file.name
        if file.is_file() and (not target.exists() or target.read_bytes() != file.read_bytes()):
            shutil.copyfile(file, target)
    write_file(output / "family.html", family_html(school, activities, wiki, media))
    write_file(output / "index.html", as_html(edition))
    providers = [
        {"type": "calendar", "view": "now", "slot": 0, "path": env["FAMILY_CALENDAR"]},
        {"type": "family_plan", "slot": 1, "path": str(output / "comparison.json")},
    ]
    if school:
        config_path = Path(env["MADAD_SCHOOL_CONFIG"]).expanduser()
        entry = json.loads(config_path.read_text())["students"][school["student"]]
        if entry.get("grades"):
            providers.append(
                {
                    "type": "grades",
                    "slot": 2,
                    "student": school["student"],
                    **(
                        {
                            "schoolwork": str(
                                config_path.parent / Path(entry["archive"]).expanduser()
                            ),
                            "timezone": entry.get("timezone", "America/New_York"),
                        }
                        if entry.get("archive")
                        else {}
                    ),
                    "path": str(config_path.parent / Path(entry["grades"]).expanduser()),
                }
            )
    liked_ids, hidden_ids = load_clubhouse_preferences()
    write_file(
        output / "at-home.json",
        json.dumps(
            home_projection(activities, media, liked_ids=liked_ids, hidden_ids=hidden_ids),
            ensure_ascii=False,
        ),
    )
    providers.append({"type": "at_home", "path": str(output / "at-home.json"), "slot": 3})
    write_file(output / "feed.json", json.dumps({"providers": providers}, indent=2))
    client_env = {
        "FAMILY_CALENDAR": env["FAMILY_CALENDAR"],
        "MADAD_COMPARISON": str(output / "comparison.json"),
    }
    if binary := env.get("FAMILY_TREG") or shutil.which("treg"):
        client_env["FAMILY_TREG"] = binary
    for key in SOURCE_KEYS:
        if env.get(key):
            client_env[key] = env[key]
    write_file(
        output / "mcp-client.json",
        json.dumps(
            {
                "mcpServers": {
                    "madad-mcp": {
                        "command": str(executable),
                        "args": [],
                        "env": client_env,
                    }
                }
            },
            indent=2,
        ),
    )
    write_file(output / "comparison.json", json.dumps(edition, ensure_ascii=False, indent=2))
    print(
        f"{len(options)} matching sessions, {sum(bool(e['meal_options']) for e in options)} with a meal option."
    )
    print(output / "index.html")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--day",
        type=date.fromisoformat,
        help="Search one day. Default searches the next seven days for the first fit.",
    )
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument(
        "--if-due",
        type=Path,
        metavar="ACTIVE_MANIFEST",
        help="Scheduled refresh for a live family edition.",
    )
    p.add_argument("--minimum-minutes", type=int, default=1)
    p.add_argument("--meal-minutes", type=int, default=30, choices=range(1, 181), metavar="1..180")
    p.add_argument(
        "--calendar",
        type=Path,
        default=Path(
            os.environ.get("FAMILY_CALENDAR", HERE.parent / "artifacts/local/family-calendar.json")
        ),
    )
    p.add_argument(
        "--return-pin",
        nargs=2,
        type=float,
        metavar=("LAT", "LON"),
        help="Return landmark sent to the router.",
    )
    p.add_argument(
        "--departure-pin",
        nargs=2,
        type=float,
        metavar=("LAT", "LON"),
        help="Departure landmark sent to the router.",
    )
    p.add_argument(
        "--return-minutes",
        type=int,
        help="Reserve time for the trip home without sharing coordinates.",
    )
    p.add_argument("--walks", type=Path, default=os.environ.get("FAMILY_OUTINGS"))
    p.add_argument("--school-config", type=Path, default=os.environ.get("MADAD_SCHOOL_CONFIG"))
    p.add_argument("--student", default="", help="Choose a student if more than one is configured.")
    p.add_argument("--plex-server", default=os.environ.get("MADAD_PLEX_URL"))
    p.add_argument("--plex-credential", type=Path, default=os.environ.get("MADAD_PLEX_TOKEN_FILE"))
    p.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    p.add_argument(
        "--offline-search",
        action="store_true",
        help="Skip Treg discovery; official sources are still fetched.",
    )
    asyncio.run(build(p.parse_args()))

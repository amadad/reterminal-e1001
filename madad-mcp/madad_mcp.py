"""Read-only family searches served over stdio. Public sources never receive calendar data."""

import json
import math
import os
import re
import subprocess
from importlib.metadata import version
from datetime import date, datetime, time, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx2
from bs4 import BeautifulSoup
from mcp.server import MCPServer
from mcp.server.caching import CacheHint
from mcp.types import ToolAnnotations
from typing_extensions import TypedDict

from madad_display import display_health_resource, get_display_status
from madad_media import get_viewing_activity
from madad_saved import clubhouse_ideas, saved_walks
from madad_planning import usable_events, fit_return
from madad_school import get_school_summary
from madad_wiki import search_family_wiki, wiki_index, wiki_page, wiki_section
from madad_activities import find_kids_activities
from madad_extensions import EventsExtension, SkillsExtension, build_apps

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False)
LOCAL_READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def latest_comparison() -> str:
    """Read the last family comparison, including its source check times, without rerunning searches."""
    path = os.environ.get("MADAD_COMPARISON")
    if not path or not Path(path).expanduser().is_file():
        return json.dumps({"status": "no_edition"})
    return Path(path).expanduser().read_text()


server = MCPServer(
    "madad-mcp",
    version=version("madad-mcp"),
    instructions=(
        "Use family calendar windows locally. Verify outing dates and restaurant branches with their sources. "
        "Public search leads need confirmation. Read local school and activity sources separately; preserve their "
        "timestamps and status. Load skill://madad-family/SKILL.md for full usage rules; poll "
        "io.modelcontextprotocol/events for school and calendar updates."
    ),
    cache_hints={
        "tools/list": CacheHint(ttl_ms=300_000),
        "resources/read": CacheHint(ttl_ms=0, scope="private"),
    },
    extensions=[
        build_apps(
            get_school_summary=get_school_summary,
            latest_comparison=latest_comparison,
            clubhouse_ideas=clubhouse_ideas,
            local_read=LOCAL_READ,
        ),
        SkillsExtension(Path(__file__).resolve().parent / "skills"),
        EventsExtension(
            get_school_summary=get_school_summary,
            get_display_status=get_display_status,
        ),
    ],
)
server.tool(annotations=READ, structured_output=True)(get_viewing_activity)
server.tool(annotations=LOCAL_READ, structured_output=True)(find_kids_activities)
server.tool(annotations=LOCAL_READ, structured_output=True)(search_family_wiki)
server.tool(annotations=LOCAL_READ, structured_output=True)(get_display_status)
server.resource("madad://wiki", mime_type="application/json")(wiki_index)
server.resource("madad://wiki/{page}", mime_type="text/markdown")(wiki_page)
server.resource("madad://wiki/{page}/{section}", mime_type="text/markdown")(wiki_section)
server.resource("madad://clubhouse/ideas", mime_type="application/json")(clubhouse_ideas)
server.resource("madad://display/health", mime_type="application/json")(display_health_resource)
LICM = "https://www.licm.org"
MUSEUM = "Long Island Children’s Museum"
MUSEUM_PIN = (40.7276938, -73.6005001)  # Venue's map pin at /plan-your-visit/
LIBRARIES = {
    "greatnecklibrary.libcal.com": "Great Neck Library",
    "seaclifflibrary.libcal.com": "Sea Cliff Village Library",
}
HMS = "https://hmsusa.org/certified-listing/restaurants"
NY = ZoneInfo("America/New_York")


class Window(TypedDict):
    start: str
    end: str
    minutes: int


class CalendarResult(TypedDict):
    date: str
    timezone: str
    checked_at: str
    coverage: str
    windows: list[Window]
    notes: list[str]


class OutingResult(TypedDict):
    date: str
    checked_at: str
    scheduled: list[dict[str, object]]
    leads: list[dict[str, object]]
    saved: list[dict[str, object]]
    source_errors: dict[str, str]


class FoodResult(TypedDict):
    checked_at: str
    visit_date: str
    source: str
    distance_type: str
    hours_on_visit_date: str
    route_note: str
    restaurants: list[dict[str, object]]


server.resource("madad://outings/latest", mime_type="application/json")(latest_comparison)


def now():
    return datetime.now(timezone.utc)


def fetch(url, **params):
    response = httpx2.get(url, params=params, timeout=18, follow_redirects=True)
    response.raise_for_status()
    return response


@server.tool(annotations=READ, structured_output=True)
def find_free_windows(
    day: date, earliest: time = time(9), latest: time = time(20), minimum_minutes: int = 60
) -> CalendarResult:
    """Find uninterrupted gaps in the configured Family calendar in its local timezone.
    All-day entries or events without end times make availability uncertain.
    Returns no event titles, locations, calendar identifiers or account details.
    """
    if earliest.tzinfo or latest.tzinfo or earliest >= latest or not 1 <= minimum_minutes <= 1440:
        raise ValueError("Use local times in increasing order and a duration of 1–1440 minutes.")
    path = os.environ.get("FAMILY_CALENDAR")
    if not path:
        raise ValueError("Set FAMILY_CALENDAR to the structured family calendar export.")
    data = json.loads(Path(path).expanduser().read_text())
    zone = ZoneInfo(data["timezone"])
    checked = datetime.fromisoformat(data["checked_at"])
    if checked.tzinfo is None:
        raise ValueError("The calendar check time must include its timezone.")
    result = {
        "date": day.isoformat(),
        "timezone": str(zone),
        "checked_at": checked.isoformat(),
        "windows": [],
        "coverage": "covered",
        "notes": [],
    }
    if not date.fromisoformat(data["start_date"]) <= day <= date.fromisoformat(data["end_date"]):
        return {**result, "coverage": "outside_export"}
    if checked > now() + timedelta(minutes=5):
        raise ValueError("Calendar check time is in the future.")
    if now() - checked > timedelta(hours=2):
        result["notes"].append("Calendar last checked over two hours ago. Recheck before planning.")
    start, end = datetime.combine(day, earliest, zone), datetime.combine(day, latest, zone)
    instant = now().astimezone(zone)
    next_minute = instant.replace(second=0, microsecond=0)
    if instant != next_minute:
        next_minute += timedelta(minutes=1)
    start = max(start, next_minute)
    events = data["events"]
    if not isinstance(events, list):
        raise ValueError("Expected a complete calendar event list.")
    busy = []
    for event in events:
        if event.get("status") == "cancelled" or event.get("transparency") == "transparent":
            continue
        raw = event["start"]
        finish = event.get("end")
        if "T" not in raw:
            first = date.fromisoformat(raw)
            until = date.fromisoformat(finish) if finish else first + timedelta(days=1)
            if until <= first:
                raise ValueError("Invalid all-day event range.")
            if first <= day < until:
                result["coverage"] = "all_day_entry"
            continue
        a = datetime.fromisoformat(raw)
        b = datetime.fromisoformat(finish) if finish else None
        if a.tzinfo is None or (b and (b.tzinfo is None or b <= a)):
            raise ValueError("Invalid timed event range.")
        if b is None:
            if a <= end:
                result["coverage"] = "unknown_event_end"
            continue
        if a < end and b > start:
            busy.append((max(a, start), min(b, end)))
    if result["coverage"] != "covered":
        return result
    cursor = start
    for a, b in sorted(busy) + [(end, end)]:
        minutes = int((a - cursor).total_seconds() // 60)
        if minutes >= minimum_minutes:
            result["windows"].append(
                {
                    "start": cursor.astimezone(zone).isoformat(),
                    "end": a.astimezone(zone).isoformat(),
                    "minutes": minutes,
                }
            )
        cursor = max(cursor, b)
    return result


def museum_schedule(day):
    payload = fetch(
        f"{LICM}/wp-json/licm-veevart/v1/events/daily-schedule", date=day.isoformat()
    ).json()
    # Some calendars serve today's schedule when a date is invalid or unsupported.
    label = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", payload["date_label"])
    if datetime.strptime(label, "%A, %B %d, %Y").date() != day:
        raise ValueError("Venue returned a different date.")
    soup = BeautifulSoup(payload["html"], "html.parser")
    events = []
    for row in soup.select("a.licm-today__row"):
        title = row.select_one(".licm-today__title")
        clock = row.select_one(".licm-today__time")
        if not title or not clock:
            raise ValueError("Venue schedule format changed.")
        clocks = re.fullmatch(
            r"(\d{1,2}:\d{2} [ap]m)\s*[–—-]\s*(\d{1,2}:\d{2} [ap]m)",
            clock.get_text(strip=True),
            flags=re.I,
        )
        start = end = None
        if clocks:
            start, end = [
                datetime.combine(day, datetime.strptime(c, "%I:%M %p").time(), NY).isoformat()
                for c in clocks.groups()
            ]
        url = urljoin(LICM, row["href"])
        if urlsplit(url).hostname != "www.licm.org":
            continue
        labels = [e.get_text(" ", strip=True) for e in row.select(".licm-today__meta-item")]
        events.append(
            {
                "title": title.get_text(" ", strip=True),
                "venue": MUSEUM,
                "start": start,
                "end": end,
                "schedule": clock.get_text(strip=True),
                "venue_notes": labels,
                "source": url,
                "latitude": MUSEUM_PIN[0],
                "longitude": MUSEUM_PIN[1],
            }
        )
    return events


def treg_leads(day, area, interest):
    query = f"{interest} family activities in {area} on {day:%A, %B %d, %Y} official event pages"
    call = subprocess.run(
        [
            os.environ.get("FAMILY_TREG", "treg"),
            "--json",
            "call",
            "tinyfish.web.search",
            "-p",
            "domain_type=web",
            "-p",
            "location=US",
            "-p",
            f"query={query}",
        ],
        check=True,
        capture_output=True,
        timeout=30,
        text=True,
    )
    rows = json.loads(call.stdout)["result"]["results"]
    return [
        {"title": r["title"], "source": r["url"], "snippet": r.get("snippet", "")[:350]}
        for r in rows
        if urlsplit(r["url"]).scheme in {"http", "https"}
    ][:10]


def library_session(url, day):
    """Promote a search hit only if its official library record confirms an in-person session."""
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.netloc not in LIBRARIES
        or not re.fullmatch(r"/event/\d+/?", parts.path)
    ):
        return None
    page = BeautifulSoup(fetch(url).text, "html.parser")
    for node in page.select('script[type="application/ld+json"]'):
        item = json.loads(node.get_text())
        if not isinstance(item, dict) or item.get("@type") != "Event":
            continue
        if (
            item.get("eventStatus", "").rsplit("/", 1)[-1] != "EventScheduled"
            or item.get("eventAttendanceMode", "").rsplit("/", 1)[-1]
            != "OfflineEventAttendanceMode"
        ):
            continue
        start, end = [datetime.fromisoformat(item[k]) for k in ("startDate", "endDate")]
        if not start.tzinfo or not end.tzinfo or start.astimezone(NY).date() != day or end <= start:
            continue
        location = item.get("location", {})
        geo = location.get("geo") or {}
        return {
            "title": item["name"],
            "venue": LIBRARIES[parts.netloc],
            "start": start.isoformat(),
            "end": end.isoformat(),
            "schedule": f"{start:%-I:%M %p}–{end:%-I:%M %p}",
            "venue_notes": [location["name"]] if location.get("name") else [],
            "source": parts._replace(query="", fragment="").geturl(),
            "latitude": geo.get("latitude"),
            "longitude": geo.get("longitude"),
        }
    return None


def visit_details(url):
    """Keep explicit venue facts. A program's operating hours can exceed a single visit."""
    try:
        page = BeautifulSoup(fetch(url).text, "html.parser")
        copy = " ".join(p.get_text(" ", strip=True) for p in page.select("p.wp-block-paragraph"))
        words = {"five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30}
        duration = re.search(
            r"takes (?:approximately |about )?(\d+|five|ten|fifteen|twenty|thirty) minutes",
            copy,
            re.I,
        )
        minutes = None
        if duration:
            value = duration[1].lower()
            minutes = int(value) if value.isdigit() else words[value]
        return {"drop_in": bool(re.search(r"drop[ -]in", copy, re.I)), "visit_minutes": minutes}
    except httpx2.HTTPError:
        return {"visit_minutes": None, "detail_status": "unavailable"}


@server.tool(annotations=READ, structured_output=True)
def find_outings(
    day: date,
    interest: str = "museum, library and parks",
    area: str = "Nassau County, NY",
    search_web: bool = True,
    include_details: bool = False,
) -> OutingResult:
    """Find outings. Official schedules cover Nassau County, NY. Treg can discover other areas.
    Interest guides web discovery. Search leads require venue/date confirmation before use.
    Only the supplied public area, date and interest go to the external search.
    """
    if not (0 < len(area.strip()) <= 120 and 0 < len(interest.strip()) <= 200):
        raise ValueError("Supply a short area and interest.")
    result = {
        "date": day.isoformat(),
        "checked_at": now().isoformat(),
        "scheduled": [],
        "leads": [],
        "saved": [],
        "source_errors": {},
    }
    local = area.strip().casefold() in {"nassau county, ny", "garden city, ny", "long island, ny"}
    if local:
        try:
            result["scheduled"] = museum_schedule(day)
            if include_details:
                pages = list(dict.fromkeys(e["source"] for e in result["scheduled"]))[:8]
                with ThreadPoolExecutor(max_workers=3) as pool:
                    details = dict(zip(pages, pool.map(visit_details, pages)))
                for event in result["scheduled"]:
                    event.update(details.get(event["source"], {}))
        except (httpx2.HTTPError, ValueError, KeyError, TypeError) as exc:
            result["source_errors"]["museum"] = str(exc)
        if path := os.environ.get("FAMILY_OUTINGS"):
            try:
                result["saved"] = saved_walks(path)
            except OSError:
                result["source_errors"]["wiki"] = "Family outing list unavailable."
    if search_web:
        try:
            result["leads"] = treg_leads(day, area, interest)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            result["source_errors"]["treg"] = (
                "Search unavailable. Check the local Treg CLI and login."
            )
        confirmed = set()
        for lead in result["leads"] if local else []:
            try:
                event = library_session(lead["source"], day)
            except (httpx2.HTTPError, ValueError, KeyError, TypeError):
                result["source_errors"]["library"] = "A library event could not be confirmed."
                continue
            if event and event["source"] not in confirmed:
                result["scheduled"].append(event)
                confirmed.add(event["source"])
        result["leads"] = [
            r for r in result["leads"] if r["source"].split("?")[0] not in confirmed
        ][:6]
    return result


def distance_miles(lat, lon, other_lat, other_lon):
    lat1, lat2 = math.radians(lat), math.radians(other_lat)
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(other_lon - lon) / 2) ** 2
    )
    return 3958.76 * 2 * math.asin(math.sqrt(min(1, h)))


def restaurants(html, latitude, longitude, visit_date, radius_miles):
    soup = BeautifulSoup(html, "html.parser")
    field = soup.select_one("input#Map_Hidden")
    if not field:
        raise ValueError("HMS directory format changed. Certification could not be checked.")
    rows = json.loads(field["value"])
    if not isinstance(rows, list) or not rows:
        raise ValueError("HMS returned an unavailable or empty directory.")
    branch_links = {}
    for link in soup.select('td a[href^="/certified-detail/"]'):
        name_cell = link.parent
        address_cell = name_cell.find_next_sibling("td")
        if address_cell:
            branch_links[link.get_text(strip=True), address_cell.get_text(strip=True)] = urljoin(
                HMS, link["href"]
            )
    matches = []
    for row in rows:
        status = row["StatusName"].strip().casefold()
        if row["Category"] != "Restaurants" or status not in {
            "certified",
            "reinstated / recertified",
        }:
            continue
        try:
            expires = date.fromisoformat((row.get("Expires") or "")[:10])
            lat, lon = float(row["Latitude"]), float(row["Longitude"])
        except (TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        miles = distance_miles(latitude, longitude, lat, lon)
        if expires < max(visit_date, now().astimezone(NY).date()) or miles > radius_miles:
            continue
        matches.append(
            {
                "name": row["Name"],
                "address": row["Address"],
                "city": row["CityName"],
                "latitude": lat,
                "longitude": lon,
                "straight_line_miles": round(miles, 2),
                "certifier": "Halal Monitoring Services",
                "status": row["StatusName"],
                "expires": expires.isoformat(),
                "products": [p["Product"]["Name"] for p in row["Products"]],
                "source": branch_links.get(
                    (row["Name"], row["Address"]), HMS + "#:~:text=" + quote(row["Name"], safe="")
                ),
                "directions": "https://www.google.com/maps/dir/?"
                + urlencode(
                    {"api": 1, "origin": f"{latitude},{longitude}", "destination": row["Address"]}
                ),
            }
        )
    return sorted(matches, key=lambda r: (r["straight_line_miles"], r["name"]))


class MapPin(TypedDict):
    latitude: float
    longitude: float


def drive_matrix(pins, sources, destinations):
    """OSRM table cells in whole minutes, preserving unreachable pairs."""
    points = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in pins)
    base = os.environ.get("MADAD_ROUTER_URL", "https://router.project-osrm.org").rstrip("/")
    table = fetch(
        base + "/table/v1/driving/" + points,
        sources=";".join(map(str, sources)),
        destinations=";".join(map(str, destinations)),
    ).json()
    durations = table.get("durations")
    if (
        table.get("code") != "Ok"
        or not isinstance(durations, list)
        or len(durations) != len(sources)
    ):
        raise ValueError("No complete route table")
    if any(not isinstance(row, list) or len(row) != len(destinations) for row in durations):
        raise ValueError("Incomplete route rows")
    return [
        [
            math.ceil(x / 60)
            if isinstance(x, (int, float)) and math.isfinite(x) and x >= 0
            else None
            for x in row
        ]
        for row in durations
    ]


@server.tool(annotations=READ, structured_output=True)
def find_zabiha_food(
    latitude: float,
    longitude: float,
    visit_date: date,
    radius_miles: float = 8,
    limit: int = 4,
    estimate_drive: bool = False,
) -> FoodResult:
    """Find current HMS-certified restaurant branches near a public outing or map pin.
    Compare straight-line distance and certified products. Future opening hours are unverified.
    Matching runs locally. Set estimate_drive to send public place coordinates to OSRM
    for one-way drive estimates without traffic. Never pass a private home location for routing.
    """
    if not (
        -90 <= latitude <= 90
        and -180 <= longitude <= 180
        and 0 < radius_miles <= 100
        and 1 <= limit <= 20
    ):
        raise ValueError("Invalid coordinates, search radius (up to 100 miles), or limit (1–20).")
    matches = restaurants(fetch(HMS).text, latitude, longitude, visit_date, radius_miles)[:limit]
    route_note = "Drive estimates were not requested."
    if estimate_drive and matches:
        pins = [(latitude, longitude)] + [(r["latitude"], r["longitude"]) for r in matches]
        try:
            durations = drive_matrix(pins, [0], range(1, len(pins)))[0]
            for place, minutes in zip(matches, durations, strict=True):
                place["drive_minutes"] = minutes
            route_note = "OSRM estimate from outing to restaurant, one way, without live traffic."
        except (httpx2.HTTPError, KeyError, IndexError, TypeError, ValueError):
            route_note = "Drive estimates unavailable. Straight-line miles still shown."
    return {
        "checked_at": now().isoformat(),
        "visit_date": visit_date.isoformat(),
        "source": HMS,
        "distance_type": "straight line",
        "hours_on_visit_date": "unverified",
        "route_note": route_note,
        "restaurants": matches,
    }


class PlanResult(TypedDict):
    day: str
    calendar: CalendarResult
    outings: OutingResult
    options: list[dict[str, object]]
    meal_minutes: int
    food_notes: list[str]
    food_by_venue: list[dict[str, object]]
    travel: dict[str, str]


def checked_pin(pin):
    if pin is None:
        return None
    lat, lon = pin["latitude"], pin["longitude"]
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid map coordinates.")
    return (lat, lon)


@server.tool(annotations=READ, structured_output=True)
def compare_outing_plans(
    day: date,
    earliest: time = time(12),
    latest: time = time(14),
    minimum_minutes: int = 1,
    meal_minutes: int = 30,
    area: str = "Nassau County, NY",
    interest: str = "museum, library and parks",
    search_web: bool = True,
    departure_location: MapPin | None = None,
    return_location: MapPin | None = None,
    return_minutes: int | None = None,
) -> PlanResult:
    """Compare activities and an optional zabiha meal before the calendar deadline.
    Map pins go to the configured driving router. Use an approximate public landmark or supply
    a private return-time allowance in minutes instead. Supply both pins for a full round trip.
    Each result states which legs were counted. Times exclude live traffic and parking.
    """
    departure, destination = checked_pin(departure_location), checked_pin(return_location)
    if not 1 <= meal_minutes <= 180 or (
        return_minutes is not None and not 0 <= return_minutes <= 1440
    ):
        raise ValueError("Meal duration must be 1–180 minutes and return allowance 0–1440.")
    if destination and return_minutes is not None:
        raise ValueError("Choose a return location or a fixed return allowance.")
    calendar = find_free_windows(day, earliest, latest, minimum_minutes)
    outings = find_outings(
        day, interest=interest, area=area, search_web=search_web, include_details=True
    )
    travel = {
        "outbound": "routed" if departure else "not included",
        "return": "routed"
        if destination
        else "fixed allowance"
        if return_minutes is not None
        else "not included",
    }
    notes, receipts, options = [], [], []
    by_venue = {}
    for event in outings["scheduled"]:
        if usable_events(calendar, {"scheduled": [event]}):
            try:
                pin = checked_pin({k: float(event[k]) for k in ("latitude", "longitude")})
            except (ValueError, KeyError, TypeError):
                pin = None
            by_venue.setdefault(pin, []).append(event)
    for pin, events in by_venue.items():
        known_pin = pin is not None
        outbound = 0
        if departure:
            try:
                outbound = drive_matrix([departure, pin], [0], [1])[0][0] if known_pin else None
            except (httpx2.HTTPError, TypeError, ValueError):
                outbound = None
            if outbound is None:
                notes.append(
                    "A venue was omitted because the outbound drive could not be estimated."
                )
                continue
        candidates = usable_events(calendar, {"scheduled": events}, outbound)
        if not candidates:
            continue
        places = []
        if known_pin:
            try:
                food = find_zabiha_food(*pin, day, estimate_drive=True)
                receipts.append({**food, "origin": list(pin)})
                places = food["restaurants"]
                if "unavailable" in food["route_note"]:
                    notes.append(food["route_note"])
            except (httpx2.HTTPError, ValueError, KeyError, TypeError):
                notes.append("HMS directory unavailable for a venue.")
        backs = [return_minutes] * (1 + len(places))
        if destination and known_pin:
            pins = [pin] + [(p["latitude"], p["longitude"]) for p in places] + [destination]
            try:
                backs = [r[0] for r in drive_matrix(pins, range(len(pins) - 1), [len(pins) - 1])]
            except (httpx2.HTTPError, TypeError, ValueError):
                pass
        if destination and None in backs:
            notes.append(
                "A requested return route was unavailable. Only plans with a known return are included."
            )
        for candidate in candidates:
            option = fit_return(
                candidate, places, backs, meal_minutes, travel["return"] != "not included"
            )
            if option:
                option["outbound_minutes"] = outbound if departure else None
                options.append(option)
    options.sort(key=lambda o: o["plan_start"])
    return {
        "day": day.isoformat(),
        "calendar": calendar,
        "outings": outings,
        "options": options,
        "meal_minutes": meal_minutes,
        "food_notes": list(dict.fromkeys(notes)),
        "food_by_venue": receipts,
        "travel": travel,
    }


def _bearer_app(app, token: str):
    import hmac

    expected = f"Bearer {token}".encode()

    async def middleware(scope, receive, send):
        if scope["type"] == "http":
            given = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(given, expected):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"www-authenticate", b'Bearer realm="madad"'),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                return
        await app(scope, receive, send)

    return middleware


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Madad family MCP server (stdio or Streamable HTTP).")
    parser.add_argument("--http", action="store_true", help="Serve stateless Streamable HTTP with Bearer auth.")
    parser.add_argument("--host", default=os.environ.get("MADAD_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MADAD_MCP_PORT", "18792")))
    parser.add_argument(
        "--token-file",
        default=os.environ.get("MADAD_MCP_TOKEN_FILE", str(Path.home() / ".herald" / "madad-token")),
    )
    args = parser.parse_args(argv)
    if not args.http:
        server.run(transport="stdio")
        return
    import uvicorn
    from mcp.server.transport_security import TransportSecuritySettings

    token = Path(args.token_file).expanduser().read_text(encoding="utf-8").strip()
    if len(token) < 16:
        raise SystemExit(f"Bearer token in {args.token_file} must be at least 16 characters.")
    security = TransportSecuritySettings(
        allowed_hosts=[
            "127.0.0.1:*",
            "localhost:*",
            "100.74.146.52:*",
            "kunst-mac.tail6bb091.ts.net:*",
            "kunst-macbook.tail6bb091.ts.net:*",
        ],
        allowed_origins=[],
    )
    app = _bearer_app(
        server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security),
        token,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

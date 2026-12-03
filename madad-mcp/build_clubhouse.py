"""Publish just the kid-facing assets and projections into a dedicated Serve directory."""

import argparse
import asyncio
import json
import os
import sys
import subprocess
import time
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.request import urlopen
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from mcp import Client, StdioServerParameters

from preview import DEFAULT_OUTPUT, HERE, write_file


def calendar_view(path):
    raw = json.loads(path.read_text())
    zone = ZoneInfo(raw["timezone"])
    today = datetime.now(zone).date()
    first = max(raw["start_date"], today.isoformat())
    last = min(raw["end_date"], (today + timedelta(days=1)).isoformat())
    events = []
    for event in raw["events"]:
        if event.get("status") == "cancelled":
            continue
        start, end = event["start"], event["end"]
        timed = "T" in start
        if timed:
            day = datetime.fromisoformat(start).astimezone(zone).date().isoformat()
            end_day = (
                (
                    datetime.fromisoformat(end).astimezone(zone)
                    - timedelta(microseconds=1)
                )
                .date()
                .isoformat()
            )
        else:
            day = start
            end_day = (
                (datetime.fromisoformat(end) - timedelta(days=1)).date().isoformat()
            )
        if day <= last and end_day >= first and first <= last:
            events.append(
                {
                    "title": event["summary"],
                    "start": start,
                    "end": end,
                    "first": day,
                    "last": end_day,
                    "tentative": event.get("status") == "tentative",
                }
            )
    return {
        "first": first,
        "last": last,
        "zone": str(zone),
        "checked": raw["checked_at"],
        "events": events,
    }


async def build(output, calendar):
    # Only this directory is shared. The sibling MCP settings and source exports stay private.
    settings = DEFAULT_OUTPUT / "mcp-client.json"
    env = (
        json.loads(settings.read_text())["mcpServers"]["madad-mcp"].get("env", {})
        if settings.is_file()
        else {}
    )
    env = {**env, **os.environ, "FAMILY_CALENDAR": str(calendar.resolve())}
    params = StdioServerParameters(
        command=str(Path(sys.executable).with_name("madad-mcp")), args=[], env=env
    )
    async with Client(params) as client:
        resource = await client.read_resource("madad://clubhouse/ideas")
        data = json.loads(resource.contents[0].text)
    try:
        data["calendar"] = calendar_view(calendar)
    except (OSError, ValueError, KeyError, TypeError):
        data["calendar"] = None
    output.mkdir(mode=0o700, exist_ok=True, parents=True)
    assets = HERE / "clubhouse"
    font = HERE.parent / "python/reterminal/assets/fonts"
    for src in (
        *sorted(assets.glob("*")),
        *sorted(font.glob("Atkinson*.ttf")),
        font / "OFL.txt",
    ):
        dest = output / src.name
        payload = src.read_bytes()
        if not dest.is_file() or dest.read_bytes() != payload:
            with NamedTemporaryFile(dir=output, delete=False) as temp:
                try:
                    temp.write(payload)
                    temp.flush()
                    os.replace(temp.name, dest)
                finally:
                    Path(temp.name).unlink(missing_ok=True)
    write_file(
        output / "edition.json",
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
    )
    print(f"{len(data['ideas'])} family ideas · {output}")


def running(port):
    try:
        with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
            return json.load(response).get("service") == "madad-clubhouse"
    except (OSError, URLError, ValueError):
        return False


def ensure_server(output):
    port_file = output.parent / "clubhouse-port"
    port = int(port_file.read_text().strip()) if port_file.is_file() else 18797
    if not 1 <= port <= 65535:
        raise ValueError("Clubhouse port must be in the range 1–65535.")
    if running(port):
        return
    with (output.parent / "clubhouse-server.log").open("ab") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                str(HERE / "clubhouse_server.py"),
                "--port",
                str(port),
                "--output",
                str(output),
            ],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    for _ in range(24):
        if running(port):
            return
        if process.poll() is not None:
            break
        time.sleep(0.1)
    raise RuntimeError("Clubhouse did not start. Check clubhouse-server.log.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT.parent / "clubhouse-web"
    )
    parser.add_argument(
        "--calendar", type=Path, default=DEFAULT_OUTPUT.parent / "family-calendar.json"
    )
    parser.add_argument(
        "--ensure-server",
        action="store_true",
        help="Start the loopback feedback server if needed.",
    )
    args = parser.parse_args()
    asyncio.run(build(args.output.expanduser(), args.calendar.expanduser()))
    if args.ensure_server:
        ensure_server(args.output.expanduser().resolve())

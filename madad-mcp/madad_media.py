"""Read source-labelled Plex sessions and an optional local Netflix profile export."""

import csv
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from typing_extensions import TypedDict


def preview_plex_settings(client_config):
    if not client_config.is_file():
        return {}
    config = json.loads(client_config.read_text())["mcpServers"]["madad-mcp"]["env"]
    return {
        k: config[k]
        for k in ("MADAD_PLEX_URL", "MADAD_PLEX_TOKEN_FILE", "MADAD_PLEX_ACCOUNT_ID")
        if config.get(k)
    }


def credential_path():
    configured = os.environ.get("MADAD_PLEX_TOKEN_FILE")
    if configured:
        return Path(configured).expanduser()
    settings = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser()
    return settings / "madad-mcp/plex.json"


def server_origin(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Use the HTTP or HTTPS address of your Plex server.")
    if parsed.path.rstrip("/") not in {"", "/web", "/web/index.html"} or parsed.query:
        raise ValueError("Provide a Plex server address or its Web home URL.")
    return f"{parsed.scheme}://{parsed.netloc}"


def plex_get(url, token, client_id):
    # curl uses the system LAN transport. Secret headers are passed on stdin only.
    if not all(re.fullmatch(r"[A-Za-z0-9_.~-]+", s) for s in (token, client_id)):
        raise ValueError("Invalid Plex credentials.")
    binary = shutil.which("curl")
    if not binary:
        return "transport_unavailable", []
    headers = (
        f'header = "X-Plex-Token: {token}"\nheader = "X-Plex-Client-Identifier: {client_id}"\n'
    )
    command = [
        binary,
        "--disable",
        "--silent",
        "--noproxy",
        "*",
        "--max-time",
        "8",
        "--header",
        "Accept: application/json",
        "--config",
        "-",
        "--write-out",
        "\\n%{http_code}",
        "--url",
        url,
    ]
    try:
        result = subprocess.run(command, input=headers, capture_output=True, text=True, timeout=10)
        if result.returncode:
            return "unreachable", []
        body, status = result.stdout.rsplit("\n", 1)
        if status in {"401", "403"}:
            return ("sign_in_required" if status == "401" else "access_denied"), []
        if status != "200":
            return "unavailable", []
        container = json.loads(body)["MediaContainer"]
        rows = container.get("Metadata", [])
        if not isinstance(rows, list) or (not rows and container.get("size") != 0):
            raise ValueError("Invalid Plex response.")
        return "available", rows
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired):
        return "unavailable", []


def plex_rows(rows, account, history):
    entries = []
    for row in rows:
        if (
            not isinstance(row, dict)
            or row.get("type") not in {"episode", "movie"}
            or not isinstance(row.get("title"), str)
        ):
            continue
        user = row.get("User")
        viewer = (
            row.get("accountID") if history else user.get("id") if isinstance(user, dict) else None
        )
        if account and str(viewer) != account:
            continue
        record = {"source": "Plex", "title": row["title"], "type": row["type"]}
        if series := row.get("grandparentTitle"):
            record["series"] = series
        if history:
            try:
                record["viewed_at"] = datetime.fromtimestamp(
                    int(row["viewedAt"]), timezone.utc
                ).isoformat()
            except (TypeError, ValueError, OverflowError, KeyError, OSError):
                continue
        else:
            player = row.get("Player")
            record["state"] = (
                player.get("state", "unknown") if isinstance(player, dict) else "unknown"
            )
        entries.append(record)
    return entries


def plex_activity(limit):
    path = credential_path()
    url = os.environ.get("MADAD_PLEX_URL")
    account = os.environ.get("MADAD_PLEX_ACCOUNT_ID", "").strip()
    result = {
        "source": "Plex",
        "scope": "configured account" if account else "server-visible sessions",
        "current_status": "not_configured",
        "history_status": "not_configured",
        "current": [],
        "history": [],
    }
    try:
        if path.exists():
            if path.stat().st_mode & 0o077:
                raise ValueError("Credential file must be private.")
            saved = json.loads(path.read_text())
            stored = server_origin(saved["server"])
            origin = server_origin(url) if url else stored
            if stored != origin:
                raise ValueError("Different configured server.")
            token, client = saved["token"], saved["client_id"]
        else:
            status = "sign_in_required" if url else "not_configured"
            return {**result, "current_status": status, "history_status": status}
        if account and not account.isdecimal():
            raise ValueError("Invalid profile.")
        params = {
            "sort": "viewedAt:desc",
            "X-Plex-Container-Start": 0,
            "X-Plex-Container-Size": limit,
        }
        if account:
            params["accountID"] = account
        for key, endpoint in [
            ("current", "/status/sessions"),
            ("history", "/status/sessions/history/all?" + urlencode(params)),
        ]:
            status, rows = plex_get(origin + endpoint, token, client)
            result[key + "_status"] = status
            result[key] = plex_rows(rows, account, history=key == "history")[:limit]
    except (OSError, ValueError, KeyError, TypeError):
        return {
            **result,
            "current_status": "configuration_error",
            "history_status": "configuration_error",
        }
    return result


def netflix_activity(limit):
    path = os.environ.get("MADAD_NETFLIX_CSV")
    result = {"source": "Netflix", "status": "not_configured", "history": []}
    if not path:
        return result
    try:
        file = Path(path).expanduser()
        exported = datetime.fromtimestamp(file.stat().st_mtime, timezone.utc).isoformat()
        with file.open(encoding="utf-8-sig", newline="") as raw:
            reader = csv.DictReader(raw)
            if not {"Title", "Date"} <= set(reader.fieldnames or []):
                raise ValueError("Unrecognized CSV columns.")
            history = []
            for row in reader:
                title = (row["Title"] or "").strip()
                if title:
                    day = datetime.strptime(
                        row["Date"].strip(), os.environ.get("MADAD_NETFLIX_DATE_FORMAT", "%m/%d/%y")
                    ).date()
                    history.append(
                        {"source": "Netflix", "title": title, "viewed_on": day.isoformat()}
                    )
        history.sort(key=lambda row: row["viewed_on"], reverse=True)
        return {
            **result,
            "status": "available",
            "file_modified_at": exported,
            "history": history[:limit],
        }
    except (OSError, ValueError, TypeError, AttributeError, csv.Error):
        return {**result, "status": "unreadable_export"}


class MediaResult(TypedDict):
    checked_at: str
    plex: dict[str, object]
    netflix: dict[str, object]


def get_viewing_activity(limit: int = 12) -> MediaResult:
    """Read current Plex movie/TV playback and recent playback history. Optional Netflix profile
    CSV adds dated titles. History is evidence of playback; it does not establish completion.
    Each source reports access explicitly. Plex scope follows the configured server credentials."""
    if not 1 <= limit <= 100:
        raise ValueError("Use a limit from 1 to 100.")
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "plex": plex_activity(limit),
        "netflix": netflix_activity(limit),
    }

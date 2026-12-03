"""Link Madad MCP to a Plex account through Plex's own browser sign-in."""

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import httpx2

from madad_media import credential_path, plex_get, preview_plex_settings, server_origin


def report_access(status):
    if status == "available":
        print("Plex linked. Server playback access verified.")
    else:
        print(
            f"Plex sign-in saved. Server playback check: {status}. Run the command again to recheck access."
        )


def connect(server, path):
    origin = server_origin(server)
    path = path.expanduser()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    previous = json.loads(path.read_text()) if path.exists() else {}
    client_id = previous.get("client_id") or str(uuid4())
    if previous.get("server") == origin and previous.get("token"):
        status, _ = plex_get(origin + "/status/sessions", previous["token"], client_id)
        if status != "sign_in_required":
            report_access(status)
            return
    headers = {
        "Accept": "application/json",
        "X-Plex-Client-Identifier": client_id,
        "X-Plex-Product": "Madad MCP",
    }
    with httpx2.Client(base_url="https://plex.tv", headers=headers, timeout=15) as api:
        reply = api.post("/api/v2/pins", data={"strong": "true"})
        reply.raise_for_status()
        pin = reply.json()
        url = "https://app.plex.tv/auth#?" + urlencode(
            {"clientID": client_id, "code": pin["code"], "context[device][product]": "Madad MCP"}
        )
        print(
            "Open this Plex page to approve Madad MCP. Leave this command running.\n" + url,
            flush=True,
        )
        deadline = time.monotonic() + min(int(pin.get("expiresIn", 300)), 900)
        while time.monotonic() < deadline:
            time.sleep(2)
            reply = api.get(f"/api/v2/pins/{int(pin['id'])}", params={"code": pin["code"]})
            if reply.status_code == 404:
                break
            reply.raise_for_status()
            token = reply.json().get("authToken")
            if not token:
                continue
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
                try:
                    json.dump({"server": origin, "client_id": client_id, "token": token}, output)
                    output.flush()
                    os.replace(output.name, path)
                finally:
                    Path(output.name).unlink(missing_ok=True)
            status, _ = plex_get(origin + "/status/sessions", token, client_id)
            report_access(status)
            return
        raise ValueError("Sign-in expired.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default=os.environ.get("MADAD_PLEX_URL"))
    parser.add_argument(
        "--credential-file", type=Path, default=os.environ.get("MADAD_PLEX_TOKEN_FILE")
    )
    default_config = (
        Path(__file__).resolve().parent.parent / "artifacts/local/madad-mcp/mcp-client.json"
    )
    parser.add_argument("--client-config", type=Path, default=default_config)
    args = parser.parse_args()
    try:
        settings = preview_plex_settings(args.client_config)
    except (OSError, ValueError, TypeError, KeyError):
        parser.error("The local MCP client configuration is unreadable.")
    args.server = args.server or settings.get("MADAD_PLEX_URL")
    path = args.credential_file or Path(settings.get("MADAD_PLEX_TOKEN_FILE") or credential_path())
    if not args.server:
        parser.error("Set --server to the address of your Plex server.")
    try:
        connect(args.server, path)
    except ConnectionError as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        sys.exit("Sign-in cancelled.")
    except (OSError, ValueError, KeyError, TypeError, httpx2.HTTPError):
        sys.exit("Plex sign-in did not finish. Run the command again to retry.")

"""Private loopback server for the Clubhouse deck and its household preferences."""

import argparse
import json
import mimetypes
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
LOCAL = HERE.parent / "artifacts/local"
ADDITIONAL_ASSETS = {
    "edition.json",
    "AtkinsonHyperlegible-Regular.ttf",
    "AtkinsonHyperlegible-Bold.ttf",
    "OFL.txt",
}
REASONS = {"", "Not my thing", "Too far", "Already tried it", "Too tricky"}


class Picks:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS picks (
                picker TEXT NOT NULL, idea TEXT NOT NULL, status TEXT NOT NULL,
                passes INTEGER NOT NULL, day TEXT NOT NULL, reason TEXT NOT NULL,
                PRIMARY KEY(picker, idea))""")

    def read(self, picker):
        with closing(sqlite3.connect(self.path)) as db:
            return {
                idea: {"status": status, "day": day, "reason": reason}
                for idea, status, day, reason in db.execute(
                    "SELECT idea,status,day,reason FROM picks WHERE picker=?", (picker,)
                )
            }

    def change(self, picker, idea, action, today, reason=""):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT status,passes,day FROM picks WHERE picker=? AND idea=?",
                (picker, idea),
            ).fetchone()
            status, passes, day = old or ("new", 0, "")
            if action == "reset":
                db.execute(
                    "DELETE FROM picks WHERE picker=? AND idea=?", (picker, idea)
                )
                return "new"
            if action == "pass" and status in {"new", "later", "ask"} and today != day:
                passes += 1
                status = "ask" if passes >= 2 else "later"
            elif action == "like":
                status = "liked"
            elif action == "hide":
                status = "hidden"
            elif action == "later" and status == "ask":
                status, passes = "later", 1
            else:
                return status
            db.execute(
                "INSERT OR REPLACE INTO picks VALUES (?,?,?,?,?,?)",
                (
                    picker,
                    idea,
                    status,
                    passes,
                    today,
                    reason if action == "hide" else "",
                ),
            )
            return status


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", content_type="application/json", head=False):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def route(self):
        path = urlsplit(self.path).path
        return (
            path.removeprefix("/clubhouse") if path.startswith("/clubhouse/") else path
        )

    def clock(self):
        return datetime.now(ZoneInfo(self.server.zone)).date().isoformat()

    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        path = self.route()
        if path == "/clubhouse":
            self.send_response(HTTPStatus.PERMANENT_REDIRECT)
            self.send_header("Location", "/clubhouse/")
            self.end_headers()
            return
        if path == "/health":
            return self.reply(200, b'{"service":"madad-clubhouse"}', head=head)
        if path == "/api/picks":
            picker = parse_qs(urlsplit(self.path).query).get("picker", ["Together"])[0]
            if picker not in self.server.current_players():
                return self.reply(400, head=head)
            data = {
                "picker": picker,
                "players": self.server.current_players(),
                "day": self.clock(),
                "picks": self.server.picks.read(picker),
            }
            return self.reply(200, json.dumps(data).encode(), head=head)
        name = "index.html" if path == "/" else path.removeprefix("/")
        if name not in ADDITIONAL_ASSETS and not (
            Path(name).name == name
            and not name.startswith(".")
            and (HERE / "clubhouse" / name).is_file()
        ):
            return self.reply(404, head=head)
        try:
            payload = (self.server.output / name).read_bytes()
        except OSError:
            return self.reply(503, head=head)
        self.reply(
            200,
            payload,
            mimetypes.guess_type(name)[0] or "application/octet-stream",
            head=head,
        )

    def do_POST(self):
        if self.route() != "/api/picks":
            return self.reply(404)
        origin = self.headers.get("Origin")
        hosts = {self.headers.get("Host"), self.headers.get("X-Forwarded-Host")}
        if (origin and urlsplit(origin).netloc not in hosts) or self.headers.get(
            "Sec-Fetch-Site"
        ) == "cross-site":
            return self.reply(403)
        if self.headers.get_content_type() != "application/json":
            return self.reply(415)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 2048:
                return self.reply(400)
            data = json.loads(self.rfile.read(size))
            picker, idea, action = (data[key] for key in ("picker", "idea", "action"))
            reason = data.get("reason", "")
            if (
                picker not in self.server.current_players()
                or reason not in REASONS
                or action not in {"pass", "like", "hide", "later", "reset"}
            ):
                return self.reply(400)
            edition = json.loads((self.server.output / "edition.json").read_text())
            if idea not in {row["id"] for row in edition["ideas"]}:
                return self.reply(404)
            day = self.clock()
            status = self.server.picks.change(picker, idea, action, day, reason)
            self.server.sync_at_home()
        except (ValueError, KeyError, TypeError):
            return self.reply(400)
        except (OSError, sqlite3.Error):
            return self.reply(503)
        self.reply(
            200,
            json.dumps(
                {"status": status, "day": day, "picks": self.server.picks.read(picker)}
            ).encode(),
        )


class _ClubhouseServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32
    socket_timeout = 10.0

    def get_request(self):
        request, client_address = super().get_request()
        request.settimeout(self.socket_timeout)
        return request, client_address

    def current_players(self):
        path = getattr(self, "players_path", None)
        if path and path.is_file():
            try:
                loaded = json.loads(path.read_text())
                if isinstance(loaded, list):
                    return list(dict.fromkeys(["Together", *[str(p) for p in loaded if isinstance(p, str) and p]]))
            except (OSError, ValueError):
                pass
        return self.players

    def sync_at_home(self):
        """Immediately reflect Clubhouse likes/hides into at-home.json so FSEvents re-renders."""
        at_home = getattr(self, "at_home_path", None)
        if not at_home or not at_home.is_file():
            return
        try:
            from madad_saved import card as clubhouse_card, load_clubhouse_preferences

            liked_ids, hidden_ids = load_clubhouse_preferences(self.picks.path)
            payload = json.loads(at_home.read_text())
            raw_cards = payload.get("activities")
            if not isinstance(raw_cards, list):
                return
            updated = []
            for item in raw_cards:
                if not isinstance(item, dict) or not item.get("title"):
                    continue
                idea_id = clubhouse_card("make", item["title"], "", "")["id"]
                if idea_id in hidden_ids:
                    continue
                row = {k: v for k, v in item.items() if k != "clubhouse_liked"}
                if idea_id in liked_ids:
                    row["clubhouse_liked"] = True
                updated.append(row)
            if updated:
                payload["activities"] = updated
            tmp = at_home.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False))
            os.replace(tmp, at_home)
        except (OSError, ValueError, ImportError):
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18797)
    parser.add_argument("--output", type=Path, default=LOCAL / "clubhouse-web")
    parser.add_argument("--state", type=Path, default=LOCAL / "clubhouse-picks.sqlite3")
    parser.add_argument(
        "--players", type=Path, default=LOCAL / "clubhouse-players.json"
    )
    args = parser.parse_args()
    os.umask(0o077)
    server = _ClubhouseServer(("127.0.0.1", args.port), Handler)
    server.output = args.output
    server.picks = Picks(args.state)
    server.players_path = args.players
    server.at_home_path = LOCAL / "madad-mcp/at-home.json"
    players = json.loads(args.players.read_text()) if args.players.exists() else []
    server.players = list(dict.fromkeys(["Together", *players]))
    edition = json.loads((args.output / "edition.json").read_text())
    server.zone = (edition.get("calendar") or {}).get("zone", "America/New_York")
    server.serve_forever()


if __name__ == "__main__":
    main()

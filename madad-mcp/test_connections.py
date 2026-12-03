import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from madad_media import get_viewing_activity, plex_get, server_origin
from madad_planning import fit_return, usable_events
from madad_wiki import outline, source_file


class ConnectedSources(TestCase):
    def test_plex_origin_and_credentials_bound_to_server(self):
        self.assertEqual(
            server_origin("http://localhost:32400/web/index.html#!/"), "http://localhost:32400"
        )
        for invalid in (
            "ftp://localhost",
            "https://name:secret@host",
            "https://host/library?token=hidden",
        ):
            with self.assertRaises(ValueError):
                server_origin(invalid)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "credential.json"
            path.write_text(
                json.dumps(
                    {"server": "https://one.example", "token": "secret", "client_id": "client"}
                )
            )
            path.chmod(0o600)
            with (
                patch.dict(
                    os.environ,
                    {"MADAD_PLEX_TOKEN_FILE": str(path), "MADAD_PLEX_URL": "https://two.example"},
                    clear=True,
                ),
                patch("madad_media.plex_get") as get,
            ):
                self.assertEqual(
                    get_viewing_activity()["plex"]["history_status"], "configuration_error"
                )
                get.assert_not_called()

    def test_plex_transports_secret_in_stdin_and_reports_failed_source(self):
        with (
            patch("madad_media.shutil.which", return_value="/usr/bin/curl"),
            patch("madad_media.subprocess.run") as run,
        ):
            run.return_value = SimpleNamespace(
                returncode=0, stdout='{"MediaContainer":{"size":0}}\n200'
            )
            self.assertEqual(
                plex_get("https://example/status/sessions", "PrivateToken", "client"),
                ("available", []),
            )
            self.assertNotIn("PrivateToken", str(run.call_args.args))
            self.assertIn("PrivateToken", run.call_args.kwargs["input"])
            run.return_value.stdout = "Denied\n403"
            self.assertEqual(
                plex_get("https://example/status/sessions", "PrivateToken", "client")[0],
                "access_denied",
            )

    def test_plex_projects_filtered_playback_and_keeps_history_sources_distinct(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "credential.json"
            path.write_text('{"server":"https://example", "token":"secret", "client_id":"client"}')
            path.chmod(0o600)
            export = Path(tmp) / "history.csv"
            export.write_text('Title,Date\nOther film,10/12/26\n"A, B",11/01/26\n')
            current = {
                "type": "episode",
                "title": "Pilot",
                "grandparentTitle": "Series",
                "User": {"id": "2", "title": "personal"},
                "Player": {"state": "paused", "address": "PRIVATE"},
            }
            past = {"type": "movie", "title": "Example", "viewedAt": 1700000000, "accountID": 2}
            with (
                patch.dict(
                    os.environ,
                    {
                        "MADAD_PLEX_TOKEN_FILE": str(path),
                        "MADAD_PLEX_ACCOUNT_ID": "2",
                        "MADAD_NETFLIX_CSV": str(export),
                    },
                    clear=True,
                ),
                patch(
                    "madad_media.plex_get",
                    side_effect=[
                        ("available", [current, {**current, "User": {"id": "3"}}]),
                        ("available", [past, {**past, "accountID": 3}]),
                    ],
                ) as get,
            ):
                result = get_viewing_activity(1)
                self.assertIn("accountID=2", get.call_args.args[0])
            self.assertEqual(
                result["plex"]["current"],
                [
                    {
                        "type": "episode",
                        "source": "Plex",
                        "title": "Pilot",
                        "series": "Series",
                        "state": "paused",
                    }
                ],
            )
            self.assertEqual([r["title"] for r in result["plex"]["history"]], ["Example"])
            self.assertEqual(
                result["netflix"]["history"],
                [{"source": "Netflix", "title": "A, B", "viewed_on": "2026-11-01"}],
            )
            self.assertNotIn("PRIVATE", str(result))

    def test_return_budget_including_meal_and_unknown_leg(self):
        event = {"plan_end": "2030-04-20T12:10:00", "window_end": "2030-04-20T13:00:00"}
        place = {"drive_minutes": 10}
        exact = fit_return(event, [place], [51, 10], 30, True)
        self.assertFalse(exact["session_only_fits"])
        self.assertEqual(exact["meal_options"][0]["slack_minutes"], 0)
        self.assertEqual(exact["meal_options"][0]["finish_at"], event["window_end"])
        self.assertIsNone(fit_return(event, [place], [51, 11], 30, True))
        self.assertIsNone(fit_return(event, [place], [None, None], 30, True))
        self.assertEqual(fit_return(event, [place], [5, None], 30, True)["meal_options"], [])

    def test_outbound_applies_to_each_window(self):
        windows = [
            {"start": "2030-01-01T12:00", "end": "2030-01-01T12:35"},
            {"start": "2030-01-01T13:00", "end": "2030-01-01T13:45"},
        ]
        fixed = {
            "start": "2030-01-01T12:00",
            "end": "2030-01-01T14:00",
            "drop_in": True,
            "visit_minutes": 30,
        }
        options = usable_events({"windows": windows}, {"scheduled": [fixed]}, outbound_minutes=10)
        self.assertEqual([row["plan_start"] for row in options], ["2030-01-01T13:10:00"])

    def test_wiki_allowlist_and_duplicate_headings(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "wiki"
            root.mkdir()
            config = Path(tmp) / "topics.json"
            config.write_text('{"school":["reading"]}')
            (root / "reading.md").symlink_to(config)
            with patch.dict(
                os.environ, {"MADAD_FAMILY_WIKI": str(root), "MADAD_WIKI_TOPICS": str(config)}
            ):
                for page in ("reading", "../topics", "unlisted"):
                    with self.assertRaises(ValueError):
                        source_file(page)
        rows = outline(
            "page",
            "---\nprivate: contents\n---\n# Title\n## Read\nOne\n```\n## inside code\n```\n## Read\nTwo",
        )
        self.assertEqual([r["slug"] for r in rows], ["title", "read", "read-2"])
        self.assertNotIn("private", str(rows))

    def test_plex_sign_in_persists_through_lan_failure(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from plex_connect import connect

        for status in ("available", "access_denied", "unreachable"):
            with (
                self.subTest(status=status),
                TemporaryDirectory() as tmp,
                patch("plex_connect.httpx2.Client") as client,
                patch("plex_connect.plex_get", return_value=(status, [])),
                patch("plex_connect.time.sleep"),
                redirect_stdout(StringIO()) as printed,
            ):
                auth = client.return_value.__enter__.return_value
                auth.post.return_value.json.return_value = {
                    "id": 7,
                    "code": "test-code",
                    "expiresIn": 5,
                }
                auth.get.return_value.json.return_value = {"authToken": "test-secret"}
                path = Path(tmp) / "private/plex.json"
                connect("https://lan.example/web/", path)
                self.assertEqual(json.loads(path.read_text())["token"], "test-secret")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                connect("https://lan.example/web/", path)
                self.assertEqual(auth.post.call_count, 1)
                self.assertIn("app.plex.tv/auth", printed.getvalue())
                self.assertNotIn("test-secret", printed.getvalue())

    def test_only_account_scoped_history_reaches_the_shared_screen(self):
        from preview import home_projection

        activities = {"activities": [], "checked_at": "2026-07-01"}
        plex = {
            "scope": "server-visible sessions",
            "history_status": "available",
            "history": [{"title": "Shared title", "viewed_at": "2026-07-01T14:00:00+00:00"}],
        }
        self.assertNotIn("recent_plex", home_projection(activities, {"plex": plex}))
        plex["scope"] = "configured account"
        self.assertEqual(
            home_projection(activities, {"plex": plex})["recent_plex"]["title"], "Shared title"
        )

    def test_refresh_follows_calendar_changes_expiry_and_new_day(self):
        from datetime import datetime, timedelta
        from preview import next_search_days, refresh_due

        now = datetime.fromisoformat("2026-11-23T15:30:00-05:00")
        self.assertEqual(len(next_search_days(now.date())), 7)
        self.assertEqual(next_search_days(now.date(), now.date()), [now.date()])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "edition.json"
            record = {
                "calendar_signature": "original",
                "checked_at": now.isoformat(),
                "options": [{"plan_start": (now + timedelta(hours=1)).isoformat()}],
            }
            path.write_text(json.dumps(record))
            self.assertFalse(refresh_due(path, "original", now))
            self.assertTrue(refresh_due(path, "changed", now))
            self.assertTrue(refresh_due(path, "original", now + timedelta(hours=1)))
            self.assertTrue(refresh_due(path, "original", now + timedelta(days=1)))

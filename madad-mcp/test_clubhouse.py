import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from build_clubhouse import calendar_view
from clubhouse_server import Picks
from madad_display import get_display_status
from madad_saved import card, load_clubhouse_preferences, tagged_captures
from preview import home_projection


class ClubhouseTests(TestCase):
    def test_pass_is_once_per_day_per_picker_and_hide_is_reversible(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "picks.sqlite3"
            store = Picks(path)

            def change(action, day, reason=""):
                return store.change("Red", "walk", action, f"2030-01-{day:02d}", reason)

            self.assertEqual(change("pass", 1), "later")
            self.assertEqual(change("pass", 1), "later")
            self.assertEqual(change("pass", 2), "ask")
            self.assertEqual(change("later", 2), "later")
            self.assertEqual(change("pass", 2), "later")
            self.assertEqual(change("pass", 3), "ask")
            self.assertEqual(change("hide", 3, "Too far"), "hidden")
            self.assertEqual(change("pass", 4), "hidden")
            self.assertEqual(Picks(path).read("Red")["walk"]["reason"], "Too far")
            self.assertEqual(store.read("Blue"), {})
            self.assertEqual(
                store.change("Blue", "walk", "like", "2030-01-04"), "liked"
            )
            self.assertEqual(change("reset", 4), "new")
            self.assertEqual(store.read("Red"), {})
            self.assertEqual(store.read("Blue")["walk"]["status"], "liked")

    def test_only_explicitly_family_routed_drop_links_with_distinct_ids(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for i, note in enumerate(
                [
                    "family",
                    "family: A walk",
                    "#family Pizza",
                    "family medical",
                    "familytree",
                    "private",
                ]
            ):
                dest = root / str(i)
                dest.mkdir()
                fields = {
                    "note": note,
                    "source_type": "link",
                    "title": "Same site",
                    "url": f"https://example.org/{i}",
                }
                (dest / "capture.md").write_text(
                    "---\n"
                    + "".join(f"{k}: {json.dumps(v)}\n" for k, v in fields.items())
                    + "---\nPRIVATE RAW TEXT"
                )
            results = list(tagged_captures(root))
            self.assertEqual(len({r["id"] for r in results}), 3)
            self.assertEqual(
                {r["detail"] for r in results},
                {"A walk", "Pizza", "A link saved for the family."},
            )
            self.assertNotIn("PRIVATE RAW", str(results))

    def test_calendar_projection_only_includes_needed_fields_and_days(self):
        today = datetime.now(timezone.utc).date()
        tomorrow = today + timedelta(days=1)
        later = today + timedelta(days=7)
        event = {
            "summary": "Park",
            "id": "private-id",
            "location": "private-address",
            "start": today.isoformat(),
            "end": tomorrow.isoformat(),
            "status": "confirmed",
        }
        with TemporaryDirectory() as folder:
            path = Path(folder) / "calendar.json"
            path.write_text(
                json.dumps(
                    {
                        "timezone": "UTC",
                        "checked_at": datetime.now(timezone.utc).isoformat(),
                        "start_date": today.isoformat(),
                        "end_date": later.isoformat(),
                        "events": [
                            event,
                            {**event, "status": "cancelled"},
                            {
                                **event,
                                "start": later.isoformat(),
                                "end": (later + timedelta(days=1)).isoformat(),
                            },
                        ],
                    }
                )
            )
            projected = calendar_view(path)
            self.assertEqual(len(projected["events"]), 1)
            self.assertEqual(projected["events"][0]["last"], today.isoformat())
            self.assertNotIn("private", str(projected))

    def test_clubhouse_preferences_filter_and_prioritize_home_projection(self):
        with TemporaryDirectory() as folder:
            db = Path(folder) / "picks.sqlite3"
            store = Picks(db)
            liked_id = card("make", "Paper planes", "", "")["id"]
            hidden_id = card("make", "Boring task", "", "")["id"]
            store.change("Together", liked_id, "like", "2030-01-01")
            store.change("Red", hidden_id, "hide", "2030-01-01", "Not my thing")

            liked, hidden = load_clubhouse_preferences(db)
            self.assertIn(liked_id, liked)
            self.assertIn(hidden_id, hidden)

            activities = {
                "checked_at": "2030-01-01T12:00:00Z",
                "activities": [
                    {"kind": "activity", "title": "Paper planes", "minutes": 15, "help": "solo", "instruction": "Fold."},
                    {"kind": "activity", "title": "Boring task", "minutes": 10, "help": "solo", "instruction": "Skip."},
                ],
            }
            media = {"plex": {"scope": "none", "history_status": "unavailable", "history": []}}
            projected = home_projection(activities, media, liked_ids=liked, hidden_ids=hidden)
            titles = [a["title"] for a in projected["activities"]]
            self.assertEqual(titles, ["Paper planes"])
            self.assertTrue(projected["activities"][0].get("clubhouse_liked"))

    def test_display_status_reports_ok_warning_error_and_unreachable(self):
        healthy = {
            "delivery_status": "stored",
            "receipt_age_s": 120.0,
            "rendered_at": "2030-01-01T12:00:00+00:00",
            "last_receipt": {
                "current_page": 0,
                "battery_mv": 4050,
                "rssi": -55,
                "firmware_version": "local-dev",
                "build_sha": "abc123",
            },
            "sources": [{"path": "/tmp/cal.json", "exists": True, "checked_at": "2030-01-01T12:00:00Z"}],
        }
        with patch("madad_display._fetch_health", return_value=healthy):
            res = get_display_status("http://127.0.0.1:8765")
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["battery_mv"], 4050)
            self.assertEqual(res["errors"], [])

        low_batt = {**healthy, "last_receipt": {**healthy["last_receipt"], "battery_mv": 3300}}
        with patch("madad_display._fetch_health", return_value=low_batt):
            res = get_display_status("http://127.0.0.1:8765")
            self.assertEqual(res["status"], "warning")
            self.assertTrue(any("battery" in w.lower() for w in res["warnings"]))

        stale = {**healthy, "delivery_status": "stale", "render_error": "boom"}
        with patch("madad_display._fetch_health", return_value=stale):
            res = get_display_status("http://127.0.0.1:8765")
            self.assertEqual(res["status"], "error")
            self.assertEqual(len(res["errors"]), 2)

        with patch("madad_display._fetch_health", side_effect=OSError("refused")):
            res = get_display_status("http://127.0.0.1:8765")
            self.assertEqual(res["status"], "unreachable")
            self.assertEqual(res["delivery_status"], None)

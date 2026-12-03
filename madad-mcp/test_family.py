from datetime import date, datetime, time, timezone
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

import madad_mcp as server
from madad_planning import usable_events

DAY = date(2030, 1, 5)
NOW = datetime(2030, 1, 3, 12, tzinfo=timezone.utc)


class FamilySearchTests(TestCase):
    def calendar(self, events, day=DAY):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "calendar.json"
            path.write_text(
                json.dumps(
                    {
                        "timezone": "America/New_York",
                        "checked_at": NOW.isoformat(),
                        "start_date": DAY.isoformat(),
                        "end_date": DAY.isoformat(),
                        "events": events,
                    }
                )
            )
            with (
                patch.dict("os.environ", FAMILY_CALENDAR=str(path)),
                patch.object(server, "now", return_value=NOW),
            ):
                return server.find_free_windows(day, time(9), time(15), 60)

    def test_overlaps_zones_and_cancellations(self):
        result = self.calendar(
            [
                {"start": "2030-01-05T15:00:00Z", "end": "2030-01-05T17:00:00Z"},
                {"start": "2030-01-05T11:00:00-05:00", "end": "2030-01-05T13:00:00-05:00"},
                {"start": "2030-01-05", "status": "cancelled"},
            ]
        )
        self.assertEqual([60, 120], [w["minutes"] for w in result["windows"]])
        self.assertEqual(result["windows"][1]["start"], "2030-01-05T13:00:00-05:00")

    def test_uncovered_all_day_and_unknown_end(self):
        for events, day in [
            ([], date(2030, 1, 6)),
            ([{"start": "2030-01-05", "end": "2030-01-06"}], DAY),
            ([{"start": "2030-01-05T11:00:00-05:00"}], DAY),
        ]:
            result = self.calendar(events, day)
            self.assertNotEqual(result["coverage"], "covered")
            self.assertEqual(result["windows"], [])

    def test_starts_before_export_and_ends_at_midnight(self):
        result = self.calendar(
            [
                {"start": "2030-01-04", "end": "2030-01-05"},
                {"start": "2030-01-04T23:00:00-05:00", "end": "2030-01-05T10:00:00-05:00"},
            ]
        )
        self.assertEqual([300], [w["minutes"] for w in result["windows"]])

    def test_certificate_expiry_status_scope_and_radius(self):
        base = {
            "Name": "Cafe",
            "Address": "Main St",
            "CityName": "Town",
            "StatusName": "Certified",
            "Expires": str(DAY),
            "Latitude": "40",
            "Longitude": "-73",
            "Category": "Restaurants",
            "Products": [{"Product": {"Name": "Chicken"}}],
        }
        rows = [
            base,
            {**base, "Name": "Expired", "Expires": "2030-01-04"},
            {**base, "StatusName": "Cancelled"},
            {**base, "Category": "Retail Store"},
            {**base, "Latitude": 35},
            {**base, "Expires": None},
        ]
        page = '<input id="Map_Hidden" value="' + escape(json.dumps(rows), quote=True) + '">'
        with patch.object(server, "now", return_value=NOW):
            result = server.restaurants(page, 40, -73, DAY, 7)
        self.assertEqual([(r["name"], r["products"]) for r in result], [("Cafe", ["Chicken"])])

    def test_exact_session_versus_drop_in(self):
        opens = "2030-01-05T12:00:00-05:00"
        closes = "2030-01-05T14:00:00-05:00"
        event = {"start": opens, "end": closes}
        options = usable_events(
            {"windows": [{"start": "2030-01-05T13:00:00-05:00", "end": closes}]},
            {"scheduled": [event, {**event, "drop_in": True, "visit_minutes": 10}]},
        )
        self.assertEqual(len(options), 1)
        self.assertEqual(options[0]["plan_end"], "2030-01-05T13:10:00-05:00")

    def test_missing_sources_are_reported_separately_from_no_results(self):
        with (
            patch.object(server, "museum_schedule", side_effect=ValueError("Invalid date")),
            patch.object(server, "treg_leads", side_effect=OSError()),
            patch.dict("os.environ", clear=True),
        ):
            result = server.find_outings(DAY)
        self.assertEqual(set(result["source_errors"]), {"museum", "treg"})
        self.assertEqual(result["scheduled"], [])

    def test_no_local_calendar_details_forwarded(self):
        result = self.calendar(
            [
                {
                    "summary": "Private class",
                    "location": "Private address",
                    "start": "2030-01-05T14:00:00-05:00",
                    "end": "2030-01-05T15:00:00-05:00",
                }
            ]
        )
        self.assertNotIn("Private", json.dumps(result))

    def test_search_hit_needs_the_librarys_own_date_and_status(self):
        url = "https://greatnecklibrary.libcal.com/event/123"
        event = {
            "@type": "Event",
            "name": "Board games",
            "eventStatus": "EventScheduled",
            "eventAttendanceMode": "OfflineEventAttendanceMode",
            "startDate": "2030-01-05T11:00:00-05:00",
            "endDate": "2030-01-05T12:00:00-05:00",
        }

        def page(record):
            return SimpleNamespace(
                text=f'<script type="application/ld+json">{json.dumps(record)}</script>'
            )

        with patch.object(server, "fetch", return_value=page(event)):
            self.assertEqual(server.library_session(url, DAY)["title"], "Board games")
            self.assertIsNone(server.library_session(url, date(2030, 1, 6)))
        with patch.object(
            server, "fetch", return_value=page({**event, "eventStatus": "EventCancelled"})
        ):
            self.assertIsNone(server.library_session(url, DAY))
        with patch.object(server, "fetch") as fetch:
            self.assertIsNone(server.library_session("https://example.com/event/123", DAY))
            fetch.assert_not_called()


if __name__ == "__main__":
    main()

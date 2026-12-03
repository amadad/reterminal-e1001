"""Snapshot tests for the kitchen-display renderers.

Each renderer is pure: markdown → PIL.Image (1-bit, 800x480). We freeze a
fixture file at a known mtime, render it, hash the raw bitmap, and compare
against a stored hash. This catches:

- Layout drift when one renderer is changed and silently affects how we
  expect the others to look.
- Accidental non-determinism (timestamp leakage, locale-dependent format).
- Regressions from refactors of the shared `render/kitchen.py` helpers.

To regenerate goldens after an intentional layout change:

    RETERMINAL_UPDATE_GOLDEN=1 uv run --extra dev pytest -q tests/test_renderer_snapshots.py

Then commit `tests/fixtures/kitchen_renderer_goldens.json` alongside the
renderer change so the snapshot pin moves in the same commit.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime
from pathlib import Path

import pytest

from reterminal.encoding import pil_to_raw
from reterminal.family import (
    events_for,
    parse_activities,
    parse_calendar,
    parse_camps,
    parse_missions,
)
from reterminal.providers.activities import render_activities
from reterminal.providers.calendar import render_calendar
from reterminal.providers.camps import render_camps
from reterminal.providers.comingup import render_comingup
from reterminal.providers.events import render_events
from reterminal.providers.features import parse_quest, parse_trip, render_quest, render_trip
from reterminal.providers.missions import render_missions
from reterminal.render.kitchen import FONT_FILES, draw_source_stamp


GOLDENS_FILE = Path(__file__).parent / "fixtures" / "kitchen_renderer_goldens.json"
FROZEN_MTIME = datetime(2026, 5, 5, 9, 0, 0).timestamp()
FROZEN_TODAY = date(2026, 5, 5)


CALENDAR_FIXTURE = """\
# Today

## 2026-05-05 Tue

- 9:30am Piano [@kid1]
- 12:00pm Family lunch
- 4:00pm Baseball practice (Ammar)

## 2026-05-06 Wed

- 7:50am Play Group (Laila)
- 4:45pm Ballet (Laila)

## Notes

ignored.
"""

MISSIONS_FIXTURE = """\
# Missions

## Active

### Laila
kind: project
title: STEAM Fair
progress: 1 / 4 weeks
next: pick a problem

### Ammar
kind: habit
title: Reading
progress: 7 days
streak: 1 1 1 1 1 1 1
next: read a chapter

### Noora
kind: milestone
title: Standing up
progress: 0 / 3
next: pull up on couch

### Hasan
kind: goal
title: Soccer goals
progress: 3 / 10
next: practice shots
"""

EVENTS_FIXTURE = """\
# Events

## Upcoming

- 2026-05-16 Cradle Con [event]
- 2026-05-22 Maryland [trip]
- 2026-06-13 Recital [performance]
- 2026-06-19 Great Wolf Lodge [trip]
- 2026-06-26 Last day of school [school]
"""

ACTIVITIES_FIXTURE = """\
# Activities

## Recent

- 2026-04-24 The Princess Bride [movie]
- 2026-04-18 The Fifth Element [movie]
- 2026-04-17 Honey I Shrunk the Kids [movie]

## Queue

- Stranger Things: Tales from '85 [series]
- Back to the Future [movie]
"""

CAMPS_FIXTURE = """\
| Week   | Ammar + Hasan (together)    | Laila     | Notes        |
| ------ | --------------------------- | --------- | ------------ |
| Jun 29 | 🏖️ Maryland                 | —         |              |
| Jul 06 | CoderSchool: Indy 3D 🏎️     | Camp Rock | $649 × 2     |
| Jul 27 | ⛵ Sailing                   | Camp Rock | 2,995        |
"""

QUEST_FIXTURE = """\
## Kitchen Display
- **Title:** The One-Change Challenge
- **Deck:** Make it. Test it. Change one thing.
- **Spark:** Draw a machine with one moving part.
- **Build:** Make something, test it, and change one thing.
- **Guide:** Teach someone why your change worked.
- **Dinner:** What changed after testing?
- **Valid until:** 2026-07-26
"""

TRIP_FIXTURE = """\
## Kitchen Display
- **Title:** Yellowstone
- **Dates:** Aug 24–30
- **Starts:** 2026-08-24
- **Route:** Jackson | Teton | Yellowstone | Gardiner
- **Next:** Verify family lodging by Jul 29.
- **Rule:** One anchor. One optional add-on. Protect the reset.
- **Reviewed:** 2026-07-10
"""


def test_renderer_fonts_are_bundled():
    assert all(path.is_file() for path in FONT_FILES.values())


def _digest(image) -> str:
    return hashlib.sha256(pil_to_raw(image)).hexdigest()


def _check_or_update(name: str, image) -> None:
    digest = _digest(image)
    goldens: dict[str, str] = {}
    if GOLDENS_FILE.exists():
        goldens = json.loads(GOLDENS_FILE.read_text())
    if os.environ.get("RETERMINAL_UPDATE_GOLDEN"):
        goldens[name] = digest
        GOLDENS_FILE.parent.mkdir(parents=True, exist_ok=True)
        GOLDENS_FILE.write_text(json.dumps(goldens, indent=2, sort_keys=True) + "\n")
        return
    expected = goldens.get(name)
    assert expected is not None, (
        f"No golden for {name!r}. Regenerate with "
        f"RETERMINAL_UPDATE_GOLDEN=1 pytest tests/test_renderer_snapshots.py"
    )
    assert digest == expected, (
        f"Renderer {name!r} drifted: got {digest}, expected {expected}. "
        f"If intentional, regenerate with RETERMINAL_UPDATE_GOLDEN=1."
    )


def _write_frozen(path: Path, body: str) -> Path:
    path.write_text(body)
    os.utime(path, (FROZEN_MTIME, FROZEN_MTIME))
    return path


def test_calendar_render_snapshot(tmp_path: Path):
    from datetime import timedelta

    md = _write_frozen(tmp_path / "calendar.md", CALENDAR_FIXTURE)
    parsed = parse_calendar(md)
    image = render_calendar(
        events_for(parsed, FROZEN_TODAY),
        events_for(parsed, FROZEN_TODAY + timedelta(days=1)),
        today=FROZEN_TODAY,
        source_path=md,
        dropped=parsed.dropped,
    )
    _check_or_update("calendar", image)


@pytest.mark.parametrize("view", ["week", "next", "weekend", "prepare"])
def test_calendar_agenda_snapshot(tmp_path: Path, view):
    from reterminal.family.agenda import calendar_days, upcoming_events, weekend_start
    from reterminal.render.agenda import render_next, render_week, render_weekend, render_prepare

    md = _write_frozen(tmp_path / "calendar.md", CALENDAR_FIXTURE + "\n## 2026-05-09 Sat\n- 10:00am Park\n\n## 2026-05-10 Sun\n")
    parsed = parse_calendar(md)
    now = datetime(2026, 5, 5, 13)
    if view == "week":
        image = render_week(calendar_days(parsed, FROZEN_TODAY, 7), source_path=md)
    elif view == "next":
        image = render_next(upcoming_events(parsed, now), now=now, source_path=md)
    elif view == "prepare":
        image = render_prepare(calendar_days(parsed, date(2026, 5, 6), 1)[0], source_path=md)
    else:
        image = render_weekend(calendar_days(parsed, weekend_start(FROZEN_TODAY), 2), source_path=md)
    _check_or_update(f"calendar-{view}", image)


def test_missions_render_snapshot(tmp_path: Path):
    md = _write_frozen(tmp_path / "missions.md", MISSIONS_FIXTURE)
    missions = parse_missions(md)
    image = render_missions(missions, source_path=md)
    _check_or_update("missions", image)


def test_events_render_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Events renders `days_until` from `date.today()`; freeze it."""
    md = _write_frozen(tmp_path / "events.md", EVENTS_FIXTURE)

    class _FrozenDate(date):
        @classmethod
        def today(cls) -> date:
            return FROZEN_TODAY

    monkeypatch.setattr("reterminal.family.events.date", _FrozenDate)
    # Re-parse under the frozen date so days_until / past-event filtering match.
    from reterminal.family import parse_events
    events = parse_events(md)
    image = render_events(events, source_path=md)
    _check_or_update("events", image)


def test_activities_render_snapshot(tmp_path: Path):
    md = _write_frozen(tmp_path / "activities.md", ACTIVITIES_FIXTURE)
    recent, queue = parse_activities(md)
    image = render_activities(recent, queue, poster_path=None, source_path=md)
    _check_or_update("activities", image)


def test_comingup_render_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Coming Up merges upcoming events + the activities queue; freeze today."""
    events_md = _write_frozen(tmp_path / "events.md", EVENTS_FIXTURE)
    activities_md = _write_frozen(tmp_path / "activities.md", ACTIVITIES_FIXTURE)

    class _FrozenDate(date):
        @classmethod
        def today(cls) -> date:
            return FROZEN_TODAY

    monkeypatch.setattr("reterminal.family.events.date", _FrozenDate)
    from reterminal.family import parse_events

    events = parse_events(events_md)
    queue = parse_activities(activities_md)[1]
    image = render_comingup(events, queue, source_path=events_md)
    _check_or_update("comingup", image)


def test_camps_render_snapshot(tmp_path: Path):
    md = _write_frozen(tmp_path / "camps.md", CAMPS_FIXTURE)
    image = render_camps(parse_camps(md), today=FROZEN_TODAY)
    _check_or_update("camps", image)


def test_camps_advances_current_week(tmp_path: Path):
    md = _write_frozen(tmp_path / "camps.md", CAMPS_FIXTURE)
    camps = parse_camps(md)
    july_6 = render_camps(camps, today=date(2026, 7, 6))
    july_27 = render_camps(camps, today=date(2026, 7, 27))
    assert pil_to_raw(july_6) != pil_to_raw(july_27)


def test_quest_render_snapshot(tmp_path: Path):
    md = _write_frozen(tmp_path / "quest.md", QUEST_FIXTURE)
    image = render_quest(parse_quest(md))
    _check_or_update("quest", image)


def test_trip_render_snapshot(tmp_path: Path):
    md = _write_frozen(tmp_path / "trip.md", TRIP_FIXTURE)
    image = render_trip(parse_trip(md), today=date(2026, 7, 23))
    _check_or_update("trip", image)


def test_renderers_are_deterministic(tmp_path: Path):
    """Same input → same bytes. Fast guard against latent non-determinism."""
    md = _write_frozen(tmp_path / "missions.md", MISSIONS_FIXTURE)
    missions = parse_missions(md)
    img1 = render_missions(missions, source_path=md)
    img2 = render_missions(missions, source_path=md)
    assert pil_to_raw(img1) == pil_to_raw(img2)


# -- stale-glyph behavior tests (covers task #2 wiring) ----------------------


def _stamp_ink_count(image, x0: int, y0: int, x1: int, y1: int) -> int:
    """Count black pixels in a rectangle. Fresh stamp = thin glyphs; stale
    pill = solid filled rect, so the counts differ by an order of magnitude."""
    return sum(
        1
        for y in range(y0, y1)
        for x in range(x0, x1)
        if image.getpixel((x, y)) == 0
    )


def test_stale_glyph_when_threshold_exceeded_vs_fresh(tmp_path: Path):
    """Stale draws a solid black pill; fresh draws thin glyph ink. The
    inked-pixel count in the stamp region is the cleanest discriminator."""
    from datetime import timedelta

    from PIL import Image, ImageDraw

    from reterminal.render.kitchen import HEIGHT, WIDTH

    md = tmp_path / "calendar.md"
    md.write_text("## 2026-05-05\n- 9:30am Piano\n")

    # Fresh
    fresh_t = datetime(2026, 5, 5, 8, 30, 0).timestamp()
    os.utime(md, (fresh_t, fresh_t))
    fresh_img = Image.new("L", (WIDTH, HEIGHT), color=255)
    fresh_draw = ImageDraw.Draw(fresh_img)
    fresh_draw.fontmode = "1"
    draw_source_stamp(
        fresh_draw,
        md,
        stale_after=timedelta(hours=2),
        now=datetime(2026, 5, 5, 9, 0, 0),
    )

    # Stale (mtime 6h before now)
    stale_t = datetime(2026, 5, 5, 0, 0, 0).timestamp()
    os.utime(md, (stale_t, stale_t))
    stale_img = Image.new("L", (WIDTH, HEIGHT), color=255)
    stale_draw = ImageDraw.Draw(stale_img)
    stale_draw.fontmode = "1"
    draw_source_stamp(
        stale_draw,
        md,
        stale_after=timedelta(hours=2),
        now=datetime(2026, 5, 5, 6, 0, 0),
    )

    # Stamp region: bottom-right corner.
    region = (WIDTH - 220, HEIGHT - 26, WIDTH - 20, HEIGHT - 6)
    fresh_ink = _stamp_ink_count(fresh_img, *region)
    stale_ink = _stamp_ink_count(stale_img, *region)
    # Stale pill is filled background; fresh stamp is glyph strokes only.
    assert stale_ink > fresh_ink * 3, (
        f"expected stale region to be much darker than fresh; "
        f"got stale={stale_ink} fresh={fresh_ink}"
    )


def test_stamp_omitted_when_no_threshold_set(tmp_path: Path):
    """Without `stale_after`, the stamp never escalates — backwards-compatible."""
    from PIL import Image, ImageDraw

    from reterminal.render.kitchen import HEIGHT, WIDTH

    md = tmp_path / "calendar.md"
    md.write_text("## 2026-05-05\n- 9:30am Piano\n")
    very_old = datetime(2020, 1, 1).timestamp()
    os.utime(md, (very_old, very_old))

    img = Image.new("L", (WIDTH, HEIGHT), color=255)
    draw = ImageDraw.Draw(img)
    draw.fontmode = "1"
    draw_source_stamp(draw, md)  # no stale_after
    region = (WIDTH - 220, HEIGHT - 26, WIDTH - 20, HEIGHT - 6)
    ink = _stamp_ink_count(img, *region)
    # Just glyphs, never a filled pill — ink is bounded.
    assert 0 < ink < 250


def test_grades_render_snapshot():
    from reterminal.family.grades import CourseMark, GradeReport
    from reterminal.render.grades import render_grades

    report = GradeReport(FROZEN_TODAY, "Q3", date(2026, 6, 5),
                         (CourseMark("Studio art", "A"), CourseMark("Science", "88%"), CourseMark("Music", None)))
    _check_or_update("grades", render_grades(report, "Student", today=FROZEN_TODAY))


def test_grades_comparison_render_snapshot():
    from reterminal.family.grades import CourseMark, GradeReport
    from reterminal.render.grades import render_grades

    courses = tuple(
        CourseMark(name, mark, "B+")
        for name, mark in [
            ("Algebra", "A"), ("Biology", "B+"), ("English", None), ("French", "90%"),
            ("Geography", "B"), ("Health", None), ("Music", "A+"), ("Physics", "B"),
            ("Robotics", None), ("Studio art", "A"),
        ]
    )
    report = GradeReport(FROZEN_TODAY, "Q3", date(2026, 6, 5), courses, previous_term="Q2")
    _check_or_update("grades-comparison", render_grades(report, "Student", today=FROZEN_TODAY))


def test_wiki_render_snapshot():
    from reterminal.providers.features import WikiCard, render_wiki

    _check_or_update("wiki", render_wiki(WikiCard("Garden", "Water the seedlings.", date(2026, 6, 5))))


def test_at_home_snapshot_rotates_both_choices_and_expires_plex():
    from datetime import timedelta
    from reterminal.providers.at_home import render_at_home

    data = {"activities": [
        {"kind":"activity","title":"Build a bridge","instruction":"Use blocks to span a gap.","help":"independent","minutes":10},
        {"kind":"activity","title":"Read a chapter","instruction":"Choose a book.","help":"independent","minutes":15},
        {"kind":"chore","title":"Set the table","instruction":"Count one plate for each person.","help":"together","minutes":5}],
        "recent_plex":{"title":"A family film", "viewed_on":str(FROZEN_TODAY)}}
    current = render_at_home(data,FROZEN_TODAY)
    _check_or_update("at-home", current)
    stale_day = FROZEN_TODAY + timedelta(days=8)
    assert render_at_home(data, stale_day).tobytes() == render_at_home({"activities":data["activities"]},stale_day).tobytes()


def test_outing_snapshot():
    from reterminal.providers.family_plan import render_plan

    _check_or_update("family-outing", render_plan({
        "day":str(FROZEN_TODAY), "calendar":{"notes":[]},
        "options":[{"plan_start":"2026-05-05T11:00:00-04:00", "venue":"Town library",
                    "title":"Family story hour","venue_notes":["Registration required"],"schedule":"11 am",
                    "meal_options":[{"name":"Cafe", "city":"Town","drive_minutes":5}]}]
    }, FROZEN_TODAY))

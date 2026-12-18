"""Glanceable Now, Week, Tomorrow, Next, and Weekend compositions from calendar projections."""

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from PIL import ImageDraw, ImageFont

from reterminal.family.agenda import CalendarDay, Routine, split_routines
from reterminal.family.calendar import CalendarItem
from reterminal.render.kitchen import (
    AGENDA_BODY, AGENDA_BODY_BOLD, AGENDA_LABEL, AGENDA_LEADING, AGENDA_ROW, AGENDA_ROW_LEADING,
    AGENDA_TITLE, BODY, DISPLAY, GUTTER, MARGIN, WIDTH,
    draw_kicker, draw_rule, draw_calendar_stamp, new_canvas, to_1bit, truncate_text,
)
from reterminal.render.layout import wrap_text

BODY_BOTTOM = 436  # the calendar stamp owns everything below its rule at 446
COLUMN = (WIDTH - MARGIN * 2 - GUTTER) // 2
TIME_GUTTER = 84
ROW_GAP = 6


def _label(item: CalendarItem) -> str:
    # Keep calendar wording (including tentative/hold qualifiers); remove glyphs
    # the bundled text font cannot represent, plus the joiners they leave behind.
    text = re.sub("[\U0001f300-\U0001faff☀-➿️‍]+", "", item.label)
    text = " ".join(re.sub(r"\s+-\s+\(", " (", text).split())
    if item.status == "tentative" and "tentative" not in text.lower():
        text = "Tentative · " + text
    return f"{text} · {item.who.title()}" if item.who else text


def _clock(item: CalendarItem) -> str:
    return item.time.replace(":00", "").lower() if item.time else "All day"


def _when(item: CalendarItem) -> str:
    if item.ends is not None and item.starts is not None:
        return f"{item.time}–{item.ends:%-I:%M%p}"
    return item.time or "All day"


def _lines(draw, text, font, width, *, x, y, fill=0):
    lines = wrap_text(draw, text, font, width)
    height = AGENDA_LEADING if font == AGENDA_BODY else font.size + 6
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += height
    return y


def _clamped(draw, text: str, font: ImageFont.ImageFont, width: int, max_lines: int = 2) -> list[str]:
    lines = wrap_text(draw, text, font, width)
    if len(lines) <= max_lines:
        return [truncate_text(draw, line, font, width) for line in lines]
    # Dense rows cap each event at two lines; the full title stays in the calendar.
    return [truncate_text(draw, line, font, width) for line in lines[:max_lines - 1]] + [
        truncate_text(draw, " ".join(lines[max_lines - 1:]), font, width)
    ]


def _event_rows(
    draw: ImageDraw.ImageDraw,
    items: tuple[CalendarItem, ...],
    *,
    x: int,
    y: int,
    width: int,
    bottom: int,
    font: ImageFont.ImageFont = AGENDA_ROW,
    leading: int = AGENDA_ROW_LEADING,
) -> int:
    """One event per row with its start time in a left gutter; overflow becomes a count."""
    label_width = width - TIME_GUTTER
    # Bold 18px labels sit visually on the row font's baseline.
    offset = max(0, font.getmetrics()[0] - AGENDA_LABEL.getmetrics()[0])
    for index, item in enumerate(items):
        lines = _clamped(draw, _label(item), font, label_width)
        reserve = 0 if index == len(items) - 1 else leading
        if y + len(lines) * leading + reserve > bottom:
            draw.text((x + TIME_GUTTER, y + offset), f"+{len(items) - index} more", font=AGENDA_LABEL, fill=0)
            return y + leading + ROW_GAP
        draw.text((x, y + offset), _clock(item), font=AGENDA_LABEL, fill=0)
        for line in lines:
            draw.text((x + TIME_GUTTER, y), line, font=font, fill=0)
            y += leading
        y += ROW_GAP
    return y


def _weekday_span(days: tuple[date, ...]) -> str:
    consecutive = all(b - a == timedelta(days=1) for a, b in zip(days, days[1:]))
    if consecutive and len(days) > 2:
        return f"{days[0]:%a}–{days[-1]:%a}"
    return ", ".join(f"{day:%a}" for day in days)


def _routine_line(routines: list[Routine]) -> str:
    return "  ·  ".join(f"{_clock(r.item)} {_label(r.item)} {_weekday_span(r.days)}" for r in routines)


def render_week(days: list[CalendarDay], *, source_path: Path, checked_at: datetime | None = None):
    img, draw = new_canvas()
    start, end = days[0].day, days[-1].day
    draw_kicker(draw, "Week", right=f"{start:%b %-d} – {end:%b %-d}".upper(), label_font=AGENDA_LABEL)
    routines, days = split_routines(days)
    bottom = BODY_BOTTOM
    if routines:
        # Repeating entries are listed once so the day lists can hold the one-off events.
        routine_lines = _clamped(draw, "EVERY  " + _routine_line(routines), AGENDA_LABEL, WIDTH - MARGIN * 2)
        bottom = BODY_BOTTOM - len(routine_lines) * 24 - 10
        draw_rule(draw, bottom + 4)
        for index, line in enumerate(routine_lines):
            draw.text((MARGIN, bottom + 12 + index * 24), line, font=AGENDA_LABEL, fill=0)
    scheduled = [day for day in days if day.items or not day.available]
    if not scheduled:
        _lines(draw, "Nothing else scheduled in the next seven days.", AGENDA_BODY,
               WIDTH - MARGIN * 2, x=MARGIN, y=100)
    rows = [(day, item) for day in scheduled for item in (day.items or (None,))]
    width = COLUMN - TIME_GUTTER
    lines = [_clamped(draw, _label(item), BODY, width, 2) if item else ["Calendar unavailable"]
             for _, item in rows]
    heights = [1] * len(rows)

    def place_rows():
        positions = []
        col, y, last_day = 0, 64, None
        for index, (day, _) in enumerate(rows):
            height = heights[index] * 28
            header = 36 if day != last_day else 0
            if col == 0 and y + header + height > bottom:
                col, y, header = 1, 64, 36
            reserve = 28 if col == 1 and index + 1 < len(rows) else 0
            if y + header + height + reserve > bottom:
                break
            positions.append((MARGIN + col * (COLUMN + GUTTER), y, header))
            y += header + height
            last_day = day
        return positions, (MARGIN + col * (COLUMN + GUTTER), y)

    # Spend spare lines on full titles only when every previously visible event still fits.
    positions, overflow = place_rows()
    visible = len(positions)
    for index in range(visible):
        if len(lines[index]) > 1:
            heights[index] = len(lines[index])
            trial, end_pos = place_rows()
            if len(trial) == visible:
                positions, overflow = trial, end_pos
            else:
                heights[index] = 1

    offset = BODY.getmetrics()[0] - AGENDA_LABEL.getmetrics()[0]
    for index, (x, y, header) in enumerate(positions):
        day, item = rows[index]
        if header:
            draw.text((x, y), day.day.strftime("%a %-d").upper(), font=AGENDA_LABEL, fill=0)
            draw_rule(draw, y + 23, x0=x, x1=x + COLUMN)
            y += header
        if item:
            draw.text((x, y + offset), _clock(item), font=AGENDA_LABEL, fill=0)
            x += TIME_GUTTER
        titles = lines[index] if heights[index] == len(lines[index]) else [truncate_text(draw, _label(item), BODY, width)]
        for line in titles:
            draw.text((x, y), line, font=BODY, fill=0)
            y += 28
    if visible < len(rows):
        x, y = overflow
        draw.text((x + TIME_GUTTER, y + offset), f"+{len(rows) - visible} more in calendar", font=AGENDA_LABEL, fill=0)
    draw_calendar_stamp(draw, source_path, checked_at=checked_at)
    return to_1bit(img)


def render_next(events: list[tuple[date, CalendarItem]], *, now: datetime, source_path: Path, checked_at: datetime | None = None):
    img, draw = new_canvas()
    draw_kicker(draw, "Next", right=now.strftime("%a · %b %-d").upper(), label_font=AGENDA_LABEL)
    if not events:
        _lines(draw, "No upcoming starts in the exported calendar.", AGENDA_TITLE,
               WIDTH - MARGIN * 2, x=MARGIN, y=100)
    else:
        day, item = events[0]
        when = "TODAY" if day == now.date() else day.strftime("%A · %b %-d").upper()
        draw.text((MARGIN, 72), when, font=AGENDA_TITLE, fill=0)
        draw.text((MARGIN, 116), item.time or "COMING UP", font=DISPLAY, fill=0)
        label = _label(item)
        if len(wrap_text(draw, label, AGENDA_TITLE, WIDTH - MARGIN * 2)) > 5:
            label = "Open the family calendar for the full event title."
        label_bottom = _lines(draw, label, AGENDA_TITLE, WIDTH - MARGIN * 2,
                              x=MARGIN, y=194)
        cursor = max(308, label_bottom + 28)
        if len(events) > 1 and cursor < 360:
            draw_rule(draw, cursor)
            draw.text((MARGIN, cursor + 12), "AFTER THAT", font=AGENDA_LABEL, fill=0)
            other_day, other = events[1]
            text = f"{other_day:%a %-d} · {other.time or 'All day'} · {_label(other)}"
            lines = wrap_text(draw, text, AGENDA_BODY, WIDTH - MARGIN * 2)
            if cursor + 44 + len(lines) * AGENDA_LEADING <= 430:
                _lines(draw, text, AGENDA_BODY, WIDTH - MARGIN * 2, x=MARGIN, y=cursor + 44)
    draw_calendar_stamp(draw, source_path, checked_at=checked_at)
    return to_1bit(img)


def render_day_columns(
    days: list[CalendarDay],
    *,
    title: str,
    headings: tuple[str, str],
    source_path: Path | None,
    notice: str | None = None,
    checked_at: datetime | None = None,
    weather_summary: str | None = None,
):
    img, draw = new_canvas()
    date_range = f"{days[0].day:%b %-d} – {days[-1].day:%b %-d}".upper()
    right = f"{weather_summary.upper()}  ·  {date_range}" if weather_summary else date_range
    right = truncate_text(draw, right, AGENDA_LABEL, WIDTH - MARGIN * 2 - 96)
    draw_kicker(draw, title, right=right, label_font=AGENDA_LABEL)
    bottom = BODY_BOTTOM - (32 if notice else 0)
    widths = [COLUMN, COLUMN]
    if title == "Weekend" and bool(days[0].items) != bool(days[1].items):
        busy = 0 if days[0].items else 1
        widths[busy] += 96
        widths[1 - busy] -= 96
    row_font, row_leading = (AGENDA_BODY, AGENDA_LEADING) if title == "Now" else (AGENDA_ROW, AGENDA_ROW_LEADING)
    focus_day = next((day for day in days if day.items), None) if title == "Now" else None
    for index, day in enumerate(days):
        width = widths[index]
        x = MARGIN if index == 0 else MARGIN + widths[0] + GUTTER
        draw.text((x, 60), headings[index], font=AGENDA_TITLE, fill=0)
        stamp = day.day.strftime("%a %-d").upper()
        draw.text((x + width - draw.textlength(stamp, font=AGENDA_LABEL), 74), stamp, font=AGENDA_LABEL, fill=0)
        draw_rule(draw, 108, x0=x, x1=x + width)
        cursor = 122
        if not day.available:
            draw.text((x, cursor), "Calendar unavailable", font=row_font, fill=0)
        elif not day.items:
            draw.text((x, cursor), "Nothing else today." if day.remaining else "Nothing scheduled.", font=row_font, fill=0)
        else:
            items = day.items
            if day is focus_day and len(items) <= 2 and items[0].time:
                first, *rest = items
                draw.text((x, cursor), _clock(first), font=AGENDA_TITLE, fill=0)
                cursor += 46
                for line in _clamped(draw, _label(first), AGENDA_BODY, width, 3):
                    draw.text((x, cursor), line, font=AGENDA_BODY, fill=0)
                    cursor += AGENDA_LEADING
                cursor += 18
                items = tuple(rest)
            _event_rows(draw, items, x=x, y=cursor, width=width, bottom=bottom, font=row_font, leading=row_leading)
    if notice:
        draw.text((MARGIN, 414), notice, font=AGENDA_LABEL, fill=0)
    draw_calendar_stamp(draw, source_path, checked_at=checked_at)
    return to_1bit(img)


def render_weekend(days: list[CalendarDay], *, source_path: Path, checked_at: datetime | None = None):
    return render_day_columns(days, title="Weekend", headings=("Saturday", "Sunday"), source_path=source_path, checked_at=checked_at)


def render_prepare(day: CalendarDay, *, source_path: Path, checked_at: datetime | None = None):
    """Tomorrow's full list with source-recorded places; no inferred errands."""
    img, draw = new_canvas()
    draw_kicker(draw, "Tomorrow", right=day.day.strftime("%a · %b %-d").upper(), label_font=AGENDA_LABEL)
    if not day.available or not day.items:
        message = "Tomorrow's calendar is unavailable." if not day.available else "Nothing scheduled tomorrow."
        _lines(draw, message, AGENDA_TITLE, WIDTH - MARGIN * 2, x=MARGIN, y=90)
    else:
        gutter = 136
        width = WIDTH - MARGIN * 2 - gutter
        y = 68
        for index, item in enumerate(day.items):
            lines = _clamped(draw, _label(item), AGENDA_BODY, width)
            # Only the venue name; street addresses belong in the calendar.
            place = item.location.split(",")[0].strip() if item.location else None
            if place:
                place = truncate_text(draw, place, AGENDA_LABEL, width)
            height = len(lines) * AGENDA_LEADING + (26 if place else 0)
            reserve = 0 if index == len(day.items) - 1 else AGENDA_LEADING
            if y + height + reserve > BODY_BOTTOM:
                draw.text((MARGIN + gutter, y + 4), f"+{len(day.items) - index} more tomorrow", font=AGENDA_LABEL, fill=0)
                break
            draw.text((MARGIN, y), _clock(item), font=AGENDA_BODY_BOLD, fill=0)
            for line in lines:
                draw.text((MARGIN + gutter, y), line, font=AGENDA_BODY, fill=0)
                y += AGENDA_LEADING
            if place:
                draw.text((MARGIN + gutter, y - 2), place, font=AGENDA_LABEL, fill=0)
                y += 26
            y += 12
    draw_calendar_stamp(draw, source_path, checked_at=checked_at)
    return to_1bit(img)

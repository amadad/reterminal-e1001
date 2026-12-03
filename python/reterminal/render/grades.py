"""Quarter marks at kitchen reading distance."""

from datetime import date

from reterminal.family.grades import GradeReport
from reterminal.render.kitchen import (
    AGENDA_BODY,
    AGENDA_BODY_BOLD,
    AGENDA_LABEL,
    AGENDA_TITLE,
    BODY,
    BODY_BOLD,
    DISPLAY,
    GUTTER,
    MARGIN,
    WIDTH,
    draw_kicker,
    draw_rule,
    new_canvas,
    to_1bit,
    truncate_text,
)


def _draw_comparison(draw, report: GradeReport, *, has_schoolwork: bool) -> str:
    # The current roster is the row axis. Use the same order on every refresh.
    prev_x, current_x = 502, 686
    draw.text((MARGIN, 119), "Course", font=BODY_BOLD, fill=0, anchor="ls")
    draw.text((prev_x, 119), f"{report.previous_term} posted", font=BODY_BOLD, fill=0, anchor="ms")
    draw.text((current_x, 119), f"{report.term} current", font=BODY_BOLD, fill=0, anchor="ms")
    draw_rule(draw, 127)
    limit = 10
    visible = report.courses[:limit]
    pitch = min(42, (274 if has_schoolwork else 304) // len(visible))
    for row, course in enumerate(visible):
        baseline = 155 + row * pitch
        label = truncate_text(draw, course.course, AGENDA_BODY, prev_x - MARGIN - 88)
        draw.text((MARGIN, baseline), label, font=AGENDA_BODY, fill=0, anchor="ls")
        draw.text((prev_x, baseline), course.previous_mark or "—", font=AGENDA_BODY, fill=0, anchor="ms")
        draw.text((current_x, baseline), course.mark or "—", font=AGENDA_BODY_BOLD, fill=0, anchor="ms")
    hidden = len(report.courses) - len(visible)
    return f" · +{hidden} courses" if hidden else ""


def render_grades(report: GradeReport, student: str, *, today: date, schoolwork=None):
    img, draw = new_canvas()
    draw_kicker(
        draw,
        "School",
        right="Infinite Campus" if report.previous_term else truncate_text(draw, report.term, AGENDA_LABEL, 320),
        label_font=AGENDA_LABEL,
    )
    width = WIDTH - 2 * MARGIN
    draw.text(
        (MARGIN, 55),
        truncate_text(draw, f"{student} · Quarter grades", AGENDA_TITLE, width),
        font=AGENDA_TITLE,
        fill=0,
    )
    extra = ""
    note = ""
    if report.previous_term:
        if schoolwork and schoolwork.due:
            item = schoolwork.due[0]
            note = f"Due {item.detail} · {item.title}"
        elif schoolwork and schoolwork.assessments:
            item = schoolwork.assessments[0]
            note = f"Recent score · {item.detail} · {item.title}"
        extra = _draw_comparison(draw, report, has_schoolwork=bool(note))
        if note:
            draw.text((MARGIN, 417), truncate_text(draw, note, BODY_BOLD, width), font=BODY_BOLD, fill=0, anchor="lt")
    else:
        _draw_current(draw, report, width)
    stamp = f"Checked {report.checked_on:%b %-d, %Y}"
    if note and schoolwork.campus_date:
        stamp = f"Grades {report.checked_on:%b %-d} · Work {schoolwork.campus_date:%b %-d}"
    if today > report.fresh_through:
        stamp = "STALE · " + stamp
    draw_rule(draw, 446)
    draw.text((MARGIN, 450), stamp + extra, font=AGENDA_LABEL, fill=0)
    if report.previous_term:
        draw.text((WIDTH - MARGIN, 450), "— No mark posted", font=AGENDA_LABEL, fill=0, anchor="ra")
    return to_1bit(img)


def _draw_current(draw, report: GradeReport, width: int) -> None:
    marked = [course for course in report.courses if course.mark is not None]
    pending = len(report.courses) - len(marked)
    columns = 2 if len(marked) > 4 else 1
    rows = min((len(marked) + columns - 1) // columns, 7)
    col_width = (width - (columns - 1) * GUTTER) // columns
    course_font, mark_font = (AGENDA_BODY, DISPLAY) if columns == 1 else (BODY, BODY_BOLD)
    pitch = min(75, 298 // max(1, rows))
    for index, entry in enumerate(marked[: rows * columns]):
        column, row = divmod(index, rows)
        x, y = MARGIN + column * (col_width + GUTTER), 115 + row * pitch
        mark = truncate_text(draw, entry.mark, mark_font, col_width // 2)
        remaining = col_width - draw.textlength(mark, font=mark_font) - 20
        course = truncate_text(draw, entry.course, course_font, remaining)
        draw_rule(draw, y, x0=x, x1=x + col_width)
        baseline = y + (pitch + course_font.size) // 2
        draw.text((x, baseline), course, font=course_font, anchor="ls", fill=0)
        draw.text((x + col_width, baseline), mark, font=mark_font, anchor="rs", fill=0)
    if not marked:
        draw.text((MARGIN, 182), "Awaiting quarter marks", font=AGENDA_TITLE, fill=0)
    hidden = max(0, len(marked) - rows * columns)
    summary = []
    if hidden:
        summary.append(f"+{hidden} more graded")
    if pending:
        summary.append(
            f"{pending} {'course awaits' if pending == 1 else 'courses await'} a quarter mark"
        )
    if summary:
        draw.text((MARGIN, 414), " · ".join(summary), font=AGENDA_LABEL, fill=0)

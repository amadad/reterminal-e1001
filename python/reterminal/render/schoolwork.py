from datetime import date

from reterminal.family.grades import GRADE_MAX_AGE_DAYS
from reterminal.family.schoolwork import Schoolwork
from reterminal.render.kitchen import (
    AGENDA_BODY, AGENDA_LABEL, AGENDA_TITLE, MARGIN, WIDTH, draw_kicker, draw_rule,
    new_canvas, to_1bit, truncate_text,
)


def render_schoolwork(report: Schoolwork, today: date):
    img, draw = new_canvas()
    right = WIDTH - MARGIN
    draw_kicker(draw, "School", right=today.strftime("%a · %b %-d"), label_font=AGENDA_LABEL)
    draw.text((MARGIN, 52), "Schoolwork", font=AGENDA_TITLE, fill=0)

    def section(y, title, stamp, rows, empty):
        draw_rule(draw, y)
        draw.text((MARGIN, y + 8), title, font=AGENDA_LABEL, fill=0, anchor="lt")
        unavailable = stamp is None or (today - stamp).days > GRADE_MAX_AGE_DAYS
        if unavailable or not rows:
            message = "Source unavailable" if not stamp else "Source out of date" if unavailable else empty
            draw.text((MARGIN, y + 39), message, font=AGENDA_BODY, fill=0, anchor="lt")
        for i, row in enumerate(rows):
            line = y + 37 + i * 39
            space = draw.textlength(row.detail, font=AGENDA_BODY) + 20 if row.detail else 0
            text = f"{row.course} · {row.title}" if len(rows) > 1 else row.title
            label = truncate_text(draw, text, AGENDA_BODY, right - MARGIN - space)
            draw.text((MARGIN, line), label, font=AGENDA_BODY, fill=0, anchor="lt")
            if row.detail:
                draw.text((right, line), row.detail, font=AGENDA_BODY, fill=0, anchor="rt")
            if len(rows) == 1 and row.course:
                draw.text((MARGIN, line + 32), truncate_text(draw, row.course, AGENDA_LABEL, right - MARGIN),
                          font=AGENDA_LABEL, fill=0, anchor="lt")

    section(108, "Next due · Infinite Campus", report.campus_date, report.due[:1], "No upcoming due date listed")
    section(206, "Recent tests and quizzes · Infinite Campus", report.campus_date,
            report.assessments[:2], "No recent scored assessment listed")
    section(344, "Flagged missing · Google Classroom", report.classroom_date,
            report.classroom_flags[:1], "No work flagged missing")
    draw_rule(draw, 446)
    for source, stamp, x, anchor in (("Campus", report.campus_date, MARGIN, "la"),
                                     ("Classroom", report.classroom_date, right, "ra")):
        label = f"{source} checked {stamp:%b %-d}" if stamp else f"{source} unavailable"
        draw.text((x, 450), label, font=AGENDA_LABEL, fill=0, anchor=anchor)
    return to_1bit(img)

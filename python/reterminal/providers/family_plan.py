"""Display a locally prepared family outing with an optional nearby meal stop."""

import json
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path

from reterminal.payloads import JSONValue
from reterminal.providers.manifest import register_provider
from reterminal.render.kitchen import (
    draw_rule,
    AGENDA_BODY,
    AGENDA_BODY_BOLD,
    AGENDA_LABEL,
    AGENDA_TITLE,
    MARGIN,
    WIDTH,
    draw_kicker,
    new_canvas,
    render_notice,
    to_1bit,
    truncate_text,
)
from reterminal.render.layout import wrap_text
from reterminal.scenes import SceneSpec


def render_plan(edition, today, *, now=None):
    day = date.fromisoformat(edition["day"])
    if day < today:
        return render_notice(
            "Family outings", "This outing has passed", "Refresh the family search."
        )
    options = edition["options"]
    if now is not None and day == today:
        options = [o for o in options if datetime.fromisoformat(o["plan_start"]) >= now]
        if edition["options"] and not options:
            return render_notice(
                "Outings",
                "Today's suggested start has passed",
                "The next search checks later openings.",
            )
    if not options:
        reason = edition["calendar"]["coverage"]
        if reason != "covered" or edition["calendar"]["notes"]:
            return render_notice(
                "Family outings",
                "Check the family calendar",
                "Search again with a current, open time window.",
            )
        if "museum" in edition["outings"]["source_errors"]:
            return render_notice("Family outings", "Venue schedule unavailable")
        saved = edition["outings"].get("saved", [])
        if saved:
            return render_notice(
                "Outings · Saved idea",
                saved[0]["title"],
                "A family walk to consider. Check access before leaving.",
            )
        return render_notice(
            "Family outings",
            "No confirmed outing fits",
            "Check the family comparison for other leads.",
        )
    pick = next((e for e in options if e["meal_options"]), options[0])
    image, draw = new_canvas()

    width = WIDTH - 2 * MARGIN

    def line(y, text, face):
        draw.text(
            (MARGIN, y), truncate_text(draw, text, face, width), font=face, fill=0, anchor="lt"
        )

    draw_kicker(draw, "Outings", right=day.strftime("%a · %b %-d").upper(), label_font=AGENDA_LABEL)
    start = datetime.fromisoformat(pick["plan_start"])
    line(65, f"{start:%-I:%M %p} · {pick['venue']}", AGENDA_BODY_BOLD)
    draw_rule(draw, 108)
    title_lines = wrap_text(draw, pick["title"], AGENDA_TITLE, width)
    for i, title in enumerate(
        [title_lines[0], " ".join(title_lines[1:])] if len(title_lines) > 1 else title_lines
    ):
        line(130 + i * 40, title, AGENDA_TITLE)
    facts = list(pick["venue_notes"])
    if pick.get("visit_minutes"):
        facts.insert(0, f"About {pick['visit_minutes']} minutes")
    line(224, " · ".join(facts) or pick["schedule"], AGENDA_BODY)
    draw_rule(draw, 280)
    if pick["meal_options"]:
        food = pick["meal_options"][0]
        line(300, "NEARBY ZABIHA FOOD", AGENDA_LABEL)
        line(337, food["name"], AGENDA_TITLE)
        line(
            391, f"{food['city']} · {food['drive_minutes']} min drive · HMS certified", AGENDA_BODY
        )
        footer = "Check restaurant hours before leaving."
    else:
        line(310, "No meal stop fits this window.", AGENDA_BODY)
        footer = "Check venue hours and ticket availability."
    if edition["calendar"]["notes"]:
        footer = "Recheck the family calendar and opening hours."
    draw_rule(draw, 446)
    line(453, footer, AGENDA_LABEL)
    return to_1bit(image)


class FamilyPlanProvider:
    name = "family_plan"

    def __init__(self, config: Mapping[str, JSONValue]):
        path = config.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("family_plan requires a comparison JSON path")
        self.path = Path(path).expanduser()

    def fetch(self) -> list[SceneSpec]:
        try:
            now = datetime.now().astimezone()
            image = render_plan(json.loads(self.path.read_text()), now.date(), now=now)
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            image = render_notice("Family outings", "Search results unavailable")
        return [
            SceneSpec(
                id="family-outing",
                kind="prerendered",
                title="Family outing",
                priority=80,
                prerendered=image,
            )
        ]


register_provider("family_plan", FamilyPlanProvider)

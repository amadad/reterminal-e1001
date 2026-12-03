"""Two daily choices from the household's activity and chore playbooks."""

import json
from datetime import date, timedelta
from pathlib import Path

from reterminal.providers.manifest import register_provider
from reterminal.render.kitchen import (
    AGENDA_BODY,
    AGENDA_LABEL,
    AGENDA_TITLE,
    MARGIN,
    WIDTH,
    draw_kicker,
    draw_rule,
    new_canvas,
    render_notice,
    to_1bit,
    truncate_text,
)
from reterminal.render.layout import wrap_text
from reterminal.scenes import SceneSpec


def render_at_home(data, today):
    cards = data["activities"]
    img, draw = new_canvas()
    width = WIDTH - 2 * MARGIN
    draw_kicker(
        draw, "At home", right=today.strftime("%a · %b %-d").upper(), label_font=AGENDA_LABEL
    )
    for y, kind, label in ((71, "activity", "TRY SOMETHING"), (266, "chore", "LEND A HAND")):
        options = [card for card in cards if card["kind"] == kind]
        if not options:
            draw.text((MARGIN, y), f"No {kind} listed in the playbooks.", font=AGENDA_BODY, fill=0)
            continue
        liked = [card for card in options if card.get("clubhouse_liked")]
        pool = liked or options
        card = pool[today.toordinal() % len(pool)]
        meta = f"{label} · {card['minutes']} MIN"
        if card["help"] == "together":
            meta += " · WITH AN ADULT"
        if card.get("clubhouse_liked"):
            meta += " · CLUBHOUSE PICK"
        draw.text((MARGIN, y), meta, font=AGENDA_LABEL, fill=0, anchor="lt")
        draw.text(
            (MARGIN, y + 32),
            truncate_text(draw, card["title"], AGENDA_TITLE, width),
            font=AGENDA_TITLE,
            fill=0,
            anchor="lt",
        )
        lines = wrap_text(draw, card["instruction"], AGENDA_BODY, width)
        for index, line in enumerate(lines[:2]):
            if index == 1:
                line = " ".join(lines[1:])
            draw.text(
                (MARGIN, y + 83 + index * 36),
                truncate_text(draw, line, AGENDA_BODY, width),
                font=AGENDA_BODY,
                fill=0,
                anchor="lt",
            )
    draw_rule(draw, 239)
    media = data.get("recent_plex")
    if media and today - timedelta(days=7) <= date.fromisoformat(media["viewed_on"]) <= today:
        draw_rule(draw, 446)
        text = (
            f"Recent on Plex · {media['title']} · {date.fromisoformat(media['viewed_on']):%b %-d}"
        )
        draw.text(
            (MARGIN, 450), truncate_text(draw, text, AGENDA_LABEL, width), font=AGENDA_LABEL, fill=0
        )
    return to_1bit(img)


class AtHomeProvider:
    name = "at_home"

    def __init__(self, config):
        if not isinstance(config.get("path"), str) or not config["path"].strip():
            raise ValueError("at_home requires the local activity projection path")
        self.path = Path(config["path"]).expanduser()

    def fetch(self):
        try:
            image = render_at_home(json.loads(self.path.read_text()), date.today())
        except (OSError, ValueError, KeyError, TypeError):
            image = render_notice(
                "At home", "Activity ideas unavailable", "Check the family playbooks."
            )
        return [
            SceneSpec(
                id="at-home", kind="prerendered", title="At home", priority=80, prerendered=image
            )
        ]


register_provider("at_home", AtHomeProvider)

"""Display-safe wiki projections for a family quest and trip feature.

Both providers read only an explicit ``## Kitchen Display`` section. The rest
of each wiki page can remain private working context and is never copied into
the scene model.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from reterminal.payloads import JSONValue
from reterminal.providers.manifest import register_provider
from reterminal.render.kitchen import (
    AGENDA_BODY,
    AGENDA_LABEL,
    AGENDA_LEADING,
    AGENDA_TITLE,
    BODY_BOLD,
    DISPLAY,
    HEADLINE,
    KICKER,
    MARGIN,
    WIDTH,
    draw_kicker,
    new_canvas,
    render_notice,
    to_1bit,
    truncate_text,
)
from reterminal.render.layout import clamp_lines, wrap_text
from reterminal.scenes import SceneSpec


_FIELD_RE = re.compile(r"^-\s+\*\*([^*]+):\*\*\s*(.*?)\s*$")


@dataclass(frozen=True, slots=True)
class QuestCard:
    title: str
    deck: str
    levels: tuple[tuple[str, str], ...]
    dinner: str
    valid_until: date


@dataclass(frozen=True, slots=True)
class TripCard:
    title: str
    dates: str
    starts: date
    route: tuple[str, ...]
    next_action: str
    rule: str
    ready: tuple[str, ...] = ()
    reviewed: date | None = None
    valid_until: date | None = None


def _display_fields(path: Path) -> dict[str, str]:
    fields: dict[str, str] = {}
    in_display = False
    fence = ""
    for raw in path.read_text().splitlines():
        if raw.startswith(("    ", "\t")):
            continue
        line = raw.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = ""
            continue
        if marker := re.match(r"^(`{3,}|~{3,})", line):
            fence = marker[1]
            continue
        if in_display and line.startswith("# "):
            break
        if line.startswith("## "):
            if in_display:
                break
            in_display = line[3:].strip().lower() == "kitchen display"
            continue
        if not in_display or not line:
            continue
        match = _FIELD_RE.match(line)
        if not match:
            continue
        key = match.group(1).strip().lower()
        if key in fields:
            raise ValueError(f"duplicate Kitchen Display field: {key}")
        fields[key] = match.group(2).strip()
    if not in_display:
        raise ValueError("missing `## Kitchen Display` section")
    return fields


def _required(fields: Mapping[str, str], names: tuple[str, ...]) -> None:
    missing = [name for name in names if not fields.get(name)]
    if missing:
        raise ValueError(f"missing Kitchen Display fields: {', '.join(missing)}")


def _iso_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"invalid {field} date: {value!r}") from exc


def parse_quest(path: Path) -> QuestCard:
    fields = _display_fields(path)
    names = ("title", "deck", "spark", "build", "guide", "dinner", "valid until")
    _required(fields, names)
    return QuestCard(
        title=fields["title"],
        deck=fields["deck"],
        levels=tuple((name.upper(), fields[name]) for name in ("spark", "build", "guide")),
        dinner=fields["dinner"],
        valid_until=_iso_date(fields["valid until"], "valid until"),
    )


def parse_trip(path: Path) -> TripCard:
    fields = _display_fields(path)
    names = ("title", "dates", "starts", "route", "next", "rule")
    _required(fields, names)
    route = tuple(part.strip() for part in re.split(r"\s*(?:\||→)\s*", fields["route"]) if part.strip())
    if len(route) < 2:
        raise ValueError("Kitchen Display route needs at least two stops")
    reviewed = fields.get("reviewed")
    return TripCard(
        title=fields["title"],
        dates=fields["dates"],
        starts=_iso_date(fields["starts"], "starts"),
        route=route,
        next_action=fields["next"],
        rule=fields["rule"],
        ready=tuple(fields[key] for key in ("ready 1", "ready 2", "ready 3") if fields.get(key)),
        reviewed=_iso_date(reviewed, "reviewed") if reviewed else None,
        valid_until=_iso_date(fields.get("valid until") or fields["ends"], "valid until")
        if fields.get("valid until") or fields.get("ends") else None,
    )


def _text_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    f: ImageFont.ImageFont,
    width: int,
    max_lines: int,
) -> list[str]:
    return clamp_lines(draw, wrap_text(draw, text, f, width), f, width, max_lines)


def _draw_lines(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    *,
    x: int,
    y: int,
    f: ImageFont.ImageFont,
    fill: int = 0,
    line_height: int,
) -> int:
    for line in lines:
        draw.text((x, y), line, font=f, fill=fill)
        y += line_height
    return y


def render_quest(card: QuestCard) -> Image.Image:
    """One current household idea, large enough for a kitchen glance."""
    img, draw = new_canvas()
    draw_kicker(draw, "Family quest", right=f"THRU {card.valid_until:%b %-d}".upper(), label_font=AGENDA_LABEL)
    width = WIDTH - MARGIN * 2
    title = card.title
    if len(wrap_text(draw, title, AGENDA_TITLE, width)) > 2:
        title = "A current family quest"
    cursor = _draw_lines(draw, wrap_text(draw, title, AGENDA_TITLE, width), x=MARGIN, y=76,
                         f=AGENDA_TITLE, line_height=40)
    deck = wrap_text(draw, card.deck, AGENDA_BODY, width)
    if len(deck) <= 2:
        cursor = _draw_lines(draw, deck, x=MARGIN, y=cursor + 20, f=AGENDA_BODY, line_height=AGENDA_LEADING)
    label, action = card.levels[0]
    cursor = max(244, cursor + 28)
    draw.text((MARGIN, cursor), label, font=AGENDA_LABEL, fill=0)
    lines = wrap_text(draw, action, AGENDA_BODY, width)
    if cursor + 30 + len(lines) * AGENDA_LEADING > 408:
        lines = ["See the family quest for the full idea."]
    _draw_lines(draw, lines, x=MARGIN, y=cursor + 30, f=AGENDA_BODY, line_height=AGENDA_LEADING)
    draw.text((MARGIN, 442), "More ideas and a dinner question in the family quest", font=AGENDA_LABEL, fill=0)
    return to_1bit(img)


def render_trip(card: TripCard, *, today: date | None = None) -> Image.Image:
    today = today or date.today()
    img, draw = new_canvas()
    draw_kicker(draw, "Focus", right=card.dates.upper())

    delta = (card.starts - today).days
    if delta > 0:
        number = str(delta)
        draw.text((MARGIN, 72), number, font=DISPLAY, fill=0)
        number_w = draw.textlength(number, font=DISPLAY)
        draw.text((MARGIN + number_w + 16, 106), "DAYS TO", font=BODY_BOLD, fill=0)
    elif delta == 0:
        draw.text((MARGIN, 80), "TODAY", font=DISPLAY, fill=0)
    else:
        draw.text((MARGIN, 84), "ON TRIP", font=HEADLINE, fill=0)

    draw.text((MARGIN, 162), card.title.upper(), font=HEADLINE, fill=0)
    draw.text((MARGIN, 220), "NEXT", font=KICKER, fill=0)
    action_text = (card.ready or (card.next_action,))[0]
    action_lines = _text_lines(draw, action_text, HEADLINE, WIDTH - MARGIN * 2, 2)
    _draw_lines(draw, action_lines, x=MARGIN, y=250, f=HEADLINE, line_height=36)

    footer_top = 378
    draw.rectangle([MARGIN, footer_top, WIDTH - MARGIN, 452], fill=0)
    rule = _text_lines(draw, card.rule, BODY_BOLD, WIDTH - MARGIN * 2 - 32, 2)
    _draw_lines(draw, rule, x=MARGIN + 16, y=footer_top + 15, f=BODY_BOLD, fill=255, line_height=27)

    return to_1bit(img)


class QuestProvider:
    name = "quest"

    def __init__(self, path: Path | str, *, omit_unavailable: bool = False):
        self.path = Path(path).expanduser()
        self.omit_unavailable = omit_unavailable

    def fetch(self) -> list[SceneSpec]:
        if not self.path.exists():
            if self.omit_unavailable:
                return []
            image = render_notice("Family Quest", "quest source missing", str(self.path))
        else:
            try:
                card = parse_quest(self.path)
                if date.today() > card.valid_until:
                    if self.omit_unavailable:
                        return []
                    image = render_notice("Family Quest", "quest needs a refresh", "choose the next weekly card")
                else:
                    image = render_quest(card)
            except ValueError as exc:
                if self.omit_unavailable:
                    return []
                image = render_notice("Family Quest", "quest source invalid", str(exc))
        return [
            SceneSpec(
                id="family-quest",
                kind="prerendered",
                title="Family Quest",
                priority=90,
                prerendered=image,
            )
        ]


class TripProvider:
    name = "trip"

    def __init__(self, path: Path | str, *, omit_unavailable: bool = False):
        self.path = Path(path).expanduser()
        self.omit_unavailable = omit_unavailable

    def fetch(self) -> list[SceneSpec]:
        if not self.path.exists():
            if self.omit_unavailable:
                return []
            image = render_notice("Trip", "trip source missing", str(self.path))
        else:
            try:
                card = parse_trip(self.path)
                if card.valid_until is None or date.today() > card.valid_until:
                    if self.omit_unavailable:
                        return []
                    image = render_notice("Trip", "trip needs a current date", "Add an explicit Valid until date to the display card.")
                elif card.valid_until < card.starts:
                    raise ValueError("trip Valid until precedes Starts")
                else:
                    image = render_trip(card)
            except ValueError as exc:
                if self.omit_unavailable:
                    return []
                image = render_notice("Trip", "trip source invalid", str(exc))
        return [
            SceneSpec(
                id="trip-feature",
                kind="prerendered",
                title="Trip",
                priority=80,
                prerendered=image,
            )
        ]


def _quest_factory(config: Mapping[str, JSONValue]) -> QuestProvider:
    path = config.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("quest provider requires a non-empty 'path'")
    return QuestProvider(path, omit_unavailable=config.get("omit_unavailable", False))


def _trip_factory(config: Mapping[str, JSONValue]) -> TripProvider:
    path = config.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("trip provider requires a non-empty 'path'")
    return TripProvider(path, omit_unavailable=config.get("omit_unavailable", False))


register_provider("quest", _quest_factory)
register_provider("trip", _trip_factory)


@dataclass(frozen=True)
class WikiCard:
    title: str
    body: str
    valid_until: date


def parse_wiki(path: Path) -> WikiCard:
    fields = _display_fields(path)
    _required(fields, ("title", "body", "valid until"))
    return WikiCard(fields["title"], fields["body"], _iso_date(fields["valid until"], "valid until"))


def render_wiki(card: WikiCard) -> Image.Image:
    img, draw = new_canvas()
    width = WIDTH - 2 * MARGIN
    draw_kicker(draw, "Family wiki", right=f"THRU {card.valid_until:%b %-d}".upper(), label_font=AGENDA_LABEL)
    y = 80
    for text, font, limit, leading in ((card.title, AGENDA_TITLE, 2, 42), (card.body, AGENDA_BODY, 6, 38)):
        lines = wrap_text(draw, text, font, width)
        if len(lines) > limit:
            lines = lines[:limit - 1] + [" ".join(lines[limit - 1:])]
        for line in lines:
            draw.text((MARGIN, y), truncate_text(draw, line, font, width), font=font, fill=0)
            y += leading
        y += 24
    return to_1bit(img)


class WikiProvider:
    name = "wiki"

    def __init__(self, config: Mapping[str, JSONValue]):
        path = config.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("wiki requires an explicit page path")
        self.path = Path(path).expanduser()
        self.omit_unavailable = config.get("omit_unavailable", False)

    def fetch(self) -> list[SceneSpec]:
        try:
            card = parse_wiki(self.path)
            if date.today() > card.valid_until:
                raise ValueError("Expired wiki card")
            image = render_wiki(card)
        except (ValueError, OSError):
            if self.omit_unavailable:
                return []
            image = render_notice("Family wiki", "No current wiki card")
        return [SceneSpec(id="family-wiki", kind="prerendered", title="Family wiki",
                          priority=80, prerendered=image)]


register_provider("wiki", WikiProvider)

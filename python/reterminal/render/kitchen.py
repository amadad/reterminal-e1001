"""Shared drawing helpers for markdown-backed kitchen-display renderers."""

from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from reterminal.config import HEIGHT, WIDTH

FONT_DIR = Path(__file__).parents[1] / "assets" / "fonts"
FONT_FILES = {
    "regular": FONT_DIR / "AtkinsonHyperlegible-Regular.ttf",
    "bold": FONT_DIR / "AtkinsonHyperlegible-Bold.ttf",
}


@lru_cache(maxsize=128)
def font(size: int, weight: str = "regular") -> ImageFont.ImageFont:
    # Pillow otherwise switches shaping engines when an optional system library appears.
    return ImageFont.truetype(str(FONT_FILES[weight]), size, layout_engine=ImageFont.Layout.BASIC)


def to_1bit(img: Image.Image) -> Image.Image:
    return img.point(lambda x: 255 if x >= 192 else 0, mode="1")


def new_canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("L", (WIDTH, HEIGHT), color=255)
    draw = ImageDraw.Draw(img)
    draw.fontmode = "1"  # binary rasterization — prevents antialiased grey pixels after 1-bit threshold
    return img, draw


def truncate_text(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.ImageFont, max_w: int) -> str:
    label = text
    while draw.textlength(label, font=f) > max_w and len(label) > 4:
        label = label[:-2] + "…"
    return label


def draw_source_stamp(
    draw: ImageDraw.ImageDraw,
    source_path: Path | None,
    *,
    stale_after: timedelta | None = None,
    now: datetime | None = None,
) -> None:
    if source_path is None or not source_path.exists():
        return
    mtime = datetime.fromtimestamp(source_path.stat().st_mtime)
    stale = (
        stale_after is not None
        and (now or datetime.now()) - mtime > stale_after
    )
    stamp_font = font(10)
    if stale:
        label = f"STALE  {mtime.strftime('%b %-d %H:%M')}"
        text_w = draw.textlength(label, font=stamp_font)
        pad_x, pad_y = 6, 3
        x1 = WIDTH - 24 - text_w - pad_x * 2
        y1 = HEIGHT - 22 - pad_y
        x2 = WIDTH - 24
        y2 = HEIGHT - 22 + 12 + pad_y
        draw.rectangle([x1, y1, x2, y2], fill=0)
        draw.text((x1 + pad_x, y1 + pad_y - 1), label, font=stamp_font, fill=255)
    else:
        stamp = mtime.strftime("UPDATED %b %-d %H:%M")
        text_w = draw.textlength(stamp, font=stamp_font)
        draw.text((WIDTH - 24 - text_w, HEIGHT - 18), stamp, font=stamp_font, fill=0)


# ── design system ──────────────────────────────────────────────────────────
# The code half of the kitchen-display design system; docs/design.md is the
# intent half. Renderers compose from these tokens instead of hardcoding sizes,
# margins, and header drawing, so the slots share one visual language (unity)
# while their bodies stay free to differ (not uniformity). The snapshot goldens
# in tests/test_renderer_snapshots.py pin the result — change a token here,
# update docs/design.md in the same edit, and re-pin the goldens.

# Spacing: one base unit; every margin/gap is a multiple, for shared rhythm.
BASE = 8
MARGIN = 3 * BASE  # 24 — outer frame
GUTTER = 3 * BASE  # 24 — column gap

# Type ladder (Atkinson Hyperlegible): a finite, named set of roles. Renderers reference
# the role, not a raw size. Dense compositions (the missions 4-up grid) may
# step a role down one rung inside a cell — the one documented exception.
KICKER = font(13, "bold")    # slot label (top-left, UPPERCASE); also column heads
META = font(16)              # dates, counts, secondary text
SUBHEAD = font(18, "bold")   # in-body section header (TODAY, RECENT, UP NEXT)
BODY = font(22)              # primary list text
BODY_BOLD = font(22, "bold")
HEADLINE = font(28, "bold")  # hero / item headline
DISPLAY = font(54, "bold")   # big numerals (countdowns)

# Everyday calendar pages use a larger reading scale for the physical panel.
AGENDA_BODY = font(28)
AGENDA_LABEL = font(18, "bold")
AGENDA_TITLE = font(34, "bold")
AGENDA_LEADING = 36
AGENDA_BODY_BOLD = font(28, "bold")
# Dense agenda rows (Now, Week, Weekend): one event per line, time in a gutter.
AGENDA_ROW = font(24)
AGENDA_ROW_LEADING = 28

# Iconography: the one canonical tag→shape map (viz.py owns the primitives),
# centralized so events and comingup share it instead of each defining a copy.
TAG_SHAPES = {
    "trip": "triangle",
    "school": "square",
    "event": "circle",
    "performance": "diamond",
    "camp": "triangle_outline",
    "celebration": "star",
}
DEFAULT_SHAPE = "dot"


def shape_for(tag: str | None) -> str:
    return TAG_SHAPES.get((tag or "").lower(), DEFAULT_SHAPE)


def draw_kicker(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    right: str | None = None,
    label_font: ImageFont.ImageFont = KICKER,
) -> int:
    """Standard slot header: UPPERCASE kicker at the top-left, optional
    right-aligned meta on the same baseline. Returns the y where body content
    should begin, so every slot opens the same way.
    """
    draw.text((MARGIN, MARGIN), text.upper(), font=label_font, fill=0)
    if right:
        w = draw.textlength(right, font=label_font)
        draw.text((WIDTH - MARGIN - w, MARGIN), right, font=label_font, fill=0)
    return MARGIN + 4 * BASE  # body top = 56


def draw_rule(draw: ImageDraw.ImageDraw, y: int, *, x0: int = MARGIN, x1: int | None = None) -> None:
    """A standard 1px rule inset to the margins."""
    draw.line([(x0, y), (WIDTH - MARGIN if x1 is None else x1, y)], fill=0, width=1)


def render_notice(title: str, message: str, detail: str | None = None) -> Image.Image:
    img, draw = new_canvas()
    draw_kicker(draw, title, label_font=AGENDA_LABEL)
    draw.text((MARGIN, 190), truncate_text(draw, message, AGENDA_TITLE, WIDTH - 2 * MARGIN), font=AGENDA_TITLE, fill=0)
    if detail:
        draw.text((MARGIN, 238), truncate_text(draw, detail, BODY, WIDTH - 2 * MARGIN), font=BODY, fill=0)
    return to_1bit(img)


def draw_calendar_stamp(
    draw: ImageDraw.ImageDraw,
    source_path: Path | None,
    *,
    checked_at: datetime | None = None,
    now: datetime | None = None,
) -> None:
    """Readable source freshness; rendering an old source never renews it."""
    if checked_at is None:
        if source_path is None or not source_path.exists():
            return
        updated = datetime.fromtimestamp(source_path.stat().st_mtime)
        prefix = "Source updated"
    else:
        updated = checked_at
        prefix = "Source checked"
    clock = now or datetime.now(updated.tzinfo)
    if clock.tzinfo is None and updated.tzinfo is not None:
        clock = clock.replace(tzinfo=updated.tzinfo)
    stale = clock - updated > timedelta(hours=2)
    label = f"{prefix} {updated:%b %-d · %-I:%M%p}"
    if stale:
        label = "STALE · " + label
    draw_rule(draw, 446)
    draw.text((MARGIN, 450), label, font=AGENDA_LABEL, fill=0)


def stamp_slot_indicator(image: Image.Image, slot: int, total_slots: int) -> Image.Image:
    """Stamp a subtle monochrome page-dot indicator (● ○ ○ ○) in the bottom-right corner."""
    if total_slots <= 1 or not 0 <= slot < total_slots:
        return image
    canvas = image.copy()
    draw = ImageDraw.Draw(canvas)
    draw.fontmode = "1"
    radius = 3
    spacing = 12
    total_w = (total_slots - 1) * spacing + radius * 2
    x0 = WIDTH - MARGIN - total_w
    cy = HEIGHT - 15
    # Small white halo so dots stay legible over any footer rule or texture.
    draw.rectangle(
        [x0 - 5, cy - radius - 4, WIDTH - MARGIN + 5, cy + radius + 4],
        fill=255 if canvas.mode != "1" else 1,
    )
    ink = 0
    for idx in range(total_slots):
        cx = x0 + radius + idx * spacing
        box = [cx - radius, cy - radius, cx + radius, cy + radius]
        if idx == slot:
            draw.ellipse(box, fill=ink, outline=ink)
        else:
            draw.ellipse(box, outline=ink, width=1)
    return canvas


class CardBuilder:
    """Vertical-flow layout helper for 800×480 monochrome kitchen cards.

    Tracks the vertical cursor ``y`` automatically so new cards can compose
    kicker, headings, wrapped body text, rules, and footers without hand-coding
    pixel offsets.
    """

    def __init__(self, kicker: str, *, right: str | None = None, label_font: ImageFont.ImageFont = AGENDA_LABEL):
        self.image, self.draw = new_canvas()
        self.width = WIDTH - 2 * MARGIN
        self.y = draw_kicker(self.draw, kicker, right=right, label_font=label_font) + 8

    def space(self, px: int = BASE * 2) -> CardBuilder:
        self.y += px
        return self

    def rule(self, *, gap_before: int = 8, gap_after: int = 12) -> CardBuilder:
        self.y += gap_before
        draw_rule(self.draw, self.y)
        self.y += gap_after
        return self

    def text(
        self,
        content: str,
        *,
        face: ImageFont.ImageFont = AGENDA_BODY,
        leading: int = AGENDA_LEADING,
        max_lines: int = 2,
        gap_after: int = 10,
    ) -> CardBuilder:
        from reterminal.render.layout import clamp_lines, wrap_text

        lines = clamp_lines(self.draw, wrap_text(self.draw, content, face, self.width), face, self.width, max_lines)
        for line in lines:
            self.draw.text((MARGIN, self.y), line, font=face, fill=0)
            self.y += leading
        self.y += gap_after
        return self

    def footer(self, content: str, *, face: ImageFont.ImageFont = AGENDA_LABEL) -> CardBuilder:
        draw_rule(self.draw, 446)
        self.draw.text((MARGIN, 452), truncate_text(self.draw, content, face, self.width), font=face, fill=0)
        return self

    def build(self) -> Image.Image:
        return to_1bit(self.image)

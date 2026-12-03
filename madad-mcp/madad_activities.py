"""Project the existing household playbooks into short, source-linked activity options."""

import re
from datetime import datetime, timezone
from madad_wiki import source_file
from typing import Literal

from typing_extensions import TypedDict


class Activity(TypedDict):
    title: str
    instruction: str
    kind: str
    minutes: int | None
    timing_basis: str
    materials: list[str] | None
    help: str
    children: list[str]
    source: str


class ActivitiesResult(TypedDict):
    checked_at: str
    activities: list[Activity]
    sources: list[dict[str, object]]
    matching_count: int


def section(text, title):
    match = re.search(r"(?m)^(#{2,3}) " + re.escape(title) + r"\s*$", text)
    if not match:
        return ""
    rest = text[match.end() :]
    return re.split(r"(?m)^#{1," + str(len(match[1])) + r"} ", rest, maxsplit=1)[0]


# Short versions of activities the source explicitly names. Materials and help describe the
# version suggested here; timed Weekly Rhythm rows supply their own duration.
RHYTHM = (
    (
        "mental math",
        "Make a mental-math puzzle",
        "Pick a number, invent three clues, then check the answer.",
        [],
    ),
    (
        "writing",
        "Write a short scene",
        "Give a character a problem and write how they solve it.",
        ["paper", "pencil"],
    ),
    (
        "reading / read-aloud",
        "Read a chapter",
        "Choose a book you can read yourself. Stop after one chapter or when time is up.",
        ["book"],
    ),
    (
        "instrument practice",
        "Play a familiar piece",
        "Pick a piece you already know and practice one tricky phrase.",
        ["instrument"],
    ),
    (
        "lab notebook",
        "Make a notebook entry",
        "Draw or describe one thing you noticed today.",
        ["notebook", "pencil"],
    ),
)

CHORES = (
    ("make bed", "Make the bed", "Straighten the bedding and put the pillows back.", 5, []),
    (
        "tidy one zone",
        "Tidy one small area",
        "Pick one shelf or part of the floor. Put its things away.",
        5,
        [],
    ),
    (
        "pack and plan for an outing",
        "Make an outing packing list",
        "Choose an outing and list what you would bring.",
        10,
        ["paper", "pencil"],
    ),
)


def curriculum_cards(text, page):
    cards = []
    for duration, wording in re.findall(
        r"(?m)^- \*\*(\d+)(?:[-–]\d+)? minutes?(?: or one chapter)?:\*\* (.+)$",
        section(text, "Weekly Rhythm"),
    ):
        for phrase, title, instruction, materials in RHYTHM:
            if phrase in wording.casefold():
                cards.append(
                    {
                        "title": title,
                        "instruction": instruction,
                        "kind": "activity",
                        "minutes": int(duration),
                        "timing_basis": "wiki practice block",
                        "materials": materials,
                        "help": "independent",
                        "children": [],
                        "source": f"{page}#weekly-rhythm",
                    }
                )
    return cards


def training_cards(text, page):
    cards = []
    ladder = section(text, "Summer Life Skills Ladder")
    for names, wording in re.findall(
        r"(?m)^- \*\*([^*]+?):\*\* ([^\n]*(?:\n[ \t]+[^\n]+)*)", ladder
    ):
        for phrase, title, instruction, minutes, materials in CHORES:
            if phrase in " ".join(wording.lower().split()):
                cards.append(
                    {
                        "title": title,
                        "instruction": instruction + " Practice with an adult when learning it.",
                        "kind": "chore",
                        "minutes": minutes,
                        "timing_basis": "suggested timebox",
                        "materials": materials,
                        "help": "together",
                        "children": [n.strip() for n in names.split("/")],
                        "source": f"{page}#summer-life-skills-ladder",
                    }
                )
    making = section(text, "Thinking And Making").casefold()
    for evidence, title, instruction, materials in (
        (
            "building",
            "Build a bridge",
            "Use blocks to build a bridge that can stand on its own.",
            ["blocks"],
        ),
        (
            "drawing plans",
            "Draw a plan",
            "Pick something you want to make. Sketch it and label three parts.",
            ["paper", "pencil"],
        ),
    ):
        if evidence in making:
            cards.append(
                {
                    "title": title,
                    "instruction": instruction,
                    "kind": "activity",
                    "minutes": 10,
                    "timing_basis": "suggested timebox",
                    "materials": materials,
                    "help": "independent",
                    "children": [],
                    "source": f"{page}#thinking-and-making",
                }
            )
    return cards


def find_kids_activities(
    minutes: int = 20,
    available_materials: list[str] | None = None,
    help: Literal["any", "independent", "together"] = "any",
    kind: Literal["any", "activity", "chore"] = "any",
    child: str | None = None,
    limit: int = 8,
) -> ActivitiesResult:
    """Suggest at-home versions of activities in the family wiki. Filter by a time budget,
    supplies, adult participation, or child. Empty supplies means no materials. Independent
    options assume a child already able to do that activity. Timeboxes are labelled estimates."""
    if not 1 <= minutes <= 1440 or not 1 <= limit <= 30:
        raise ValueError("Use a positive minute budget up to one day and a limit of 1–30.")
    materials = (
        None if available_materials is None else {s.strip().casefold() for s in available_materials}
    )
    sources, cards = [], []
    for filename, get_cards in (
        ("family-summer-kids-curriculum-playbook.md", curriculum_cards),
        ("family-kids-training-playbook.md", training_cards),
    ):
        try:
            text = source_file(filename.removesuffix(".md")).read_text()
        except (OSError, ValueError):
            sources.append({"page": filename, "status": "unavailable"})
            continue
        changed = re.search(r"(?m)^last_updated:\s*(\d{4}-\d{2}-\d{2})\s*$", text)
        extracted = get_cards(text, filename)
        sources.append(
            {
                "page": filename,
                "updated_on": changed[1] if changed else None,
                "status": "available" if extracted else "no supported entries",
            }
        )
        cards.extend(extracted)
    matches = [
        c
        for c in cards
        if c["minutes"] <= minutes
        and (materials is None or set(c["materials"]) <= materials)
        and (help == "any" or c["help"] == help)
        and (kind == "any" or c["kind"] == kind)
        and (
            not child
            or not c["children"]
            or child.casefold().strip() in [n.casefold() for n in c["children"]]
        )
    ]
    matches.sort(key=lambda c: (-c["minutes"], c["title"]))
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "sources": sources,
        "matching_count": len(matches),
        "activities": matches[:limit],
    }

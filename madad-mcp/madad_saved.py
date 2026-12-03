"""Short family-facing cards from selected Wiki sources and explicitly shared links."""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from madad_activities import find_kids_activities, section
from madad_wiki import source_file, wiki_root


def saved_walks(path):
    """Read the existing family wiki's Outdoors table. Dated plans are not evergreen."""
    walks = []
    section = ""
    for line in Path(path).expanduser().read_text().splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        if section != "Outdoors" or not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) == 3 and cells[1].casefold() in {
            "short local outing",
            "a few hours",
            "half day",
        }:
            walks.append(
                {
                    "title": cells[0],
                    "time_needed": cells[1],
                    "note": cells[2],
                    "source": "Family outing ideas · Outdoors",
                    "access": "unverified",
                }
            )
    return walks


def web_url(value):
    try:
        address = urlsplit(value)
        if (
            address.scheme in {"http", "https"}
            and address.hostname
            and not address.username
            and not address.password
        ):
            return value
    except (ValueError, TypeError):
        pass
    return ""


def card(group, title, detail, source, *, hint="", url="", place="", identity=""):
    return {
        "id": hashlib.sha256(
            (group + "\n" + (identity or title.strip().casefold())).encode()
        ).hexdigest()[:20],
        "group": group,
        "title": title,
        "detail": detail,
        "source": source,
        "hint": hint,
        "url": web_url(url),
        "place": place,
    }


def food_cards(text):
    for line in section(text, "Index").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) != 5 or not (
            link := re.search(r"\]\((https?://[^)]+)\)", cells[4])
        ):
            continue
        name, cuisine, scope, address, _ = cells
        yield card(
            "eat",
            name,
            f"{cuisine}. {scope}.",
            "Family food list",
            url=link[1],
            place=address,
            hint="Food to try",
        )


def tagged_captures(folder):
    # Drop writes JSON-quoted fields, then a Markdown body. Only an explicit
    # destination in the owner's note admits a link to this family view.
    for path in sorted(folder.glob("*/capture.md"), reverse=True):
        if path.is_symlink() or path.parent.is_symlink():
            continue
        try:
            with path.open() as stream:
                if stream.readline().strip() != "---":
                    continue
                header = {}
                for line in stream:
                    if line.strip() == "---":
                        break
                    key, _, value = line.partition(":")
                    if key in {"note", "title", "url", "source_type"}:
                        header[key] = json.loads(value)
                else:
                    continue
            note = re.fullmatch(
                r"(?:family(?:\s*:\s*(.*))?|#family(?:[\s:]+(.*))?)",
                header.get("note", "").strip(),
                flags=re.I | re.S,
            )
            if not note:
                continue
            if header.get("source_type") != "link" or not web_url(
                header.get("url", "")
            ):
                continue
            host = urlsplit(header["url"]).hostname
            title = header.get("title") or host
            description = (note[1] or note[2] or "").strip()
            if description and title.casefold().removeprefix(
                "www."
            ) == host.casefold().removeprefix("www."):
                title = description.splitlines()[0][:90]
            yield card(
                "shared",
                title,
                description or "A link saved for the family.",
                "Family share",
                hint="Saved link",
                url=header["url"],
                identity=header["url"],
            )
        except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
            continue


def clubhouse_ideas() -> str:
    """Kid-facing saved ideas, with links back to public sources where available."""
    ideas = []
    unavailable = []
    calendar = os.environ.get("FAMILY_CALENDAR")
    picks_path = os.environ.get("MADAD_CLUBHOUSE_PICKS")
    if not picks_path and calendar:
        picks_path = str(Path(calendar).expanduser().parent / "clubhouse-picks.json")
    if picks_path and Path(picks_path).expanduser().is_file():
        for item in json.loads(Path(picks_path).expanduser().read_text()):
            if item["group"] not in {"go", "make", "eat", "shared"}:
                raise ValueError("Unknown family pick category")
            ideas.append(card(**item))
    captures = Path(
        os.environ.get(
            "MADAD_CLUBHOUSE_CAPTURES", wiki_root().parents[1] / "raw/library/captures"
        )
    ).expanduser()
    if captures.is_dir():
        ideas.extend(tagged_captures(captures))
    else:
        unavailable.append("Shared links")
    try:
        for walk in saved_walks(source_file("family-outing-ideas")):
            detail = re.sub(r"(?: in)?\s*\[\[.*?\]\]", "", walk["note"]).strip(" ;.")
            ideas.append(
                card(
                    "go",
                    walk["title"],
                    detail.capitalize() + ".",
                    walk["source"],
                    hint=walk["time_needed"],
                    place=walk["title"] + ", Long Island, NY",
                )
            )
    except (OSError, ValueError):
        unavailable.append("Saved walks")
    try:
        ideas.extend(food_cards(source_file("travel-nyc-halal-food-index").read_text()))
    except (OSError, ValueError):
        unavailable.append("Food list")
    activities = find_kids_activities(minutes=30, limit=30)
    if any(item["status"] != "available" for item in activities["sources"]):
        unavailable.append("Activity playbooks")
    for activity in activities["activities"]:
        materials = ", ".join(activity["materials"] or [])
        detail = activity["instruction"] + (
            f" You'll need {materials}." if materials else ""
        )
        ideas.append(
            card(
                "make",
                activity["title"],
                detail,
                "Family activity book",
                hint=f"About {activity['minutes']} min",
            )
        )
    unique = {}
    for idea in ideas:
        unique.setdefault(idea["id"], idea)
    return json.dumps(
        {"ideas": list(unique.values()), "unavailable": unavailable}, ensure_ascii=False
    )


def load_clubhouse_preferences(db_path: Path | None = None) -> tuple[set[str], set[str]]:
    """Return ``(liked_ids, hidden_ids)`` from the local Clubhouse SQLite picks store."""
    raw = db_path or os.environ.get("MADAD_CLUBHOUSE_STATE")
    path = Path(raw).expanduser() if raw else Path(__file__).resolve().parent.parent / "artifacts/local/clubhouse-picks.sqlite3"
    if not path.is_file():
        return set(), set()
    liked: set[str] = set()
    hidden: set[str] = set()
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
            for idea, status in db.execute("SELECT idea, status FROM picks"):
                if status == "hidden":
                    hidden.add(idea)
                elif status == "liked":
                    liked.add(idea)
    except (OSError, sqlite3.Error):
        return set(), set()
    return liked - hidden, hidden

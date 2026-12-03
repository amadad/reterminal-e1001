"""Search topic-scoped wiki sections and read them at the source, without a second index."""

import json
import os
import re
from pathlib import Path
from typing_extensions import TypedDict

TOPICS = {
    "school": ["family-glenwood-landing-school-year-2026-27", "family-awards-opportunities"],
    "kids-activities": [
        "family-kids-training-playbook",
        "family-summer-kids-curriculum-playbook",
        "family-fall-2026-activities",
    ],
    "outings": ["family-outing-ideas", "family-forest-walk-rotation"],
    "food": ["travel-nyc-halal-food-index"],
}


def wiki_root():
    return Path(os.environ.get("MADAD_FAMILY_WIKI", "~/wiki/pages/madad")).expanduser().resolve()


def topics():
    config = os.environ.get("MADAD_WIKI_TOPICS")
    mapping = json.loads(Path(config).expanduser().read_text()) if config else TOPICS
    if not isinstance(mapping, dict) or not all(
        isinstance(k, str)
        and re.fullmatch(r"[a-z0-9][a-z0-9-]*", k)
        and isinstance(v, list)
        and all(isinstance(p, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", p) for p in v)
        for k, v in mapping.items()
    ):
        raise ValueError("Invalid wiki topic map.")
    return mapping


def source_file(page):
    root = wiki_root()
    path = (root / (page + ".md")).resolve()
    if path.parent != root or page not in {p for pages in topics().values() for p in pages}:
        raise ValueError("Page is outside the configured family wiki topics.")
    return path


def outline(page, text):
    body = re.sub(r"\A---\s*\n.*?\n---[ \t]*\n", "", text, count=1, flags=re.S)
    headings, used, fence = [], {}, ""
    lines = body.splitlines()
    for n, line in enumerate(lines):
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = ""
            continue
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line) if not fence else None
        if match:
            title = match[2]
            base = re.sub(r"[^\w-]+", "-", title.casefold()).strip("-") or "section"
            used[base] = used.get(base, 0) + 1
            slug = base if used[base] == 1 else f"{base}-{used[base]}"
            headings.append((n, title, slug))
    if not headings or headings[0][0] != 0:
        headings.insert(0, (0, page, "overview"))
    return [
        {
            "title": title,
            "slug": slug,
            "uri": f"madad://wiki/{page}/{slug}",
            "text": "\n".join(
                lines[n : headings[i + 1][0] if i + 1 < len(headings) else len(lines)]
            ).strip(),
        }
        for i, (n, title, slug) in enumerate(headings)
    ]


def available(page):
    try:
        return source_file(page).is_file()
    except (OSError, ValueError):
        return False


def wiki_index() -> str:
    """Family wiki topics and their canonical pages. Search results link to individual sections."""
    return json.dumps(
        {
            t: [{"page": p, "uri": f"madad://wiki/{p}", "available": available(p)} for p in pages]
            for t, pages in topics().items()
        },
        ensure_ascii=False,
    )


def wiki_page(page: str) -> str:
    """Read the original Markdown of a configured family wiki page."""
    return source_file(page).read_text()


def wiki_section(page: str, section: str) -> str:
    """Read the exact section identified in a wiki search result."""
    for row in outline(page, wiki_page(page)):
        if row["slug"] == section:
            return row["text"]
    raise ValueError("Unknown section on this wiki page.")


class WikiResult(TypedDict):
    hits: list[dict[str, str]]
    total: int
    next_offset: int | None
    unavailable_pages: list[str]


def search_family_wiki(
    query: str = "", topic: str | None = None, offset: int = 0, limit: int = 8
) -> WikiResult:
    """Find family wiki sections by topic or keywords. Read the returned madad:// URI for context.
    Use madad://wiki for the topic directory. Blank queries list pages. Search stays on this machine."""
    catalog = topics()
    if topic is not None and topic not in catalog:
        raise ValueError("Unknown wiki topic. Read madad://wiki for available topics.")
    if not (0 <= offset and 1 <= limit <= 50 and len(query) <= 250):
        raise ValueError("Invalid wiki search range.")
    terms = re.findall(r"[\w]+", query.casefold())
    ranked, unavailable = [], []
    for group, pages in catalog.items():
        if topic and group != topic:
            continue
        for page in pages:
            try:
                rows = outline(page, wiki_page(page))
            except (OSError, ValueError):
                unavailable.append(page)
                continue
            for row in rows if terms else rows[:1]:
                caption = f"{group} {page.replace('-', ' ')} {row['title']}".casefold()
                body = row["text"].casefold()
                if not all(k in caption or k in body for k in terms):
                    continue
                score = sum(3 * (k in caption) + (k in body) for k in terms)
                where = min((body.index(k) for k in terms if k in body), default=0)
                excerpt = " ".join(row["text"][max(0, where - 40) : where + 160].split())
                ranked.append(
                    (
                        -score,
                        {
                            "topic": group,
                            "page": page,
                            "heading": row["title"],
                            "uri": row["uri"] if terms else f"madad://wiki/{page}",
                            "excerpt": excerpt,
                        },
                    )
                )
    ranked.sort(key=lambda item: item[0])
    return {
        "hits": [v for _, v in ranked[offset : offset + limit]],
        "total": len(ranked),
        "next_offset": offset + limit if offset + limit < len(ranked) else None,
        "unavailable_pages": unavailable,
    }

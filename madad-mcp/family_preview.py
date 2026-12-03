"""A local family overview assembled from the MCP responses."""

from html import escape


FONT_CSS = (
    "@font-face{font-family:Atkinson;src:url('fonts/AtkinsonHyperlegible-Regular.ttf')}"
    "@font-face{font-family:Atkinson;font-weight:700;src:url('fonts/AtkinsonHyperlegible-Bold.ttf')}"
)


def family_html(school, activities, wiki, media):
    parts = [
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
        '<title>Family overview</title><style>' + FONT_CSS + 'body{font:18px/1.5 Atkinson,system-ui;color:#172c26;background:#faf9f4;max-width:760px;margin:auto;padding:24px}h1,h2{font-family:Atkinson,system-ui}h1{font-size:3rem;margin:12px 0}h2{margin:28px 0 8px}table{border-collapse:collapse;width:100%;max-width:580px}th,td{border-bottom:1px solid #bec7bf;text-align:left;padding:6px}ul{padding-left:22px}li{margin-bottom:6px}small{color:#46554e}a{color:#205841}p{margin:6px 0}</style><main><h1>Family overview</h1><a href="index.html">Compare outings and places to eat</a>',
    ]
    if school:
        grades = school["grades"]
        parts.append(f"<h2>{escape(school['student'])} · School</h2>")
        parts.append(
            f"<p>Quarter grades · {escape(grades['status'])} · checked {escape(grades['checked_on'] or '—')}</p>"
        )
        if grades["courses"]:
            parts.append(
                f"<table><tr><th>Course</th><th>{escape(grades.get('previous_quarter') or 'Previous')}</th><th>{escape(grades.get('current_quarter') or 'Current')}</th></tr>"
            )
            parts.extend(
                f"<tr><td>{escape(c['course'])}</td><td>{escape(c['previous_mark'] or '—')}</td><td>{escape(c['mark'] or '—')}</td></tr>"
                for c in grades["courses"]
            )
            parts.append("</table>")
        for label, source, field in [
            ("Due this week", "assignments", "upcoming"),
            ("Recent tests and quizzes", "assignments", "recent_scores"),
            ("Flagged missing in Classroom", "classroom", "flagged_missing"),
        ]:
            data = school[source]
            parts.append(
                f"<details><summary>{label} · {escape(data['status'])} · {len(data[field])} listed</summary><p>Checked {escape(data['checked_on'] or '—')}</p><ul>"
            )
            parts.extend(
                f"<li>{escape(r['title'])} · {escape(r['course'])} {escape(r['detail'])}</li>"
                for r in data[field]
            )
            parts.append("</ul></details>")
    parts.append("<h2>Things the kids can do</h2><ul>")
    for card in activities["activities"]:
        parts.append(
            f"<li><strong>{escape(card['title'])}</strong> · {card['minutes']} min · {escape(card['help'])}<br>{escape(card['instruction'])}</li>"
        )
    parts.append("</ul>")
    if not activities["activities"]:
        parts.append("<p>No fitting activity from the configured playbooks.</p>")
    parts.append("<h2>Family wiki</h2>")
    for name, pages in wiki.items():
        parts.append(
            f"<details><summary>{escape(name.replace('-', ' ').capitalize())}</summary><ul>"
        )
        parts.extend(
            f"<li>{escape(p['page'].replace('-', ' '))} · <code>{escape(p['uri'])}</code></li>"
            for p in pages
            if p["available"]
        )
        parts.append("</ul></details>")
    parts.append("<h2>Viewing activity</h2>")
    for title, source, key, status in [
        ("Playing on Plex", "plex", "current", "current_status"),
        ("Plex history", "plex", "history", "history_status"),
        ("Netflix profile export", "netflix", "history", "status"),
    ]:
        info = media[source]
        parts.append(f"<p><strong>{title}</strong> · {escape(info[status].replace('_', ' '))}</p>")
        if info[key]:
            parts.append("<ul>")
            for row in info[key]:
                label = " · ".join(
                    v
                    for v in (
                        row.get("series"),
                        row["title"],
                        row.get("state") or row.get("viewed_at") or row.get("viewed_on"),
                    )
                    if v
                )
                parts.append(f"<li>{escape(label)}</li>")
            parts.append("</ul>")
        elif info[status] == "available":
            parts.append("<p>No movie or episode entries returned.</p>")
    parts.append(
        f"<small>Viewing sources checked {escape(media['checked_at'])}</small></main></html>"
    )
    return "".join(parts)

"""The daily page: one self-contained HTML file for when the app is not open."""

from __future__ import annotations

import html
from typing import Any, Dict, List, Optional

from .priority import parse_when

CSS = """
:root {
  color-scheme: light dark;
  --bg: #f6f7f5; --card: #fff; --ink: #18211d; --muted: #5a6660;
  --line: #dde2de; --accent: #22594a; --late: #a8341c;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #121614; --card: #1a201d; --ink: #e8ece9; --muted: #9aa69f;
    --line: #2b332f; --accent: #86c9b3; --late: #f0937b;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0 auto; max-width: 720px; padding: 48px 24px 80px;
  background: var(--bg); color: var(--ink);
  font: 16px/1.5 -apple-system, system-ui, sans-serif;
}
h1 { font-size: 1.9rem; line-height: 1.15; letter-spacing: -.02em; margin: 0; text-wrap: balance; }
h2 { font-size: 1rem; margin: 36px 0 6px; }
h2.late, .late .when { color: var(--late); }
p { margin: 4px 0; }
.sub, .meta { color: var(--muted); }
.meta { font-size: .875rem; }
.warn { border-left: 3px solid var(--late); padding: 4px 12px; margin: 16px 0; }
.next { background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 18px 20px; margin-top: 28px; }
.next strong { font-size: 1.2rem; }
ul { list-style: none; margin: 0; padding: 0; }
li { display: flex; gap: 20px; justify-content: space-between; padding: 10px 0; border-top: 1px solid var(--line); }
.when { flex: none; text-align: right; font-size: .875rem; font-variant-numeric: tabular-nums; }
a { color: inherit; text-decoration-color: var(--muted); text-underline-offset: 3px; }
a:hover { color: var(--accent); }
footer { margin-top: 48px; color: var(--muted); font-size: .8125rem; }
"""

# The page is opened later and possibly elsewhere, so the reader's own clock
# format wins. Without JavaScript the plain text below stays.
LOCAL_TIMES = """
for (const t of document.querySelectorAll("time")) {
  t.textContent = new Date(t.dateTime).toLocaleString([], {weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit"});
}
"""

SECTIONS = (
    ("late", "Late"),
    ("today", "Today"),
    ("tomorrow", "Tomorrow"),
    ("week", "Next 7 days"),
)


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _time(iso: Optional[str]) -> str:
    moment = parse_when(iso)
    if moment is None:
        return ""
    return '<time datetime="{}">{}</time>'.format(
        esc(iso), esc(moment.astimezone().strftime("%a %d %b, %H:%M"))
    )


def _title(item: Dict[str, Any]) -> str:
    url = item.get("url") or ""
    if url.startswith(("https://", "http://")):
        return '<a href="{}">{}</a>'.format(esc(url), esc(item["title"]))
    return esc(item["title"])


def _meta(item: Dict[str, Any], *extra: str) -> str:
    points = "{:g} points".format(item["points"]) if item.get("points") else ""
    return esc(" · ".join(bit for bit in (item.get("course"), points) + extra if bit))


def build(
    data: Dict[str, Any], last_sync: Optional[str] = None, warnings: Optional[List[str]] = None
) -> str:
    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>{} · Canvas Brief</title><style>{}</style></head><body><main>".format(
            esc(data["headline"]), CSS
        ),
        '<h1>{}</h1><p class="sub">{}</p>'.format(esc(data["headline"]), esc(data["detail"])),
    ]
    parts += ['<p class="warn">{}</p>'.format(esc(warning)) for warning in warnings or []]

    focus = data["focus"]
    if focus:
        parts.append(
            '<section class="next"><p class="meta">Do next</p><strong>{}</strong>'
            '<p class="meta">{}</p><p>{}</p></section>'.format(
                _title(focus), _meta(focus), esc(", ".join(focus["reasons"]).capitalize())
            )
        )
    for name, label in SECTIONS:
        items = data["groups"][name]
        if not items:
            continue
        parts.append('<section class="{0}"><h2 class="{0}">{1}</h2><ul>'.format(name, label))
        for item in items:
            parts.append(
                '<li><div>{}<p class="meta">{}</p></div><span class="when">{}</span></li>'.format(
                    _title(item), _meta(item, item.get("note") or ""), _time(item["due"])
                )
            )
        parts.append("</ul></section>")

    parts.append("</main><footer>")
    if last_sync:
        parts.append("Synced with Canvas {}. ".format(_time(last_sync)))
    parts.append("Made on this Mac. Nothing was uploaded.</footer>")
    parts.append("<script>{}</script></body></html>".format(LOCAL_TIMES))
    return "\n".join(parts)

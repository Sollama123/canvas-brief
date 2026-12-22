"""What is due, what matters and what to do next.

The app, the daily page and the notification all read this one answer, so they
can never disagree about what is still open.

A *past due date* is not the same as *work you owe*. Canvas grades most work, so
anything submitted, graded or excused is done and disappears. What is left past
its date is either flagged missing by Canvas (late), or unclear, and those two
are kept apart.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from . import store
from .priority import classify, parse_when, score_item

# Canvas keeps missing work around all term. After this long it stops being
# urgent and moves to the "worth checking" group.
LATE_DAYS = 21

GROUPS = ("late", "today", "tomorrow", "week", "later", "check", "undated", "away")
# What a student can act on now, and what "do next" is chosen from.
DUE_SOON = ("late", "today", "tomorrow", "week")


def assemble(conn: Any, cfg: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    reference = now or datetime.now(timezone.utc)
    courses = course_table(conn)
    by_id = {course["id"]: course for course in courses}
    actions = store.get_actions(conn)
    base = cfg.get("canvas_base_url") or ""

    groups: Dict[str, List[Dict[str, Any]]] = {name: [] for name in GROUPS}
    for row in store.open_assignments(conn) + store.open_planner(conn):
        due = parse_when(row["due_at"])
        kind = classify(row.get("plannable_type") or "assignment", row["title"] or "")
        group, note = _place(row, kind, due, actions.get(str(row["id"])), reference)
        if group is None:
            continue
        course = by_id.get(str(row["course_id"] or ""), {})
        scored = score_item(
            title=row["title"] or "",
            kind=row.get("plannable_type") or "assignment",
            due=due,
            points_possible=row["points"],
            course_score=course.get("score"),
            now=reference,
        )
        groups[group].append(
            {
                "id": str(row["id"]),
                "title": row["title"] or "Untitled",
                "course": course.get("name", ""),
                "course_id": course.get("id", ""),
                "kind": kind,
                "due": due.isoformat() if due else None,
                "date": due.astimezone().date().isoformat() if due else None,
                "hours": scored["hours"],
                "points": row["points"],
                "missing": bool(row["missing"]),
                "url": urljoin(base + "/", row["html_url"]) if row["html_url"] else "",
                "group": group,
                "note": note,
                "restorable": str(row["id"]) in actions,
                "score": scored["score"],
                "reasons": scored["reasons"],
            }
        )

    for name, items in groups.items():
        items.sort(key=lambda item: (item["due"] or "", item["course"], item["title"]))
        if name in ("late", "check"):
            items.reverse()  # the most recent is the most likely to still count

    actionable = [i for name in DUE_SOON for i in groups[name] if i["kind"] != "event"]
    ahead = [i for i in groups["later"] if i["kind"] != "event"]
    focus = max(actionable, key=lambda i: i["score"]) if actionable else ahead[0] if ahead else None
    headline, detail = _headline(groups, bool(courses))
    return {
        "generated_at": reference,
        "headline": headline,
        "detail": detail,
        "focus": focus,
        "groups": groups,
        "courses": courses,
    }


def _place(
    row: Dict[str, Any],
    kind: str,
    due: Optional[datetime],
    action: Optional[str],
    now: datetime,
) -> Tuple[Optional[str], str]:
    """Which group an open item belongs in, and what to say about it."""
    lock = parse_when(row.get("lock_at"))
    closed = lock is not None and lock <= now
    note = "Handed back to do again" if row.get("redo") else ""

    if due is None:
        group = None if closed else "undated"
    elif due >= now:
        days = (due.astimezone().date() - now.astimezone().date()).days
        group = (
            "today" if days == 0 else "tomorrow" if days == 1 else "week" if days <= 7 else "later"
        )
    elif kind == "event":
        group = None
    else:
        recent = now - due <= timedelta(days=LATE_DAYS)
        if row["missing"] or row.get("redo"):
            group = "late" if recent and not closed else "check"
            if closed:
                note = "Closed in Canvas. Ask your teacher if they will still take it."
        else:
            group = "check" if recent else None
            note = "Canvas shows nothing handed in, but does not call it missing."

    if group and (action or row["checked_off"]):
        note = {"done": "You marked it done", "hidden": "You hid it"}.get(
            action or "", "Ticked off in Canvas"
        )
        group = "away"
    return group, note


def _headline(groups: Dict[str, List[Dict[str, Any]]], synced: bool) -> Tuple[str, str]:
    late, today, tomorrow, week = (len(groups[name]) for name in DUE_SOON)
    if not synced:
        return "Nothing here yet", ""
    if today:
        headline = "{} due today".format(_things(today))
    elif late:
        headline = "{} late".format(_things(late))
    elif tomorrow or week:
        headline = "Nothing due today"
    else:
        return "Nothing due in the next week", ""
    rest = []
    if today and late:
        rest.append("{} late".format(late))
    if not today and late:
        rest.append("nothing due today")
    if tomorrow:
        rest.append("{} due tomorrow".format(tomorrow))
    if week:
        rest.append(
            "{} more this week".format(week)
            if today or tomorrow
            else "{} due this week".format(week)
        )
    text = ", ".join(rest)
    return headline, text[:1].upper() + text[1:]


def _things(count: int) -> str:
    return "1 thing" if count == 1 else "{} things".format(count)


def course_table(conn: Any) -> List[Dict[str, Any]]:
    """Current courses with a grade: the published one, or worked out from scores."""
    estimates = store.grade_estimates(conn)
    table = []
    for row in store.course_rows(conn):
        estimate = estimates.get(str(row["id"]))
        published = row["current_score"]
        table.append(
            {
                "id": str(row["id"]),
                "name": row["name"] or "Course",
                "score": published if published is not None else (estimate or {}).get("percent"),
                "estimated": published is None and estimate is not None,
                "graded": (estimate or {}).get("graded", 0),
            }
        )
    return table

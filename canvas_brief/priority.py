from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def parse_when(value: Any) -> Optional[datetime]:
    """Parse a Canvas timestamp into an aware datetime. Returns None if unusable."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def hours_until(when: Optional[datetime], now: Optional[datetime] = None) -> Optional[float]:
    if when is None:
        return None
    reference = now or datetime.now(timezone.utc)
    return (when - reference).total_seconds() / 3600.0


TYPE_KEYWORDS = (
    ("exam", {"exam", "exams", "midterm", "midterms", "test", "practical"}),
    ("quiz", {"quiz", "quizzes", "checkpoint"}),
    ("project", {"project", "portfolio", "presentation", "capstone"}),
    ("essay", {"essay", "paper", "report", "draft"}),
    ("discussion", {"discussion", "post", "reply", "forum"}),
)

CANVAS_KINDS = {
    "discussion_topic": "discussion",
    "assessment_request": "review",
    "calendar_event": "event",
    "planner_note": "note",
    "wiki_page": "page",
}


def classify(kind: str, title: str) -> str:
    """Guess what kind of work this is, to weight it sensibly."""
    if kind in ("calendar_event", "planner_note"):
        return CANVAS_KINDS[kind]
    words = set("".join(c if c.isalnum() else " " for c in (title or "").lower()).split())
    for label, needles in TYPE_KEYWORDS:
        if words & needles:
            return label
    return CANVAS_KINDS.get(kind, kind or "note")


TYPE_WEIGHT = {
    "exam": 1.7,
    "project": 1.45,
    "essay": 1.35,
    "quiz": 1.25,
    "assignment": 1.0,
    "discussion": 0.85,
    "review": 0.85,
    "event": 0.2,
}


def urgency_points(hours: Optional[float]) -> float:
    """How close the deadline is decides most of the ordering.

    Late work sits between "due today" and "due this week", and sinks as it ages:
    a deadline that can still be met comes before one that is already gone.
    """
    if hours is None:
        return 40.0
    if hours < 0:
        return 640.0 if hours >= -72 else 480.0 if hours >= -168 else 280.0
    for limit, points in (
        (6, 900.0),
        (18, 760.0),
        (36, 580.0),
        (72, 420.0),
        (168, 260.0),
        (336, 130.0),
    ):
        if hours <= limit:
            return points
    return 60.0


def score_item(
    *,
    title: str,
    kind: str,
    due: Optional[datetime],
    points_possible: Optional[float] = None,
    course_score: Optional[float] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Produce a sortable score plus human-readable reasons.

    Deliberately arithmetic, not a language model: this ordering has to be
    explainable and stable. "Why is this first?" always has an answer.
    """
    hours = hours_until(due, now)
    work_type = classify(kind, title)
    score = urgency_points(hours) * TYPE_WEIGHT.get(work_type, 0.7)
    reasons: List[str] = []

    if hours is not None:
        reasons.append(
            "{} late".format(span(-hours)) if hours < 0 else "due in {}".format(span(hours))
        )
    if work_type in ("exam", "project", "essay") and hours is not None and hours > 24:
        reasons.append("this kind of work goes better with an early start")
    if points_possible:
        # Scale gently, so a 500-point final next week does not drown a
        # 10-point quiz due tonight.
        score += min(220.0, (points_possible**0.5) * 6.0)
        if points_possible >= 100:
            reasons.append("worth {:g} points".format(points_possible))
    if course_score is not None and course_score < 80:
        score += 180.0 if course_score < 70 else 80.0
        reasons.append("your grade there is {:.0f}%".format(course_score))

    return {
        "work_type": work_type,
        "hours": hours,
        "score": round(score, 2),
        "reasons": reasons,
    }


def span(hours: float) -> str:
    """A length of time in the words people use for it."""
    if hours < 1:
        count, unit = max(1, int(hours * 60)), "minute"
    elif hours < 36:
        count, unit = round(hours), "hour"
    elif hours < 24 * 14:
        count, unit = round(hours / 24.0), "day"
    else:
        count, unit = round(hours / (24.0 * 7)), "week"
    return "{} {}{}".format(count, unit, "" if count == 1 else "s")

"""Smoke tests. No network, no Canvas account required.

These cover the parts that would silently corrupt your briefing if wrong: date
parsing, ranking, document extraction, and the read-only guarantee.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from canvas_brief import priority
from canvas_brief.canvas import Canvas, CanvasError


class TestParsing(unittest.TestCase):
    def test_parses_canvas_timestamps(self):
        parsed = priority.parse_when("2026-11-14T04:59:59Z")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.year, 2026)
        self.assertEqual(parsed.tzinfo, timezone.utc)

    def test_rejects_garbage(self):
        self.assertIsNone(priority.parse_when("not a date"))
        self.assertIsNone(priority.parse_when(""))
        self.assertIsNone(priority.parse_when(None))


class TestRanking(unittest.TestCase):
    def score(self, hours, title="Lab", **extra):
        now = datetime.now(timezone.utc)
        return priority.score_item(
            title=title, kind="assignment", due=now + timedelta(hours=hours), now=now, **extra
        )["score"]

    def test_a_deadline_that_can_still_be_met_beats_one_that_is_gone(self):
        self.assertGreater(self.score(5), self.score(-48))

    def test_fresh_late_work_beats_next_weeks(self):
        self.assertGreater(self.score(-48), self.score(5 * 24))

    def test_late_work_sinks_as_it_ages(self):
        self.assertGreater(self.score(-24), self.score(-5 * 24))
        self.assertGreater(self.score(-5 * 24), self.score(-15 * 24))

    def test_a_calendar_event_is_not_work(self):
        self.assertEqual(priority.classify("calendar_event", "Exam review party"), "event")

    def test_kinds_are_whole_words(self):
        # "example" is not an exam and "Reposted" is not a discussion post.
        self.assertEqual(priority.classify("assignment", "Example problems, reposted"), "assignment")

    def test_spans_read_naturally(self):
        cases = {0.01: "1 minute", 1: "1 hour", 30: "30 hours", 48: "2 days", 24 * 21: "3 weeks"}
        for hours, text in cases.items():
            self.assertEqual(priority.span(hours), text)

    def test_exam_outranks_discussion_same_deadline(self):
        now = datetime.now(timezone.utc)
        due = now + timedelta(days=3)
        exam = priority.score_item(title="Midterm 2", kind="quiz", due=due, now=now)
        post = priority.score_item(title="Week 5 discussion", kind="discussion", due=due, now=now)
        self.assertGreater(exam["score"], post["score"])
        self.assertEqual(exam["work_type"], "exam")

    def test_low_grade_adds_pressure(self):
        now = datetime.now(timezone.utc)
        due = now + timedelta(days=5)
        fine = priority.score_item(
            title="Reading", kind="assignment", due=due, course_score=95.0, now=now
        )
        struggling = priority.score_item(
            title="Reading", kind="assignment", due=due, course_score=62.0, now=now
        )
        self.assertGreater(struggling["score"], fine["score"])


class TestDocuments(unittest.TestCase):
    def test_plain_text(self):
        from canvas_brief import docs

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "syllabus.txt"
            path.write_text("Midterm 2 is on Nov 14. Final exam Dec 12. Chapter 4 readings.")
            self.assertIn("Midterm 2", docs.extract_text(path))

    def test_docx_like_zip_is_handled_gracefully(self):
        from canvas_brief import docs

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.docx"
            path.write_bytes(b"this is not a zip file")
            self.assertEqual(docs.extract_text(path), "")


class TestReadOnlyGuarantee(unittest.TestCase):
    def test_client_refuses_non_get(self):
        client = Canvas("https://example.instructure.com", "fake-token")
        self.assertEqual(client.ALLOWED_METHODS, ("GET",))

    def test_drivescan_module_has_no_write_mode(self):
        source = (Path(__file__).parent.parent / "canvas_brief" / "drivescan.py").read_text()
        for forbidden in ('"w")', "'w')", '"a")', "'a')", '"wb")', "write_text", "unlink("):
            self.assertNotIn(forbidden, source, "drivescan.py must stay read-only")


if __name__ == "__main__":
    unittest.main()

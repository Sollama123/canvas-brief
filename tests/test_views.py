"""Tests for the briefing and the app's view models. No network, no GUI."""

from __future__ import annotations

import json
import os
import time as clock
import sys
import unittest
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from canvas_brief import briefing, config, store, syncer, views
from canvas_brief.priority import parse_when
from tests.support import TOKEN, CanvasTestCase, HomeTestCase, counts, flaky, iso


class TestGroups(HomeTestCase):
    """Where each piece of work ends up on the first screen."""

    # Noon, so "in a few hours" is still today wherever the tests run.
    now = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)

    def place(self, due, **kwargs):
        """The group and note one assignment gets, ``due`` being relative to noon."""
        shift = self.now - datetime.now(timezone.utc)
        kwargs = {k: v + shift if k == "lock" else v for k, v in kwargs.items()}
        self.add_assignment(1, 1, "Work", None if due is None else due + shift, **kwargs)
        groups = briefing.assemble(self.conn, self.cfg, self.now)["groups"]
        return next(((name, items[0]["note"]) for name, items in groups.items() if items), None)

    def test_by_date(self):
        for due, group in (
            (timedelta(hours=5), "today"),
            (timedelta(hours=20), "tomorrow"),
            (timedelta(days=5), "week"),
            (timedelta(days=30), "later"),
            (None, "undated"),
        ):
            self.assertEqual(self.place(due), (group, ""))

    def test_missing_work_is_late(self):
        self.assertEqual(self.place(-timedelta(days=2), missing=True)[0], "late")

    def test_work_past_its_closing_date_is_not_offered_as_doable(self):
        group, note = self.place(-timedelta(days=2), missing=True, lock=-timedelta(days=1))
        self.assertEqual(group, "check")
        self.assertIn("Closed", note)

    def test_old_missing_work_is_still_listed(self):
        self.assertEqual(self.place(-timedelta(days=60), missing=True)[0], "check")

    def test_past_due_without_a_flag_is_unclear_and_then_forgotten(self):
        self.assertEqual(self.place(-timedelta(days=2))[0], "check")
        self.assertIsNone(self.place(-timedelta(days=60)))

    def test_done_and_hidden_can_be_found_again(self):
        store.set_action(self.conn, "1", "done")
        self.assertEqual(self.place(timedelta(hours=5)), ("away", "You marked it done"))
        views.set_action(self.conn, "1", "clear")
        self.assertEqual(self.place(timedelta(hours=5))[0], "today")

    def test_everything_open_lands_somewhere(self):
        for i, days in enumerate((-60, -20, -1, 0.1, 1, 3, 9, 200)):
            self.add_assignment(i, 1, "Work", timedelta(days=days), missing=days < 0)
        groups = briefing.assemble(self.conn, self.cfg)["groups"]
        self.assertEqual(sum(len(items) for items in groups.values()), 8)


class TestFocus(HomeTestCase):
    def focus(self):
        return (briefing.assemble(self.conn, self.cfg)["focus"] or {}).get("title")

    def test_tonights_exam_comes_before_an_old_worksheet(self):
        self.add_assignment(1, 1, "Unit exam", timedelta(hours=3), 100)
        self.add_assignment(2, 1, "Worksheet", timedelta(days=-9), 10, missing=True)
        self.assertEqual(self.focus(), "Unit exam")

    def test_late_work_comes_before_next_week(self):
        self.add_assignment(1, 1, "Lab report", timedelta(days=-1), 20, missing=True)
        self.add_assignment(2, 1, "Reading", timedelta(days=6), 20)
        self.assertEqual(self.focus(), "Lab report")

    def test_unclear_done_and_undated_work_is_never_suggested(self):
        self.add_assignment(1, 1, "In class", timedelta(days=-1), 10)
        self.add_assignment(2, 1, "Someday", None, 10)
        self.add_assignment(3, 1, "Marked done", timedelta(hours=3), 10)
        store.set_action(self.conn, "3", "done")
        self.assertIsNone(self.focus())

    def test_headline_counts_what_is_shown(self):
        self.add_course(1, "Biology")
        self.assertEqual(
            briefing.assemble(self.conn, self.cfg)["headline"], "Nothing due in the next week"
        )
        self.add_assignment(1, 1, "Late", timedelta(days=-1), missing=True)
        self.add_assignment(2, 1, "Soon", timedelta(days=5))
        data = briefing.assemble(self.conn, self.cfg)
        self.assertEqual(data["headline"], "1 thing late")
        self.assertEqual(data["detail"], "Nothing due today, 1 due this week")


class TestToday(HomeTestCase):
    def test_a_new_install_asks_to_be_connected(self):
        self.cfg["canvas_base_url"] = ""
        self.assertFalse(views.today(self.conn, self.cfg)["connected"])

    def test_the_keychain_is_left_alone_once_synced(self):
        store.set_meta(self.conn, "last_sync", iso(timedelta()))
        with mock.patch("canvas_brief.config.get_token") as asked:
            self.assertTrue(views.today(self.conn, self.cfg)["connected"])
        asked.assert_not_called()

    def test_it_can_cross_the_bridge(self):
        self.add_course(1, "Physics", 61.0)
        self.add_assignment(1, 1, "Lab", timedelta(hours=1), 10)
        json.dumps(views.today(self.conn, self.cfg))

    def test_planner_links_lead_to_canvas(self):
        store.replace_planner(
            self.conn,
            [
                {
                    "plannable_type": "planner_note",
                    "plannable_id": 4,
                    "plannable": {"title": "Print photos"},
                    "plannable_date": iso(timedelta(days=2)),
                    "html_url": "/planner/4",
                }
            ],
        )
        item = views.today(self.conn, self.cfg)["groups"]["week"][0]
        self.assertEqual(item["url"], "https://school.instructure.com/planner/4")
        self.assertEqual(item["id"], "planner_note:4")

    def test_files_are_attached_and_follow_the_index(self):
        self.add_assignment(1, 1, "Pendulum Beats Lab", timedelta(hours=1), 20)

        def files():
            return [f["title"] for f in views.today(self.conn, self.cfg)["focus"]["files"]]

        self.assertEqual(files(), [])
        store.upsert_docs(
            self.conn,
            [
                {"path": "/x/a.docx", "title": "Pendulum Beats Lab Report", "excerpt": "beats"},
                {"path": "/x/b.docx", "title": "Ancient Rome Essay", "excerpt": "aqueducts"},
            ],
        )
        self.assertEqual(files(), ["Pendulum Beats Lab Report"])


class TestCourses(HomeTestCase):
    def test_grade_is_worked_out_when_canvas_gives_none(self):
        self.add_course(1, "Literature")
        done = {"submitted_at": iso(timedelta(days=-3))}
        self.add_assignment(1, 1, "Essay", timedelta(days=-5), 100, score=92, **done)
        self.add_assignment(2, 1, "Quiz", timedelta(days=-3), 50, score=48, **done)
        self.add_assignment(3, 1, "Excused", timedelta(days=-3), 50, score=0, excused=True)
        self.add_assignment(4, 1, "Ungraded", timedelta(days=2), 100)
        row = views.courses(self.conn, self.cfg)["courses"][0]
        self.assertTrue(row["estimated"])
        self.assertEqual((row["score"], row["graded"], row["open"]), (93.3, 2, 1))

    def test_published_score_wins(self):
        self.add_course(1, "Physics", 88.0)
        self.add_assignment(1, 1, "Lab", timedelta(days=-2), 100, score=50)
        row = views.courses(self.conn, self.cfg)["courses"][0]
        self.assertEqual((row["score"], row["estimated"]), (88.0, False))

    def test_zero_point_work_does_not_break_the_estimate(self):
        self.add_course(1, "Music")
        self.add_assignment(1, 1, "Participation", timedelta(days=-1), 0, score=0)
        self.assertIsNone(views.courses(self.conn, self.cfg)["courses"][0]["score"])


class TestSearch(HomeTestCase):
    def test_work_and_files_from_one_box(self):
        self.add_course(1, "History")
        self.add_assignment(1, 1, "Gold Rush essay", timedelta(days=1))
        store.upsert_docs(
            self.conn, [{"path": "/x/n.docx", "title": "Gold Rush Notes", "excerpt": "mining"}]
        )
        found = views.search(self.conn, self.cfg, "gold rus")
        self.assertEqual([item["title"] for item in found["work"]], ["Gold Rush essay"])
        self.assertEqual([item["title"] for item in found["files"]], ["Gold Rush Notes"])
        self.assertEqual(len(views.search(self.conn, self.cfg, "history")["work"]), 1)

    def test_nothing_typed_finds_nothing(self):
        self.add_assignment(1, 1, "Essay", timedelta(days=1))
        found = views.search(self.conn, self.cfg, " ")
        self.assertEqual((found["work"], found["files"]), ([], []))

    def test_reveal_refuses_paths_that_were_never_indexed(self):
        self.assertIn("index", views.reveal_doc(self.conn, "/etc/passwd")["error"])


class TestSessions(HomeTestCase):
    def sessions(self):
        return store.list_sessions(self.conn)

    def suggest(self):
        return views.suggest_sessions(self.conn, self.cfg)

    def test_sessions_are_before_the_deadline_and_do_not_overlap(self):
        for i in range(3):
            self.add_assignment(i, 1, "Lab", timedelta(days=4), 40)
        self.assertGreaterEqual(self.suggest()["created"], 6)
        spans = sorted((parse_when(s["start_at"]), parse_when(s["end_at"])) for s in self.sessions())
        self.assertLess(spans[-1][1], datetime.now(timezone.utc) + timedelta(days=4))
        for (_, end), (start, _) in zip(spans, spans[1:]):
            self.assertLessEqual(end, start)
        per_day = Counter(start.astimezone().date() for start, _ in spans)
        self.assertLessEqual(max(per_day.values()), views.MAX_SESSIONS_PER_DAY)

    def test_late_work_gets_time_too(self):
        self.add_assignment(1, 1, "Lab", timedelta(days=-2), missing=True)
        self.assertEqual(self.suggest()["created"], 1)

    def test_a_dismissed_session_goes_does_not_return_and_can_be_undone(self):
        self.add_assignment(1, 1, "Lab", timedelta(days=2), 40)
        self.suggest()
        gone = self.sessions()[0]["id"]
        views.dismiss_session(self.conn, gone)
        self.assertNotIn(gone, [s["id"] for s in self.sessions()])
        self.assertEqual(self.suggest()["created"], 0)
        views.restore_session(self.conn, gone)
        self.assertIn(gone, [s["id"] for s in self.sessions()])

    def test_finished_work_takes_its_sessions_off_the_week(self):
        self.add_assignment(1, 1, "Lab", timedelta(days=2), 40)
        self.suggest()
        self.assertGreater(views.week(self.conn, self.cfg)["session_count"], 0)
        store.set_action(self.conn, "1", "done")
        self.assertEqual(views.week(self.conn, self.cfg)["session_count"], 0)
        self.assertFalse(views.export_sessions(self.conn, self.cfg)["ok"])

    def test_export_writes_a_calendar_file(self):
        self.add_assignment(1, 1, "Lab", timedelta(days=2), 40)
        self.suggest()
        result = views.export_sessions(self.conn, self.cfg)
        self.assertEqual(Path(result["path"]).read_text().count("BEGIN:VEVENT"), result["count"])

    def test_moving_keeps_the_length(self):
        self.add_assignment(1, 1, "Lab", timedelta(days=2), 40)
        self.suggest()
        views.move_session(self.conn, self.sessions()[0]["id"], "2030-01-02T17:00")
        moved = self.sessions()[-1]
        start, end = parse_when(moved["start_at"]), parse_when(moved["end_at"])
        self.assertEqual(start.astimezone().strftime("%Y-%m-%d %H:%M"), "2030-01-02 17:00")
        self.assertEqual(end - start, timedelta(minutes=views.SESSION_MINUTES))
        self.assertFalse(views.move_session(self.conn, moved["id"], "soon")["ok"])


@unittest.skipUnless(hasattr(clock, "tzset"), "needs tzset")
class TestClockChange(HomeTestCase):
    """New York leaves daylight time on 1 November 2026 and enters it on 14 March 2027."""

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.dict(os.environ, {"TZ": "America/New_York"})
        patch.start()
        clock.tzset()
        self.addCleanup(clock.tzset)
        self.addCleanup(patch.stop)

    def test_a_midnight_deadline_after_the_change_keeps_its_day(self):
        # 11:59 pm Eastern Standard Time on the 5th. With October's offset it would be the 6th.
        store.upsert_assignments(
            self.conn, 1, [{"id": 1, "name": "Essay", "due_at": "2026-11-06T04:59:00Z"}]
        )
        now = datetime(2026, 10, 31, 16, 0, tzinfo=timezone.utc)
        item = briefing.assemble(self.conn, self.cfg, now)["groups"]["week"][0]
        self.assertEqual(item["date"], "2026-11-05")

    def test_sessions_stay_at_four_oclock(self):
        now = datetime(2027, 3, 13, 15, 0, tzinfo=timezone.utc)
        slots = views._plan_slots(now + timedelta(days=3), now, 3, [])
        self.assertEqual([start.hour for start, _ in slots], [16, 16, 16])
        self.assertEqual({str(start.utcoffset()) for start, _ in slots}, {"-1 day, 19:00:00", "-1 day, 20:00:00"})


class TestWeek(HomeTestCase):
    def test_moving_forward_and_back(self):
        first = views.week(self.conn, self.cfg)
        second = views.week(self.conn, self.cfg, first["next"])
        self.assertLess(first["start"], second["start"])
        self.assertEqual(views.week(self.conn, self.cfg, second["prev"])["start"], first["start"])

    def test_weeks_start_on_monday_even_for_nonsense(self):
        for start in (None, "not-a-date", "2026-12-24"):
            result = views.week(self.conn, self.cfg, start)
            self.assertEqual(date.fromisoformat(result["start"]).weekday(), 0)
            self.assertEqual(len(result["days"]), 7)

    def test_work_and_sessions_are_on_their_day(self):
        self.add_assignment(1, 1, "Lab", timedelta(days=3), 40)
        views.suggest_sessions(self.conn, self.cfg)
        days = []
        for start in (None, views.week(self.conn, self.cfg)["next"]):
            days += views.week(self.conn, self.cfg, start)["days"]
        due = (datetime.now().astimezone() + timedelta(days=3)).date().isoformat()
        self.assertEqual([d["date"] for d in days if d["items"]], [due])
        planned = len(store.list_sessions(self.conn))
        self.assertGreater(planned, 0)
        self.assertEqual(sum(len(d["sessions"]) for d in days), planned)


class TestConnect(CanvasTestCase):
    def connect(self, url=None, token=TOKEN, **kwargs):
        return views.connect(self.conn, self.cfg, url or self.canvas.url, token, **kwargs)

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch("canvas_brief.config.save_token")
        self.save = patch.start()
        self.addCleanup(patch.stop)

    def test_checked_with_canvas_and_saved(self):
        result = self.connect(expires="2027-01-10")
        self.assertEqual(result, {"ok": True, "name": "Test Student"})
        self.save.assert_called_once_with(TOKEN)
        self.assertEqual(config.load()["canvas_base_url"], self.canvas.url)
        self.assertEqual(config.load()["token_expires_on"], "2027-01-10")

    def test_nothing_is_saved_when_canvas_says_no(self):
        self.canvas.routes["/api/v1/users/self"] = flaky(9, 401, {"m": "Invalid access token."}, {})
        self.assertEqual(self.connect()["field"], "token")
        self.assertEqual(self.connect(token="too short")["field"], "token")
        self.assertEqual(self.connect(url="school")["field"], "url")
        self.save.assert_not_called()
        self.assertEqual(config.load()["canvas_base_url"], "")

    def test_a_new_token_keeps_the_data_and_a_new_school_does_not(self):
        self.add_assignment(1, 1, "Lab", timedelta(days=1))
        self.connect()  # same address
        self.assertEqual(len(store.open_assignments(self.conn)), 1)
        self.cfg["canvas_base_url"] = "https://old.instructure.com"
        self.connect()
        self.assertEqual(store.open_assignments(self.conn), [])


class TestRescan(HomeTestCase):
    """The document rescan path: change detection, pruning, and Canvas isolation."""

    def setUp(self) -> None:
        super().setUp()
        from tempfile import TemporaryDirectory

        self._docs = TemporaryDirectory()
        self.docs_dir = Path(self._docs.name)
        self.cfg["docs_dirs"] = [str(self.docs_dir)]
        config.save(self.cfg)

    def tearDown(self) -> None:
        self._docs.cleanup()
        super().tearDown()

    def write(self, name: str, text: str) -> Path:
        path = self.docs_dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_first_scan_reports_all_files_as_new(self):
        self.write("syllabus.txt", "Final exam 2026-12-15")
        self.write("hw.md", "Homework due 2026-12-09")
        report = syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(report["scanned"], 2)
        self.assertEqual(len(report["new"]), 2)
        self.assertEqual(report["changed"], [])

    def test_rescan_without_changes_is_quiet(self):
        self.write("syllabus.txt", "Final exam 2026-12-15")
        syncer.scan_documents(self.conn, self.cfg)
        report = syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(report["new"], [])
        self.assertEqual(report["changed"], [])
        self.assertEqual(report["removed"], [])

    def test_edit_is_detected_as_changed_not_new(self):
        self.write("hw.md", "Homework 1 due 2026-12-09")
        syncer.scan_documents(self.conn, self.cfg)
        self.write("hw.md", "Homework 1 due 2026-12-09 plus extra credit")
        report = syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(report["new"], [])
        self.assertEqual(len(report["changed"]), 1)
        self.assertTrue(report["changed"][0].endswith("hw.md"))

    def test_deleted_file_is_pruned(self):
        victim = self.write("gone.txt", "temp")
        self.write("keep.txt", "stay")
        syncer.scan_documents(self.conn, self.cfg)
        victim.unlink()
        report = syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(len(report["removed"]), 1)
        self.assertEqual(counts(self.conn)["docs"], 1)

    def test_extracted_text_survives_a_no_change_rescan(self):
        # The fast path returns excerpt '' for unchanged files; upsert must keep
        # the text we already extracted instead of blanking it.
        self.write("syllabus.txt", "Final exam 2026-12-15. Weeks 1-10.")
        syncer.scan_documents(self.conn, self.cfg)
        before = self.conn.execute("SELECT excerpt FROM docs").fetchone()["excerpt"]
        self.assertTrue(before)

        syncer.scan_documents(self.conn, self.cfg)
        after = self.conn.execute("SELECT excerpt FROM docs").fetchone()["excerpt"]
        self.assertEqual(before, after)

    def test_changed_file_is_re_extracted(self):
        import time as _time

        self.write("syllabus.txt", "first version")
        syncer.scan_documents(self.conn, self.cfg)
        _time.sleep(0.02)
        self.write("syllabus.txt", "second version with brand new content")
        report = syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(len(report["changed"]), 1)
        after = self.conn.execute("SELECT excerpt FROM docs").fetchone()["excerpt"]
        self.assertIn("brand new content", after)

    def test_google_native_files_are_not_read(self):
        # Native Docs/Sheets/Slides are not local files; Drive presents a
        # pointer. The scanner must ignore them rather than choke.
        self.write("report.gdoc", "https://docs.google.com/document/d/abc/edit")
        self.write("sheet.gsheet", "https://docs.google.com/spreadsheets/d/xyz/edit")
        self.write("real.txt", "actual content")
        report = syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(report["scanned"], 1)
        self.assertTrue(report["new"][0].endswith("real.txt"))

    def test_pruning_is_scoped_to_folders_that_were_readable(self):
        # Two folders. One becomes unreadable. A file deleted from the readable
        # one must still be pruned; rows under the unreadable one must survive.
        from tempfile import TemporaryDirectory

        other = TemporaryDirectory()
        self.addCleanup(other.cleanup)
        other_dir = Path(other.name)
        (other_dir / "kept.pdf").write_text("content in the other folder", encoding="utf-8")
        self.write("doomed.txt", "delete me")
        self.cfg["docs_dirs"] = [str(self.docs_dir), str(other_dir)]
        config.save(self.cfg)

        syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(counts(self.conn)["docs"], 2)

        (self.docs_dir / "doomed.txt").unlink()

        original = os.listdir

        def deny(path, *args, **kwargs):
            if str(path) == str(other_dir):
                raise PermissionError(1, "Operation not permitted")
            return original(path, *args, **kwargs)

        os.listdir = deny
        try:
            report = syncer.scan_documents(self.conn, self.cfg)
        finally:
            os.listdir = original

        self.assertEqual(len(report["removed"]), 1)
        self.assertTrue(report["removed"][0].endswith("doomed.txt"))
        # The unreadable folder's file is untouched.
        remaining = [row["path"] for row in self.conn.execute("SELECT path FROM docs")]
        self.assertEqual(len(remaining), 1)
        self.assertTrue(remaining[0].endswith("kept.pdf"))

    def test_rescan_without_folders_reports_cleanly(self):
        self.cfg["docs_dirs"] = []
        config.save(self.cfg)
        result = views.rescan_docs(self.conn, self.cfg)
        self.assertFalse(result["ok"])
        self.assertIn("No document folders", result["error"])

    def test_unreadable_root_does_not_prune_the_index(self):
        # A folder that exists but cannot be listed must NOT be mistaken for
        # "every file was deleted". This was a real bug: launchd was denied
        # access to the Google Drive mount and the index was wiped.
        self.write("syllabus.txt", "Final exam 2026-12-15")
        self.write("hw.md", "Homework due 2026-12-09")
        syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(counts(self.conn)["docs"], 2)

        original = os.listdir

        def deny(path, *args, **kwargs):
            if str(path) == str(self.docs_dir):
                raise PermissionError(1, "Operation not permitted")
            return original(path, *args, **kwargs)

        os.listdir = deny
        try:
            report = syncer.scan_documents(self.conn, self.cfg)
        finally:
            os.listdir = original

        self.assertTrue(report["errors"])
        self.assertEqual(report["removed"], [])
        self.assertEqual(counts(self.conn)["docs"], 2)  # nothing lost


    @unittest.skipUnless(sys.platform == "darwin", "only macOS allows a link with an empty target")
    def test_cloud_only_placeholder_is_reported_and_never_pruned(self):
        # Drive lists a not-yet-downloaded file as a zero-length link whose
        # os.readlink is '' and whose stat fails. It must be reported as
        # "in Drive, not downloaded" and, crucially, must not be deleted from
        # the index after a real file is replaced by such a placeholder.
        from canvas_brief.drivescan import is_cloud_placeholder

        real = self.write("handout.pdf", "%PDF-1.4 fake syllabus content")
        syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(counts(self.conn)["docs"], 1)

        # Simulate eviction: replace the file with a dangling, target-less link.
        real.unlink()
        os.symlink("", str(real))
        self.assertTrue(is_cloud_placeholder(real))

        report = syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(len(report["cloud_only"]), 1)
        self.assertEqual(report["removed"], [])
        self.assertEqual(counts(self.conn)["docs"], 1)  # still indexed

    def test_cloud_placeholder_helper_is_false_for_real_files(self):
        from canvas_brief.drivescan import is_cloud_placeholder

        real = self.write("real.txt", "content")
        self.assertFalse(is_cloud_placeholder(real))
        self.assertFalse(is_cloud_placeholder(self.docs_dir))  # directories


class TestCloudCopy(HomeTestCase):
    def test_new_files_are_copied_once_and_indexed(self):
        cloud, local = Path(self.home) / "cloud", Path(self.home) / "local"
        (cloud / "Spanish").mkdir(parents=True)
        (cloud / "Spanish" / "Mi Picasso.docx").write_bytes(b"PK\x03\x04notreally")
        self.cfg.update(ingest_from=[str(cloud)], ingest_to=str(local), docs_dirs=[str(local)])
        result = views.rescan_docs(self.conn, self.cfg)
        self.assertEqual((result["copied"], result["scanned"]), (1, 1))
        self.assertTrue((local / "Spanish" / "Mi Picasso.docx").exists())
        self.assertEqual(views.rescan_docs(self.conn, self.cfg)["copied"], 0)

    def test_a_cloud_folder_that_is_away_is_mentioned(self):
        self.cfg.update(ingest_from=["/nowhere/My Drive"], ingest_to=self.home + "/local")
        self.assertIn("My Drive", views.copy_from_cloud(self.cfg)["problems"][0])

    def test_not_configured_is_quiet(self):
        self.assertEqual(views.copy_from_cloud(self.cfg), {"copied": 0, "problems": []})


class TestPrivacy(HomeTestCase):
    def test_only_canvas_links_are_opened(self):
        for url, allowed in {
            "https://school.instructure.com/courses/1": True,
            "https://other.instructure.com/courses/1": True,
            "https://evil.example.com/steal": False,
            "https://school.instructure.com.evil.example/": False,
            "https://school.instructure.com@evil.example/": False,
            "https://user:pw@school.instructure.com/": False,
            "http://school.instructure.com/": False,
            "https://evilinstructure.com/": False,
            "file:///etc/passwd": False,
            "javascript:alert(1)": False,
            "https://[": False,
        }.items():
            self.assertEqual(views.allowed_url(url, self.cfg), allowed, url)

    def fill(self):
        self.add_course(1, "Math", 80)
        self.add_assignment(1, 1, "Quiz", timedelta(days=1), 10)
        store.set_action(self.conn, "1", "hidden")
        views.suggest_sessions(self.conn, self.cfg)
        store.upsert_docs(self.conn, [{"path": "/x/a.txt", "title": "a"}])
        store.set_meta(self.conn, "last_sync", iso(timedelta()))

    def test_deleting_canvas_data_keeps_what_the_student_did(self):
        self.fill()
        views.delete_data(self.conn, self.cfg, "synced")
        left = counts(self.conn)
        self.assertEqual((left["courses"], left["assignments"]), (0, 0))
        self.assertEqual((left["actions"], left["docs"]), (1, 1))
        self.assertIsNone(store.get_meta(self.conn, "last_sync"))

    def test_deleting_everything_leaves_nothing_and_the_app_running(self):
        self.fill()
        config.save(self.cfg)
        (Path(self.home) / "canvas.db.corrupt-20260101-000000").write_bytes(b"x")
        (Path(self.home) / "logs").mkdir()
        with mock.patch("canvas_brief.schedule.remove") as unscheduled:
            views.delete_data(self.conn, self.cfg, "all")
        unscheduled.assert_called_once()
        self.assertEqual(set(counts(self.conn).values()), {0})
        left = {path.name for path in Path(self.home).iterdir()}
        self.assertLessEqual(left, {"canvas.db", "canvas.db-wal", "canvas.db-shm"})
        self.assertNotIn(b"Quiz", (Path(self.home) / "canvas.db").read_bytes())
        self.add_course(2, "Still works")

    def test_removing_a_folder_forgets_only_its_files(self):
        self.cfg["docs_dirs"] = ["/x", "/x/keep", "/xy"]
        store.upsert_docs(
            self.conn, [{"path": p} for p in ("/x/a.txt", "/x/keep/b.txt", "/xy/c.txt")]
        )
        views.remove_folder(self.conn, self.cfg, "/x")
        left = [row["path"] for row in self.conn.execute("SELECT path FROM docs ORDER BY path")]
        self.assertEqual(left, ["/x/keep/b.txt", "/xy/c.txt"])


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import os
import sqlite3
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from canvas_brief import store
from tests.support import HomeTestCase, assignment, iso


class CorruptDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self._old = os.environ.get("CANVAS_BRIEF_HOME")
        os.environ["CANVAS_BRIEF_HOME"] = self._tmp.name
        self.db = Path(self._tmp.name) / "canvas.db"

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("CANVAS_BRIEF_HOME", None)
        else:
            os.environ["CANVAS_BRIEF_HOME"] = self._old
        self._tmp.cleanup()

    def newest_damaged(self):
        found = store.damaged_copies(self.db)
        return str(found[-1]) if found else None

    def test_a_busy_database_is_never_mistaken_for_a_broken_one(self):
        broken = mock.Mock()
        broken.execute.side_effect = sqlite3.OperationalError("database is locked")
        self.db.write_bytes(b"")
        with mock.patch("canvas_brief.store.sqlite3.connect", return_value=broken):
            with self.assertRaises(sqlite3.OperationalError):
                store.connect()
        self.assertTrue(self.db.exists())
        self.assertIsNone(self.newest_damaged())

    def test_corrupt_file_is_quarantined_and_replaced(self):
        self.db.write_bytes(b"this is definitely not a sqlite database")
        conn = store.connect()  # must not raise
        store.init(conn)
        self.addCleanup(conn.close)

        salvaged = self.newest_damaged()
        self.assertIsNotNone(salvaged)
        self.assertTrue(Path(salvaged).exists())
        self.assertEqual(Path(salvaged).read_bytes(), b"this is definitely not a sqlite database")
        # The fresh database is usable.
        store.set_meta(conn, "k", "v")
        self.assertEqual(store.get_meta(conn, "k"), "v")

    def test_sidecar_files_move_with_the_corrupt_db(self):
        self.db.write_bytes(b"garbage")
        Path(str(self.db) + "-wal").write_bytes(b"wal")
        Path(str(self.db) + "-shm").write_bytes(b"shm")
        conn = store.connect()
        store.init(conn)
        self.addCleanup(conn.close)

        salvaged = self.newest_damaged()
        # The old sidecars moved with the quarantined file...
        self.assertTrue(Path(salvaged + "-wal").exists())
        self.assertEqual(Path(salvaged + "-wal").read_bytes(), b"wal")
        # ...and the fresh database works (a new -wal is created for it, which
        # is expected and not the old one).
        store.set_meta(conn, "k", "v")
        self.assertEqual(store.get_meta(conn, "k"), "v")

    def test_two_recoveries_in_the_same_second_do_not_collide(self):
        self.db.write_bytes(b"first corrupt")
        conn = store.connect(); store.init(conn); conn.close()
        first = self.newest_damaged()

        self.db.write_bytes(b"second corrupt")
        conn = store.connect(); store.init(conn); conn.close()
        second = self.newest_damaged()

        self.assertNotEqual(first, second)
        self.assertTrue(Path(first).exists())
        self.assertTrue(Path(second).exists())
        self.assertEqual(Path(first).read_bytes(), b"first corrupt")
        self.assertEqual(Path(second).read_bytes(), b"second corrupt")

    def test_healthy_database_is_not_quarantined(self):
        conn = store.connect(); store.init(conn)
        store.set_meta(conn, "keep", "yes")
        conn.close()

        conn = store.connect()
        self.addCleanup(conn.close)
        self.assertIsNone(self.newest_damaged())
        self.assertEqual(store.get_meta(conn, "keep"), "yes")


class OpenWorkTests(HomeTestCase):
    """What counts as finished. Getting this wrong hides work the student owes."""

    def open_titles(self):
        return {row["title"] for row in store.open_assignments(self.conn)}

    def test_finished_work_is_left_out(self):
        self.add_assignment(1, 1, "submitted", timedelta(days=-1), submitted_at="2026-12-01T00:00:00Z")
        self.add_assignment(2, 1, "graded on paper", timedelta(days=-1), score=9)
        self.add_assignment(3, 1, "excused", timedelta(days=-1), excused=True, missing=True)
        self.add_assignment(4, 1, "nothing yet", timedelta(days=1))
        self.assertEqual(self.open_titles(), {"nothing yet"})

    def test_an_automatic_zero_for_missing_work_is_not_finished(self):
        self.add_assignment(
            1, 1, "zeroed", timedelta(days=-1), missing=True, score=0, graded_at="2026-12-01T00:00:00Z"
        )
        self.add_assignment(2, 1, "set missing", timedelta(days=-1), late_policy_status="missing", score=0)
        self.assertEqual(self.open_titles(), {"zeroed", "set missing"})

    def test_work_handed_back_is_open_again(self):
        self.add_assignment(
            1, 1, "redo", timedelta(days=-1), submitted_at="2026-12-01T00:00:00Z", score=4, redo_request=True
        )
        self.assertEqual(self.open_titles(), {"redo"})

    def test_undated_work_is_kept(self):
        self.add_assignment(1, 1, "whenever", None)
        self.assertEqual(self.open_titles(), {"whenever"})

    def test_work_deleted_in_canvas_goes_only_from_its_own_course(self):
        self.add_assignment(1, 1, "deleted", timedelta(days=1))
        self.add_assignment(2, 2, "other course", timedelta(days=1))
        store.replace_assignments(self.conn, 1, [assignment(3, "new", timedelta(days=1))])
        self.assertEqual(self.open_titles(), {"new", "other course"})

    def test_a_course_that_ended_takes_its_work_along_and_can_come_back(self):
        self.add_course(1, "Autumn")
        self.add_assignment(1, 1, "old", timedelta(days=1))
        store.retire_courses(self.conn, [])
        self.assertEqual(self.open_titles(), set())
        self.assertEqual(store.course_rows(self.conn), [])
        self.add_course(1, "Autumn")
        self.assertEqual(len(store.course_rows(self.conn)), 1)


class PlannerTests(HomeTestCase):
    def item(self, kind, plannable_id, **extra):
        return {
            "plannable_type": kind,
            "plannable_id": plannable_id,
            "course_id": 1,
            "plannable": {"title": kind, **extra.pop("plannable", {})},
            "plannable_date": iso(timedelta(days=1)),
            "html_url": "/courses/1/x",
            **extra,
        }

    def test_a_graded_quiz_is_the_same_thing_as_its_assignment(self):
        self.add_assignment(77, 1, "Quiz 1", timedelta(days=1))
        store.replace_planner(self.conn, [self.item("quiz", 5, plannable={"assignment_id": 77})])
        self.assertEqual(store.open_planner(self.conn), [])

    def test_a_quiz_that_shares_a_number_with_an_assignment_still_shows(self):
        self.add_assignment(5, 1, "Essay", timedelta(days=1))
        store.replace_planner(self.conn, [self.item("quiz", 5)])
        self.assertEqual([row["title"] for row in store.open_planner(self.conn)], ["quiz"])

    def test_only_open_entries_and_no_announcements(self):
        store.replace_planner(
            self.conn,
            [
                self.item("announcement", 1),
                self.item("quiz", 2, submissions={"submitted": True}),
                self.item("quiz", 3, submissions={"graded": True, "missing": True}),
                self.item("planner_note", 4, submissions=False),
            ],
        )
        self.assertEqual(
            {row["title"] for row in store.open_planner(self.conn)}, {"quiz", "planner_note"}
        )

    def test_the_feed_replaces_the_last_one(self):
        store.replace_planner(self.conn, [self.item("planner_note", 1)])
        store.replace_planner(self.conn, [self.item("planner_note", 2)])
        self.assertEqual([row["id"] for row in store.open_planner(self.conn)], ["planner_note:2"])

    def test_ticking_work_off_in_canvas_is_seen(self):
        self.add_assignment(9, 1, "Essay", timedelta(days=1))
        store.replace_planner(
            self.conn, [self.item("assignment", 9, planner_override={"marked_complete": True})]
        )
        self.assertTrue(store.open_assignments(self.conn)[0]["checked_off"])


class UpgradeTests(unittest.TestCase):
    """A database written by 0.2 must open, keep everything and gain the new columns."""

    def test_version_one_database(self):
        with TemporaryDirectory() as tmp:
            conn = store.connect(Path(tmp) / "canvas.db")
            self.addCleanup(conn.close)
            conn.executescript(store.SCHEMA)
            conn.execute(
                "INSERT INTO assignments (id, course_id, name, due_at, has_submitted, missing, graded)"
                " VALUES ('1', '1', 'Essay', '2026-12-20T00:00:00Z', 0, 0, 0)"
            )
            conn.execute("INSERT INTO user_actions VALUES ('1', 'hidden', 0)")
            conn.execute(
                "INSERT INTO work_sessions (assignment_id, start_at, end_at) VALUES ('1', 'a', 'b')"
            )
            done = {
                "plannable_type": "quiz",
                "plannable_id": 3,
                "plannable": {"title": "Quiz"},
                "submissions": {"submitted": True},
            }
            conn.executemany(
                "INSERT INTO planner (id, title, raw_json) VALUES (?, ?, ?)",
                [("quiz:3", "Quiz", json.dumps(done)), ("item:None", "Untitled", "{}")],
            )
            conn.commit()

            store.init(conn)
            store.init(conn)  # and again, as every launch does

            self.assertEqual(store.open_assignments(conn)[0]["title"], "Essay")
            self.assertEqual(store.get_actions(conn), {"1": "hidden"})
            self.assertEqual(len(store.list_sessions(conn)), 1)
            self.assertEqual(store.open_planner(conn), [])


if __name__ == "__main__":
    unittest.main()

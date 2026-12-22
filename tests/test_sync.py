from __future__ import annotations

import os
import unittest
from datetime import timedelta
from pathlib import Path

from canvas_brief import briefing, config, store, syncer
from tests.support import CanvasTestCase, assignment, course, flaky, iso


class SyncTests(CanvasTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.serve(1, "Biology", [assignment(i, "Lab {}".format(i), timedelta(days=1)) for i in range(3)])
        self.serve(2, "History", [assignment(50, "Essay", timedelta(days=2))])

    def serve(self, course_id, name, rows):
        courses = [c for c in self.canvas.routes["/api/v1/courses"] if c["id"] != course_id]
        self.canvas.routes["/api/v1/courses"] = courses + [course(course_id, name)]
        self.canvas.routes["/api/v1/courses/{}/assignments".format(course_id)] = rows

    def sync(self):
        return syncer.run(self.conn, self.cfg)

    def open_titles(self):
        return {row["title"] for row in store.open_assignments(self.conn)}

    def test_everything_arrives(self):
        result = self.sync()
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["counts"], {"courses": 2, "assignments": 4, "planner": 0, "missing": 0})
        self.assertEqual(self.open_titles(), {"Lab 0", "Lab 1", "Lab 2", "Essay"})

    def test_one_failing_course_keeps_its_old_data_and_is_named(self):
        self.sync()
        self.canvas.routes["/api/v1/courses/2/assignments"] = flaky(99, 403, {}, [])
        self.canvas.routes["/api/v1/courses/1/assignments"] = [assignment(9, "New lab", timedelta(days=1))]
        result = self.sync()
        self.assertEqual(self.open_titles(), {"New lab", "Essay"})
        self.assertEqual(len(result["problems"]), 1)
        self.assertTrue(result["problems"][0].startswith("History: "))
        self.assertEqual(store.last_sync_problems(self.conn), result["problems"])

    def test_a_list_cut_short_deletes_nothing(self):
        self.sync()

        def second_page_fails(handler):
            if "page=2" in handler.path:
                handler.reply(500, {})
            else:
                handler.reply(200, [], Link='<{}{}?page=2>; rel="next"'.format(self.canvas.url, handler.path.split("?")[0]))

        self.canvas.routes["/api/v1/courses/1/assignments"] = second_page_fails
        self.sync()
        self.assertIn("Lab 0", self.open_titles())

    def test_losing_the_connection_halfway_is_a_failed_sync(self):
        self.sync()
        before = store.get_meta(self.conn, "last_sync")
        for course_id in (1, 2):
            self.canvas.routes["/api/v1/courses/{}/assignments".format(course_id)] = flaky(99, 502, {}, [])
        with self.assertRaises(syncer.SyncError):
            self.sync()
        self.assertEqual(store.get_meta(self.conn, "last_sync"), before)
        self.assertEqual(len(self.open_titles()), 4)

    def test_an_empty_course_list_hides_nothing(self):
        self.sync()
        self.canvas.routes["/api/v1/courses"] = []
        result = self.sync()
        self.assertEqual(len(self.open_titles()), 4)
        self.assertEqual(len(result["problems"]), 1)

    def test_a_finished_course_disappears(self):
        self.sync()
        self.canvas.routes["/api/v1/courses"] = [course(1, "Biology")]
        self.sync()
        self.assertNotIn("Essay", self.open_titles())

    def test_courses_the_person_teaches_or_cannot_open_are_left_out(self):
        self.canvas.routes["/api/v1/courses"] += [
            {"id": 3, "name": "Tutoring", "enrollments": [{"type": "ta"}]},
            {"id": 4, "access_restricted_by_date": True},
        ]
        self.assertEqual(self.sync()["counts"]["courses"], 2)

    def test_missing_list_adds_to_what_each_assignment_says(self):
        self.serve(1, "Biology", [assignment(7, "Lab", timedelta(days=-1))])
        self.canvas.routes["/api/v1/users/self/missing_submissions"] = [{"id": 7}]
        self.sync()
        self.assertEqual(briefing.assemble(self.conn, self.cfg)["groups"]["late"][0]["title"], "Lab")
        # Handed in since: the next sync must take the flag away again.
        self.serve(1, "Biology", [assignment(7, "Lab", timedelta(days=-1), submitted_at=iso(timedelta()))])
        self.canvas.routes["/api/v1/users/self/missing_submissions"] = []
        self.sync()
        self.assertNotIn("Lab", self.open_titles())

    def test_rejected_token_is_told_apart(self):
        self.canvas.routes["/api/v1/courses"] = flaky(99, 401, {"m": "Invalid access token."}, [])
        with self.assertRaises(syncer.SyncError) as caught:
            self.sync()
        self.assertTrue(caught.exception.token_rejected)

    def test_settings_changed_during_a_sync_survive(self):
        def slow(handler):
            changed = config.load()
            changed["notify"] = False
            config.save(changed)
            handler.reply(200, [])

        self.canvas.routes["/api/v1/planner/items"] = slow
        self.sync()
        self.assertFalse(config.load()["notify"])

    def test_no_address_is_a_sync_error(self):
        self.cfg["canvas_base_url"] = ""
        with self.assertRaises(syncer.SyncError):
            self.sync()


class DocumentProblemTests(CanvasTestCase):
    def test_unreadable_docs_folder_becomes_a_problem(self):
        docs = Path(self.home) / "docs"
        docs.mkdir()
        (docs / "a.txt").write_text("hello")
        self.cfg["docs_dirs"] = [str(docs)]
        self.assertEqual(syncer.run(self.conn, self.cfg)["counts"]["docs"], 1)

        original = os.listdir

        def deny(path, *args, **kwargs):
            if str(path) == str(docs):
                raise PermissionError(1, "Operation not permitted")
            return original(path, *args, **kwargs)

        os.listdir = deny
        try:
            result = syncer.run(self.conn, self.cfg)
        finally:
            os.listdir = original
        self.assertTrue(result["ok"])  # the Canvas part still succeeded
        self.assertTrue(any("documents" in p for p in result["problems"]), result["problems"])


if __name__ == "__main__":
    unittest.main()

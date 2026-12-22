from __future__ import annotations

import unittest
from datetime import timedelta
from unittest import mock

from canvas_brief import briefing, config, render, store
from tests.support import CanvasTestCase, HomeTestCase, assignment, course, flaky, run_cli


class FindTests(HomeTestCase):
    def test_exit_code_says_whether_anything_matched(self):
        store.upsert_docs(
            self.conn,
            [{"path": "/x/n.docx", "title": "Gold Rush Notes", "excerpt": "mining camps"}],
        )
        self.assertEqual(run_cli("find", "gold mining")[0], 0)
        self.assertEqual(run_cli("find", "gold aqueduct")[0], 1)


class ConfigTests(HomeTestCase):
    def test_address_is_cleaned_or_refused(self):
        self.assertEqual(run_cli("config", "--base-url", "school.instructure.com/courses/1")[0], 0)
        self.assertEqual(config.load()["canvas_base_url"], "https://school.instructure.com")
        self.assertEqual(run_cli("config", "--base-url", "school")[0], 1)
        self.assertEqual(config.load()["canvas_base_url"], "https://school.instructure.com")

    def test_doctor_names_a_command_that_exists(self):
        code, out = run_cli("doctor")
        self.assertEqual(code, 1)
        self.assertIn("canvas-brief config --base-url", out)


class DailyTests(CanvasTestCase):
    def setUp(self) -> None:
        super().setUp()
        config.save(self.cfg)
        patch = mock.patch("canvas_brief.cli.subprocess.run")
        self.osascript = patch.start()
        self.addCleanup(patch.stop)

    def notification(self):
        return self.osascript.call_args[0][0][-2:]

    def test_the_one_next_thing_reaches_the_student(self):
        self.canvas.routes["/api/v1/courses"] = [course(1, "Español")]
        self.canvas.routes["/api/v1/courses/1/assignments"] = [
            assignment(1, 'Día "uno"', timedelta(hours=5.1)),
            assignment(2, "Old", timedelta(days=-20), missing=True),
        ]
        self.assertEqual(run_cli("daily")[0], 0)
        title, message = self.notification()
        self.assertEqual(title, "Today's school work")
        self.assertTrue(message.startswith('Día "uno" (due in 5 hours). 1 late'), message)
        self.assertIn("Día", config.brief_path().read_text(encoding="utf-8"))

    def test_an_expired_token_does_not_pass_for_a_quiet_week(self):
        self.canvas.routes["/api/v1/courses"] = flaky(9, 401, {"m": "Invalid access token."}, [])
        self.assertEqual(run_cli("daily")[0], 2)
        self.assertIn("token", self.notification()[0])

    def test_notifications_can_be_off(self):
        self.cfg["notify"] = False
        config.save(self.cfg)
        run_cli("daily")
        self.osascript.assert_not_called()


class PageTests(HomeTestCase):
    def page(self, **kwargs):
        return render.build(briefing.assemble(self.conn, self.cfg), **kwargs)

    def test_titles_and_links_cannot_inject_markup(self):
        rows = [assignment(1, "<script>alert(1)</script>", timedelta(hours=1))]
        rows[0]["html_url"] = 'https://x/"onmouseover="alert(1)'
        rows.append(dict(assignment(2, "Link", timedelta(days=3)), html_url="javascript:alert(1)"))
        store.upsert_assignments(self.conn, 1, rows)
        page = self.page(warnings=["<b>"])
        self.assertNotIn("<script>alert", page)
        self.assertNotIn('"onmouseover', page)
        self.assertNotIn("javascript:", page)
        self.assertNotIn("<b>", page)

    def test_work_marked_done_in_the_app_is_not_on_the_page(self):
        self.add_assignment(1, 1, "Essay", timedelta(days=1))
        self.assertIn("Essay", self.page())
        store.set_action(self.conn, "1", "done")
        self.assertNotIn("Essay", self.page())


if __name__ == "__main__":
    unittest.main()

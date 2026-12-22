"""The window's code and the Python behind it, checked against each other.

pywebview is replaced by an empty module, so this runs anywhere and opens nothing.
"""

from __future__ import annotations

import inspect
import io
import re
import sys
import types
import unittest
from contextlib import redirect_stderr
from unittest import mock

from canvas_brief import store
from tests.support import CanvasTestCase, config, course, flaky

with mock.patch.dict(sys.modules, {"webview": types.ModuleType("webview")}):
    from canvas_brief import app

JS = (app.UI_DIR / "app.js").read_text(encoding="utf-8")
CSS = (app.UI_DIR / "app.css").read_text(encoding="utf-8")
HTML = (app.UI_DIR / "index.html").read_text(encoding="utf-8")


class WindowMatchesBridge(unittest.TestCase):
    """A name that exists on one side only fails silently on screen."""

    def test_every_call_has_a_method_that_takes_its_arguments(self):
        views = re.search(r"const DRAW = \{(.+?)\};", JS)
        names = set(re.findall(r'\b(?:call|act)\("(\w+)"', JS)) | set(
            re.findall(r"(\w+): draw", views.group(1))
        )
        methods = {name for name, _ in inspect.getmembers(app.Api, inspect.isfunction)}
        self.assertGreater(len(names), 20)
        self.assertEqual(names - methods, set())
        unused = {name for name in methods if not name.startswith("_")} - names
        self.assertEqual(unused, set())

    def test_every_class_is_styled_and_every_id_exists(self):
        tags = "button|details|div|form|h2|li|p|section|small|span"
        specs = re.findall(r'"((?:{})(?:\.[a-z]+)+)"'.format(tags), JS)
        classes = {name for spec in specs for name in spec.split(".")[1:]}
        styled = set(re.findall(r"\.([a-z]+)", CSS))
        self.assertGreater(len(classes), 25)
        self.assertEqual(classes - styled, set())
        ids = set(re.findall(r'\$\("(\w+)"\)', JS)) | {
            "i-" + name for name in re.findall(r'icon\("(\w+)"\)', JS)
        }
        self.assertEqual({name for name in ids if 'id="{}"'.format(name) not in HTML}, set())

    def test_text_is_never_parsed_as_markup(self):
        self.assertNotRegex(JS, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(")

    def test_the_page_is_one_piece(self):
        page = app._page()
        self.assertNotIn('src="app.js"', page)
        self.assertNotIn('href="app.css"', page)


class BridgeTests(CanvasTestCase):
    def setUp(self) -> None:
        super().setUp()
        config.save(self.cfg)
        self.api = app.Api()

    def test_a_sync_reports_what_did_not_answer(self):
        self.canvas.routes["/api/v1/courses"] = [course(1, "Biology")]
        self.canvas.routes["/api/v1/planner/items"] = flaky(9, 403, {}, [])
        self.canvas.routes["/api/v1/courses/1/assignments"] = []
        result = self.api.refresh()
        self.assertTrue(result["ok"])
        self.assertEqual(self.api.today()["problems"], result["problems"])
        self.assertIn("To-do list", result["problems"][0])

    def test_a_failed_sync_is_a_message_not_a_crash(self):
        self.canvas.routes["/api/v1/courses"] = flaky(9, 401, {"m": "Invalid access token."}, [])
        result = self.api.refresh()
        self.assertEqual((result["ok"], result["token_rejected"]), (False, True))
        self.assertEqual(self.api.today()["problems"], [result["error"]])

    def test_an_unexpected_error_does_not_leak_details(self):
        with mock.patch.object(store, "init", side_effect=RuntimeError("secret detail")):
            with redirect_stderr(io.StringIO()):
                self.assertNotIn("secret", self.api.today()["error"])


if __name__ == "__main__":
    unittest.main()

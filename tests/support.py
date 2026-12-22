"""Shared test fixtures: a throwaway home, and a local server that talks like Canvas."""

from __future__ import annotations

import contextlib
import io
import json
import os
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from canvas_brief import cli, config, store

TOKEN = "1234~abcdefghijklmnopqrstuvwxyz"


def iso(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def counts(conn: Any) -> Dict[str, int]:
    tables = {
        "courses": "courses",
        "assignments": "assignments",
        "planner": "planner",
        "docs": "docs",
        "sessions": "work_sessions",
        "actions": "user_actions",
    }
    return {
        name: conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
        for name, table in tables.items()
    }


def run_cli(*args: str) -> Tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = cli.main(list(args))
    return code, out.getvalue()


class HomeTestCase(unittest.TestCase):
    """Runs against a temporary CANVAS_BRIEF_HOME, so no test can see real data."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        patch = mock.patch.dict(os.environ, {"CANVAS_BRIEF_HOME": tmp.name, "CANVAS_TOKEN": TOKEN})
        patch.start()
        self.addCleanup(patch.stop)
        self.conn = store.connect()
        self.addCleanup(self.conn.close)
        store.init(self.conn)
        self.cfg = config.load()
        self.cfg["canvas_base_url"] = "https://school.instructure.com"

    def add_course(self, course_id: int, name: str, score: Optional[float] = None) -> None:
        store.upsert_courses(self.conn, [course(course_id, name, score)])

    def add_assignment(
        self,
        assignment_id: Any,
        course_id: int,
        name: str,
        due: Optional[timedelta],
        points: Optional[float] = None,
        lock: Optional[timedelta] = None,
        **submission: Any,
    ) -> None:
        store.upsert_assignments(
            self.conn,
            course_id,
            [assignment(assignment_id, name, due, points, lock, **submission)],
        )


def course(course_id: int, name: str, score: Optional[float] = None, **extra: Any) -> Dict[str, Any]:
    enrollment = {"type": "student", "computed_current_score": score}
    return {"id": course_id, "name": name, "enrollments": [enrollment], **extra}


def assignment(
    assignment_id: Any,
    name: str,
    due: Optional[timedelta],
    points: Optional[float] = None,
    lock: Optional[timedelta] = None,
    **submission: Any,
) -> Dict[str, Any]:
    return {
        "id": assignment_id,
        "name": name,
        "due_at": iso(due) if due is not None else None,
        "lock_at": iso(lock) if lock is not None else None,
        "points_possible": points,
        "html_url": "https://school.instructure.com/courses/1/assignments/{}".format(assignment_id),
        "submission": submission,
    }


class FakeCanvas:
    """Set ``routes[path]`` to a list, a dict, or a function of the request handler."""

    def __init__(self) -> None:
        self.routes: Dict[str, Any] = {
            "/api/v1/users/self": {"id": 1, "name": "Test Student"},
            "/api/v1/courses": [],
            "/api/v1/planner/items": [],
            "/api/v1/users/self/missing_submissions": [],
        }
        self.requests: List[str] = []
        self.tokens: List[str] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def reply(self, status: int, body: Any = None, **headers: str) -> None:
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name.replace("_", "-"), value)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                fake.requests.append(self.path)
                fake.tokens.append(self.headers.get("Authorization", ""))
                url = urlsplit(self.path)
                route = fake.routes.get(url.path)
                if callable(route):
                    route(self)
                elif route is None:
                    self.reply(404, {"errors": []})
                elif isinstance(route, dict):
                    self.reply(200, route)
                else:
                    query = {k: v[0] for k, v in parse_qs(url.query).items()}
                    size, page = int(query.get("per_page", 10)), int(query.get("page", 1))
                    headers = {"X_Rate_Limit_Remaining": "599.48"}
                    if page * size < len(route):
                        query["page"] = str(page + 1)
                        headers["Link"] = '<{}{}?{}>; rel="next"'.format(
                            fake.url, url.path, urlencode(query)
                        )
                    self.reply(200, route[(page - 1) * size : page * size], **headers)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:{}".format(self.server.server_port)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def count(self, path: str) -> int:
        return sum(urlsplit(request).path == path for request in self.requests)


def flaky(times: int, status: int, body: Any, then: Any, **headers: str) -> Callable[[Any], None]:
    """A route that fails ``times`` times before it answers properly."""
    left = [times]

    def route(handler: Any) -> None:
        if left[0] > 0:
            left[0] -= 1
            handler.reply(status, body, **headers)
        else:
            handler.reply(200, then)

    return route


class CanvasTestCase(HomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.canvas = FakeCanvas()
        self.addCleanup(self.canvas.close)
        self.cfg["canvas_base_url"] = self.canvas.url
        # Retries wait for real; the tests should not.
        patch = mock.patch("canvas_brief.canvas.time.sleep")
        self.sleep = patch.start()
        self.addCleanup(patch.stop)

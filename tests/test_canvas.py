from __future__ import annotations

import socket
import unittest

from canvas_brief.canvas import MAX_ATTEMPTS, Canvas, CanvasError
from tests.support import TOKEN, CanvasTestCase, FakeCanvas, flaky

COURSES = "/api/v1/courses"


class ClientTests(CanvasTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = Canvas(self.canvas.url, TOKEN)

    def test_every_page_is_read(self):
        self.canvas.routes[COURSES] = [{"id": i} for i in range(250)]
        self.assertEqual([c["id"] for c in self.client.courses()], list(range(250)))
        self.assertEqual(self.canvas.count(COURSES), 3)

    def test_fractional_rate_limit_header(self):
        self.canvas.routes[COURSES] = [{"id": 1}]
        self.client.courses()
        self.assertEqual(self.client.rate_remaining, 599.48)

    def test_throttling_is_retried_in_both_its_forms(self):
        for status in (429, 403):
            self.canvas.routes[COURSES] = flaky(
                2, status, b"403 Forbidden (Rate Limit Exceeded)", [{"id": 1}]
            )
            self.assertEqual(len(self.client.courses()), 1)

    def test_retry_after_is_respected(self):
        self.canvas.routes[COURSES] = flaky(1, 429, {}, [], Retry_After="7")
        self.client.courses()
        self.sleep.assert_called_once_with(7.0)

    def test_server_errors_are_retried_then_reported(self):
        self.canvas.routes[COURSES] = flaky(99, 503, {}, [])
        with self.assertRaises(CanvasError) as caught:
            self.client.courses()
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(self.canvas.count(COURSES), MAX_ATTEMPTS)

    def test_rejected_token_is_not_retried_and_says_what_to_do(self):
        self.canvas.routes[COURSES] = flaky(
            99, 401, {"errors": [{"message": "Invalid access token."}]}, []
        )
        with self.assertRaises(CanvasError) as caught:
            self.client.courses()
        self.assertEqual(caught.exception.status, 401)
        self.assertIn("Make a new one", str(caught.exception))
        self.assertEqual(self.canvas.count(COURSES), 1)

    def test_unauthorised_page_is_not_mistaken_for_a_bad_token(self):
        path = "/api/v1/courses/5/assignments"
        self.canvas.routes[path] = flaky(
            99, 401, {"status": "unauthorized", "errors": [{"message": "user not authorized"}]}, []
        )
        with self.assertRaises(CanvasError) as caught:
            self.client.assignments(5)
        self.assertEqual(caught.exception.status, 403)

    def test_token_never_follows_a_next_link_to_another_site(self):
        other = FakeCanvas()
        self.addCleanup(other.close)
        self.canvas.routes[COURSES] = lambda handler: handler.reply(
            200, [{"id": 1}], Link='<{}{}?page=2>; rel="next"'.format(other.url, COURSES)
        )
        with self.assertRaises(CanvasError):
            self.client.courses()
        self.assertEqual(other.requests, [])

    def test_token_never_follows_a_redirect_to_another_site(self):
        other = FakeCanvas()
        self.addCleanup(other.close)
        self.canvas.routes["/api/v1/users/self"] = lambda handler: handler.reply(
            302, None, Location=other.url + "/login"
        )
        with self.assertRaises(CanvasError):
            self.client.self_user()
        self.assertEqual(other.requests, [])

    def test_a_web_page_is_not_canvas(self):
        self.canvas.routes["/api/v1/users/self"] = lambda handler: handler.reply(200, b"<html>")
        with self.assertRaises(CanvasError) as caught:
            self.client.self_user()
        self.assertIn("did not answer like Canvas", str(caught.exception))

    def test_dropped_connection_and_dead_host_become_a_plain_error(self):
        def hang_up(handler):
            handler.send_response(200)
            handler.send_header("Content-Length", "500")
            handler.end_headers()
            handler.wfile.write(b"[")
            handler.connection.shutdown(socket.SHUT_RDWR)

        self.canvas.routes[COURSES] = hang_up
        with self.assertRaises(CanvasError) as caught:
            self.client.courses()
        self.assertEqual(caught.exception.status, 0)

        with self.assertRaises(CanvasError):
            Canvas("http://127.0.0.1:1", TOKEN).courses()

    def test_no_error_contains_the_token(self):
        for status in (400, 401, 403, 404, 500):
            self.canvas.routes[COURSES] = flaky(99, status, {"token": TOKEN}, [])
            with self.assertRaises(CanvasError) as caught:
                self.client.courses()
            self.assertNotIn(TOKEN, str(caught.exception))


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import subprocess
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from canvas_brief import config
from tests.support import TOKEN, HomeTestCase


class AddressTests(unittest.TestCase):
    def test_what_people_paste(self):
        for raw, expected in {
            "school.instructure.com": "https://school.instructure.com",
            " https://School.instructure.com/ ": "https://school.instructure.com",
            "https://school.instructure.com/courses/123?x=1": "https://school.instructure.com",
            "http://school.instructure.com": "https://school.instructure.com",
            "canvas.school.edu:8443/login": "https://canvas.school.edu:8443",
            "http://127.0.0.1:8000": "http://127.0.0.1:8000",
            "http://localhost:3000/x": "http://localhost:3000",
            "": "",
            "school": "",
            "my school dot com": "",
            "https://": "",
            "https://school.edu:port": "",
        }.items():
            self.assertEqual(config.normalize_base_url(raw), expected, raw)


class TokenTests(unittest.TestCase):
    def run_save(self, token=TOKEN, code=0):
        done = subprocess.CompletedProcess([], code, "", "security: " + token)
        with mock.patch("canvas_brief.config.subprocess.run", return_value=done) as run:
            try:
                config.save_token(token)
            finally:
                self.calls = run.call_args_list

    def test_the_token_is_never_an_argument(self):
        # Arguments are visible to every process on the Mac.
        self.run_save()
        (args, kwargs), = self.calls
        self.assertNotIn(TOKEN, " ".join(args[0]))
        self.assertIn('-w "{}"'.format(TOKEN), kwargs["input"])

    def test_a_failure_does_not_repeat_the_token(self):
        with self.assertRaises(OSError) as caught:
            self.run_save(code=1)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_nothing_that_could_be_a_second_command_gets_through(self):
        for bad in ("", "short", 'x" -T "/bin/sh' * 3, TOKEN + "\ndelete-keychain", TOKEN + " x"):
            with self.assertRaises(ValueError):
                self.run_save(bad)
            self.assertEqual(self.calls, [])


class SettingsFileTests(HomeTestCase):
    def test_settings_from_an_older_version_are_kept(self):
        config.config_path().write_text('{"canvas_base_url": "https://a.edu", "token_added_at": 5}')
        cfg = config.load()
        config.save(cfg)
        self.assertEqual(config.load()["token_added_at"], 5)
        self.assertEqual(cfg["schedule_hour"], 7)

    def test_a_damaged_file_is_set_aside_not_overwritten(self):
        config.config_path().write_text('{"canvas_base_url": "https://a.e')
        config.save(config.load())
        kept = Path(self.home) / "config.json.damaged"
        self.assertIn("https://a.e", kept.read_text())

    def test_only_the_owner_can_read_it(self):
        self.assertEqual(config.save(self.cfg).stat().st_mode & 0o777, 0o600)

    def test_days_until_the_token_runs_out(self):
        self.cfg["token_expires_on"] = "2027-01-10"
        self.assertEqual(config.token_days_left(self.cfg, date(2027, 1, 7)), 3)
        self.cfg["token_expires_on"] = None
        self.assertIsNone(config.token_days_left(self.cfg))


if __name__ == "__main__":
    unittest.main()

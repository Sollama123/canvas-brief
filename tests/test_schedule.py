from __future__ import annotations

import plistlib
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from canvas_brief import config, schedule
from tests.support import HomeTestCase, run_cli


class ScheduleTests(HomeTestCase):
    """Never touches the real launchd: both the folder and the command are replaced."""

    def setUp(self) -> None:
        super().setUp()
        self.agents = Path(self.home) / "R&D <agents>"
        accepted = subprocess.CompletedProcess([], 0, "", "")
        for target, value in (
            ("agents_dir", mock.Mock(return_value=self.agents)),
            ("_launchctl", mock.Mock(return_value=accepted)),
        ):
            patch = mock.patch("canvas_brief.schedule." + target, value)
            patch.start()
            self.addCleanup(patch.stop)

    def read(self, name="com.canvasbrief.app"):
        return plistlib.loads((self.agents / (name + ".plist")).read_bytes())

    def test_the_job_runs_daily_at_the_chosen_time(self):
        self.assertEqual(run_cli("schedule", "--hour", "6", "--minute", "5")[0], 0)
        job = self.read()
        self.assertEqual(job["StartCalendarInterval"], {"Hour": 6, "Minute": 5})
        self.assertEqual(job["ProgramArguments"][1:], ["-m", "canvas_brief", "daily"])
        self.assertEqual(config.load()["schedule_hour"], 6)
        self.assertTrue(schedule.installed(self.cfg))

    def test_folder_names_with_markup_do_not_break_the_file(self):
        with mock.patch("canvas_brief.schedule.REPO_ROOT", Path("/Users/x/R&D <new>")):
            schedule.install(self.cfg)
        self.assertEqual(self.read()["WorkingDirectory"], "/Users/x/R&D <new>")

    def test_removing_takes_both_jobs(self):
        run_cli("schedule", "--docs-every", "30")
        self.assertEqual(self.read("com.canvasbrief.app.docs")["StartInterval"], 1800)
        run_cli("schedule", "--remove")
        self.assertEqual(list(self.agents.iterdir()), [])
        self.assertFalse(schedule.installed(self.cfg))

    def test_a_time_that_does_not_exist_is_refused(self):
        self.assertEqual(run_cli("schedule", "--hour", "25")[0], 1)
        self.assertFalse(self.agents.exists())

    def test_refusal_by_macos_is_reported(self):
        schedule._launchctl.return_value = subprocess.CompletedProcess([], 0, "", "Load failed: 5")
        with self.assertRaises(OSError):
            schedule.install(self.cfg)


if __name__ == "__main__":
    unittest.main()

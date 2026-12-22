from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import build_app


class LauncherTests(unittest.TestCase):
    def test_an_awkward_folder_name_is_text_not_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / 'My "$(touch pwned)" & Mum\'s app'
            stub = root / "bin" / "osascript"
            stub.parent.mkdir()
            stub.write_text('#!/bin/sh\nfor last; do :; done\nprintf %s "$last" > "$OUT"\n')
            stub.chmod(0o755)
            script = root / "launch.sh"
            script.write_text(build_app.launcher_script(project), encoding="utf-8")
            env = {"PATH": "{}:{}".format(stub.parent, os.environ["PATH"]), "OUT": str(root / "alert")}
            done = subprocess.run(["sh", str(script)], cwd=tmp, env=env)
            self.assertEqual(done.returncode, 1)
            self.assertIn(str(project), (root / "alert").read_text(encoding="utf-8"))
            self.assertFalse((root / "pwned").exists())


if __name__ == "__main__":
    unittest.main()

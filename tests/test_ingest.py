"""Tests for copying documents out of a cloud folder into a local one."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from canvas_brief import ingest


class TestIngest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        root = Path(self._tmp.name)
        self.source = root / "Cloud"
        self.dest = root / "Local"
        self.source.mkdir()
        self.dest.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_documents_are_copied_and_junk_is_ignored(self):
        (self.source / "note.txt").write_text("Final exam 2026-12-15", encoding="utf-8")
        (self.source / "syllabus.pdf").write_bytes(b"%PDF-1.4 fake")
        # These must not travel: not documents.
        (self.source / "setup.exe").write_bytes(b"MZ")
        (self.source / "movie.mp4").write_bytes(b"\x00" * 10)
        (self.source / ".hidden.txt").write_text("nope", encoding="utf-8")
        (self.source / "~$lock.docx").write_bytes(b"x")

        result = ingest.copy_documents([str(self.source)], str(self.dest))
        self.assertEqual(result["copied"], 2)
        names = sorted(p.name for p in self.dest.iterdir())
        self.assertEqual(names, ["note.txt", "syllabus.pdf"])

    def test_subfolders_and_names_are_preserved(self):
        sub = self.source / "Classroom" / "2P"
        sub.mkdir(parents=True)
        (sub / "handout.pdf").write_bytes(b"%PDF fake")
        ingest.copy_documents([str(self.source)], str(self.dest))
        self.assertTrue((self.dest / "Classroom" / "2P" / "handout.pdf").is_file())

    def test_unchanged_files_are_not_re_copied(self):
        (self.source / "note.txt").write_text("hello", encoding="utf-8")
        first = ingest.copy_documents([str(self.source)], str(self.dest))
        second = ingest.copy_documents([str(self.source)], str(self.dest))
        self.assertEqual(first["copied"], 1)
        self.assertEqual(second["copied"], 0)
        self.assertEqual(second["unchanged"], 1)

    @unittest.skipUnless(sys.platform == "darwin", "only macOS allows a link with an empty target")
    def test_cloud_only_placeholders_are_counted_not_copied(self):
        real = self.source / "real.txt"
        real.write_text("content", encoding="utf-8")
        ghost = self.source / "not-downloaded.pdf"
        os.symlink("", str(ghost))  # the Drive "not downloaded" marker

        result = ingest.copy_documents([str(self.source)], str(self.dest))
        self.assertEqual(result["copied"], 1)
        self.assertEqual(result["cloud_only"], 1)
        self.assertFalse((self.dest / "not-downloaded.pdf").exists())

    def test_existing_newer_file_is_left_alone(self):
        # The local copy was edited and is newer than the cloud source: ingest
        # must not clobber it.
        (self.source / "note.txt").write_text("from the cloud", encoding="utf-8")
        existing = self.dest / "note.txt"
        existing.write_text("edited locally, longer and newer", encoding="utf-8")
        newer = os.path.getmtime(existing) + 3600
        os.utime(existing, (newer, newer))

        result = ingest.copy_documents([str(self.source)], str(self.dest))
        self.assertEqual(result["copied"], 0)
        self.assertEqual(result["newer_local"], 1)
        self.assertEqual(existing.read_text(encoding="utf-8"), "edited locally, longer and newer")

    def test_older_local_file_is_updated_from_the_cloud(self):
        # The reverse: the local copy is stale, the cloud moved on -> refresh it.
        (self.source / "note.txt").write_text("new cloud content", encoding="utf-8")
        existing = self.dest / "note.txt"
        existing.write_text("old", encoding="utf-8")
        older = os.path.getmtime(existing) - 3600
        os.utime(existing, (older, older))

        result = ingest.copy_documents([str(self.source)], str(self.dest))
        self.assertEqual(result["copied"], 1)
        self.assertEqual(existing.read_text(encoding="utf-8"), "new cloud content")

    def test_missing_source_is_harmless(self):
        result = ingest.copy_documents([str(self.source / "nope")], str(self.dest))
        self.assertEqual(result["copied"], 0)
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()

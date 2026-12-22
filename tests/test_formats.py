"""Prove the scanner reads the formats Google's export produces.

When you bulk-download from Drive, Google converts native documents to
.docx / .xlsx / .pptx. This builds minimal but structurally real files of each
type and checks the scanner extracts their text without any external tool.
"""

from __future__ import annotations

import os
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from canvas_brief import config, docs, store, syncer


def make_docx(path: Path, text: str) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>{}</w:t></w:r></w:p></w:body></w:document>"
    ).format(text)
    with zipfile.ZipFile(str(path), "w") as archive:
        archive.writestr("word/document.xml", xml)


def make_pptx(path: Path, text: str) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<a:t>{}</a:t></p:sld>"
    ).format(text)
    with zipfile.ZipFile(str(path), "w") as archive:
        archive.writestr("ppt/slides/slide1.xml", xml)


def make_xlsx(path: Path, values) -> None:
    items = "".join("<si><t>{}</t></si>".format(v) for v in values)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<sst>{}</sst>".format(items)
    )
    with zipfile.ZipFile(str(path), "w") as archive:
        archive.writestr("xl/sharedStrings.xml", xml)


class TestGoogleExportFormats(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self._old_home = os.environ.get("CANVAS_BRIEF_HOME")
        os.environ["CANVAS_BRIEF_HOME"] = self._tmp.name
        self.docs_dir = Path(self._tmp.name) / "School"
        self.docs_dir.mkdir()
        self.conn = store.connect()
        store.init(self.conn)
        self.cfg = config.load()
        self.cfg["docs_dirs"] = [str(self.docs_dir)]
        config.save(self.cfg)

    def tearDown(self) -> None:
        self.conn.close()
        if self._old_home is None:
            os.environ.pop("CANVAS_BRIEF_HOME", None)
        else:
            os.environ["CANVAS_BRIEF_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_docx_export_text_is_extracted(self):
        path = self.docs_dir / "Lit essay draft.docx"
        make_docx(path, "Unit 3 essay is due 2026-12-15 and worth 100 points")
        text = docs.extract_text(path)
        self.assertIn("2026-12-15", text)
        self.assertIn("100 points", text)

    def test_pptx_export_text_is_extracted(self):
        path = self.docs_dir / "Lesson slides.pptx"
        make_pptx(path, "Photosynthesis quiz on Friday")
        text = docs.extract_text(path)
        self.assertIn("Photosynthesis", text)

    def test_xlsx_export_text_is_extracted(self):
        path = self.docs_dir / "Grade tracker.xlsx"
        make_xlsx(path, ["Assignment", "Due", "Points", "2026-12-09"])
        text = docs.extract_text(path)
        self.assertIn("2026-12-09", text)
        self.assertIn("Points", text)

    def test_a_scan_picks_up_all_three(self):
        make_docx(self.docs_dir / "Essay.docx", "Final exam 2026-12-15")
        make_pptx(self.docs_dir / "Slides.pptx", "Quiz due 2026-12-11")
        make_xlsx(self.docs_dir / "Tracker.xlsx", ["due 2026-12-09"])

        report = syncer.scan_documents(self.conn, self.cfg)
        self.assertEqual(report["scanned"], 3)
        self.assertEqual(len(report["new"]), 3)

        rows = list(self.conn.execute("SELECT title, excerpt FROM docs"))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row["excerpt"] for row in rows))
        self.assertTrue(any("2026-12" in row["excerpt"] for row in rows))

    def test_a_corrupt_export_does_not_break_the_scan(self):
        (self.docs_dir / "broken.docx").write_bytes(b"this is not a zip")
        make_docx(self.docs_dir / "good.docx", "real content")
        report = syncer.scan_documents(self.conn, self.cfg)
        # The broken file is indexed (hashable) but yields no text; the good one
        # still comes through.
        self.assertEqual(report["scanned"], 2)
        good = [r for r in self.conn.execute("SELECT excerpt FROM docs") if r["excerpt"]]
        self.assertEqual(len(good), 1)


if __name__ == "__main__":
    unittest.main()

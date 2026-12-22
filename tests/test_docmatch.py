from __future__ import annotations

import unittest

from canvas_brief import docmatch


DOCS = [
    {
        "path": "/Users/x/School/GoogleDocs/Documents/Gold-Rush-Research-Notes.docx",
        "title": "Gold Rush Research Notes",
        "excerpt": "California gold rush miners 1849 travel routes and mining camps.",
        "mtime": 100,
    },
    {
        "path": "/Users/x/School/GoogleDocs/Documents/Science-Lab-Report-Draft.docx",
        "title": "Science Lab Report Draft",
        "excerpt": "Hypothesis, procedure, data table, conclusion for the density lab.",
        "mtime": 200,
    },
    {
        "path": "/Users/x/School/GoogleDocs/Slides/History-Presentation.pptx",
        "title": "History Presentation",
        "excerpt": "Slides about westward expansion and the gold rush economy.",
        "mtime": 50,
    },
    {
        "path": "/Users/x/School/scan.pdf",
        "title": "scan",
        "excerpt": "start of the art club meeting notes",
        "mtime": 10,
    },
]


class MatchTests(unittest.TestCase):
    def test_title_hit_beats_body_hit(self):
        found = docmatch.match(DOCS, "Gold Rush Research Notes", limit=3)
        self.assertTrue(found)
        self.assertEqual(found[0]["title"], "Gold Rush Research Notes")
        self.assertGreater(found[0]["score"], 0)

    def test_single_body_word_is_not_enough(self):
        # "westward" appears only in the body of the presentation, so one weak
        # hit must not drag the file in.
        found = docmatch.match(DOCS, "westward", limit=3)
        self.assertEqual(found, [])

    def test_many_body_words_can_carry_a_match(self):
        found = docmatch.match(DOCS, "density conclusion data", limit=3)
        self.assertEqual([item["title"] for item in found], ["Science Lab Report Draft"])

    def test_two_body_words_are_not_enough(self):
        self.assertEqual(docmatch.match(DOCS, "density conclusion", limit=3), [])

    def test_stopword_only_title_falls_back(self):
        found = docmatch.match(DOCS, "Final Project", limit=3)
        self.assertEqual(found, [])

    def test_word_boundary(self):
        # 'art' must not match inside 'start'.
        docs = [{"path": "/a.txt", "title": "Restart plan", "excerpt": "start"}]
        self.assertEqual(docmatch.search(docs, "art plan"), [])
        # Two body words are not enough on their own.
        self.assertEqual(docmatch.match(DOCS, "art club", limit=3), [])

    def test_a_different_step_is_not_offered(self):
        docs = [{"path": "/a.docx", "title": "Step 5 artist statement", "excerpt": ""}]
        self.assertEqual(len(docmatch.match(docs, "Step 5: Artist Statement")), 1)
        self.assertLess(
            docmatch.match(docs, "Step 6: Artist Statement")[0]["score"],
            docmatch.match(docs, "Step 5: Artist Statement")[0]["score"],
        )

    def test_snippet_is_trimmed(self):
        found = docmatch.match(DOCS, "gold rush", limit=1)
        snippet = found[0]["snippet"]
        self.assertLessEqual(len(snippet), 200)


class SearchTests(unittest.TestCase):
    def test_all_words_required(self):
        self.assertEqual(docmatch.search(DOCS, "gold density"), [])
        found = docmatch.search(DOCS, "gold rush")
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0]["title"], "Gold Rush Research Notes")

    def test_short_query_returns_nothing(self):
        self.assertEqual(docmatch.search(DOCS, ""), [])
        self.assertEqual(docmatch.search(DOCS, "a"), [])

    def test_one_word_search_still_works(self):
        found = docmatch.search(DOCS, "density")
        self.assertEqual([item["title"] for item in found], ["Science Lab Report Draft"])

    def test_last_word_matches_while_it_is_being_typed(self):
        self.assertEqual(len(docmatch.search(DOCS, "gold ru")), 2)
        self.assertEqual(docmatch.search(DOCS, "gol rush"), [])

    def test_snippet_keeps_its_capitals(self):
        self.assertIn("California", docmatch.search(DOCS, "research notes")[0]["snippet"])

    def test_kind_labels(self):
        found = docmatch.search(DOCS, "history presentation")
        self.assertEqual(found[0]["kind"], "slides")


class UnicodeTests(unittest.TestCase):
    """A Spanish-class drive is full of accented file names."""

    def test_accented_words_are_not_split(self):
        self.assertEqual(
            docmatch.terms("Día de acción de gracias"),
            ["día", "acción", "gracias"],
        )

    def test_accented_title_matches_accented_file(self):
        docs = [
            {
                "path": "/Users/x/School/Día-de-acción-de-gracias-plan.docx",
                "title": "Día de acción de gracias plan",
                "excerpt": "gracias acción día",
                "mtime": 1,
            }
        ]
        found = docmatch.match(docs, "Día de acción de gracias")
        self.assertTrue(found)
        self.assertEqual(found[0]["score"], 12)

    def test_accents_as_macos_stores_them_in_file_names(self):
        import unicodedata

        name = unicodedata.normalize("NFD", "Día de acción de gracias")
        docs = [{"path": "/x/" + name, "title": name, "excerpt": ""}]
        self.assertEqual(len(docmatch.match(docs, "Día de acción de gracias")), 1)

    def test_wrong_accent_is_a_different_word(self):
        # "accion" and "acción" are different tokens; matching must not conflate
        # them silently, but both should still be searchable on their own.
        self.assertEqual(docmatch.terms("acción"), ["acción"])
        self.assertEqual(docmatch.terms("accion"), ["accion"])

    def test_search_finds_accented_content(self):
        docs = [
            {"path": "/x/resume.docx", "title": "résumé", "excerpt": "café", "mtime": 1}
        ]
        self.assertEqual(len(docmatch.search(docs, "café résumé")), 1)

    def test_cjk_titles_do_not_crash(self):
        docs = [{"path": "/x/考.docx", "title": "小考", "excerpt": "寒暄话", "mtime": 1}]
        # Must not raise, whether or not it matches.
        docmatch.match(docs, "4. 小考(寒暄话...)")
        docmatch.search(docs, "小考")


if __name__ == "__main__":
    unittest.main()

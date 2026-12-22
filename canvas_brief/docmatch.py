"""Match local documents to Canvas assignments, and search them.

The point of the briefing is to say "this thing is already on your Mac, here it
is, and it is due soon". That needs two small, explainable operations:

* ``match``  - given an assignment title, find the few files that are probably
  its source material or the student's draft.
* ``search`` - plain keyword search over file names and extracted text.

Both are deliberately simple arithmetic over word hits. No model, no network,
no guessing: every match can be explained by the words that overlapped, and the
UI shows them.
"""

from __future__ import annotations

import heapq
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Set, Union

# Words too common to tell two school files apart. Kept short on purpose: a
# token we drop can never create a match, so dropping too much is the safer
# mistake.
STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "your",
    "you",
    "this",
    "that",
    "from",
    "copy",
    "of",
    "a",
    "an",
    "to",
    "in",
    "on",
    "at",
    "by",
    "my",
    "our",
    "we",
    "is",
    "are",
    "be",
    "as",
    "it",
    "or",
    "if",
    "do",
    "done",
    "new",
    "untitled",
    "part",
    "final",
    "project",
    "unit",
    "quiz",
    "test",
    "exam",
    "essay",
    "assignment",
    "work",
    "worksheet",
    "activity",
    "doc",
    "document",
    "file",
    "pdf",
    "draft",
    "student",
    "name",
    "date",
    "period",
    "class",
    "grade",
    "week",
    "day",
    "chapter",
    "lesson",
    "homework",
    "hw",
    "notes",
    "review",
    "guide",
    "study",
    "practice",
    "page",
    "pages",
    "sheet",
    "template",
}

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def _words(text: Any) -> List[str]:
    # macOS hands out file names with accents split off their letters; Canvas does not.
    return _WORD.findall(unicodedata.normalize("NFC", str(text or "")).lower())


class Library:
    """The indexed files with their words looked up once, not once per assignment."""

    def __init__(self, docs: Iterable[Dict[str, Any]]) -> None:
        self.docs = list(docs)
        self.names: List[Set[str]] = []
        self.in_name: Dict[str, List[int]] = {}
        self.in_body: Dict[str, List[int]] = {}
        for index, doc in enumerate(self.docs):
            name = set(_words(doc.get("title")))
            self.names.append(name)
            for word in name:
                self.in_name.setdefault(word, []).append(index)
            for word in set(_words(doc.get("excerpt"))) - name:
                self.in_body.setdefault(word, []).append(index)


Docs = Union[Library, List[Dict[str, Any]]]


def _library(docs: Docs) -> Library:
    return docs if isinstance(docs, Library) else Library(docs)


def terms(text: str) -> List[str]:
    """Significant words, in order, without duplicates."""
    words = [w for w in _words(text) if len(w) > 2]
    keep = [w for w in words if w not in STOPWORDS]
    # If the title was nothing but stopwords ("Final Project"), fall back to the
    # raw words rather than matching nothing at all.
    chosen = keep or [w for w in words if len(w) > 3]
    seen = set()
    out = []
    for word in chosen:
        if word not in seen:
            seen.add(word)
            out.append(word)
    return out[:12]


def _snippet(text: str, words: Iterable[str], width: int = 180) -> str:
    """A readable slice of the document around the first hit."""
    body = re.sub(r"\s+", " ", text or "").strip()
    if not body:
        return ""
    lowered = body.lower()
    position = -1
    for word in words:
        found = lowered.find(word)
        if found >= 0 and (position < 0 or found < position):
            position = found
    if position < 0:
        return body[:width] + ("…" if len(body) > width else "")
    start = max(0, position - width // 3)
    end = min(len(body), start + width)
    piece = body[start:end].strip()
    return ("…" if start else "") + piece + ("…" if end < len(body) else "")


def _kind(path: str) -> str:
    from . import native

    if native.is_native_path(path):
        parsed = native.split_path(path)
        kind = parsed[0] if parsed else ""
        return {
            "document": "doc",
            "spreadsheet": "sheet",
            "presentation": "slides",
            "form": "form",
            "drawing": "drawing",
        }.get(kind, "drive")
    suffix = (path.rsplit(".", 1)[-1] if "." in path else "").lower()
    return {
        "docx": "doc",
        "doc": "doc",
        "pdf": "pdf",
        "pptx": "slides",
        "ppt": "slides",
        "xlsx": "sheet",
        "xls": "sheet",
        "csv": "sheet",
        "html": "page",
        "txt": "text",
        "md": "text",
    }.get(suffix, "file")


def _public(doc: Dict[str, Any], score: int, hits: List[str]) -> Dict[str, Any]:
    from . import native

    path = str(doc.get("path") or "")
    is_drive = native.is_native_path(path)
    return {
        "path": path,
        "title": doc.get("title") or path.rsplit("/", 1)[-1],
        "folder": path.rsplit("/", 1)[0] if ("/" in path and not is_drive) else "",
        "kind": _kind(path),
        "score": score,
        "snippet": _snippet(str(doc.get("excerpt") or ""), hits),
        "is_drive": is_drive,
    }


def _best(library: Library, scored: List[tuple], limit: int) -> List[Dict[str, Any]]:
    best = heapq.nsmallest(
        limit, scored, key=lambda item: (-item[0], -float(library.docs[item[1]].get("mtime") or 0))
    )
    return [_public(library.docs[index], score, hits) for score, index, hits in best]


def match(docs: Docs, title: str, course: str = "", limit: int = 3) -> List[Dict[str, Any]]:
    """Files that plausibly belong to one assignment.

    Rules, in order of weight:

    * a title word inside the *file name* is strong evidence  (4 points)
    * a title word anywhere in the extracted text is weaker  (1 point)

    Guard rails learned from real data:

    * one shared word is not enough, or "Step 5: Artist Statement" pulls in
      every other file containing "statement". Two distinct words are required,
      unless the assignment name is itself a single distinctive word
      ("Macbeth"), where one hit is the whole signal.
    * a number in the file name that the assignment does not mention is a
      warning sign: "Step 6" should not surface a "Step 5" file unpenalised.
    """
    words = terms(title)
    if not words:
        return []
    library = _library(docs)
    course_words = set(terms(course)) - {"class", "school"}
    wanted_numbers = {w for w in _words(title) if w.isdigit()}
    single_strong = len(words) == 1 and len(words[0]) >= 6

    name_hits: Dict[int, List[str]] = {}
    body_hits: Dict[int, List[str]] = {}
    for word in words:
        for index in library.in_name.get(word, ()):
            name_hits.setdefault(index, []).append(word)
        for index in library.in_body.get(word, ()):
            body_hits.setdefault(index, []).append(word)

    scored: List[tuple] = []
    for index in name_hits.keys() | body_hits.keys():
        named = name_hits.get(index, [])
        hits = named + body_hits.get(index, [])
        # Body-only evidence needs three separate words; two is usually a
        # coincidence ("step" + "statement" in an unrelated file).
        if not named and len(hits) < 3:
            continue
        if len(hits) < 2 and not (single_strong and named):
            continue
        score = 3 * len(named) + len(hits)
        if course_words & library.names[index]:
            score += 2
        if wanted_numbers and any(
            w.isdigit() and w not in wanted_numbers for w in library.names[index]
        ):
            score -= 4
        if score >= 2:
            scored.append((score, index, hits))
    return _best(library, scored, limit)


def search(docs: Docs, query: str, limit: int = 25) -> List[Dict[str, Any]]:
    """Keyword search: all words must appear somewhere, name hits rank higher.

    The last word counts from its first letters, because it may still be being typed.
    """
    words = terms(query) or [w for w in _words(query) if len(w) > 1]
    if not words:
        return []
    library = _library(docs)

    def find(word: str, prefix: bool) -> Dict[int, int]:
        points: Dict[int, int] = {}
        for table, worth in ((library.in_body, 2), (library.in_name, 6)):
            found = [w for w in table if w.startswith(word)] if prefix else [word]
            for form in found:
                for index in table.get(form, ()):
                    points[index] = worth
        return points

    totals = find(words[0], len(words) == 1)
    for position, word in enumerate(words[1:], start=2):
        more = find(word, position == len(words))
        totals = {index: totals[index] + more[index] for index in totals.keys() & more.keys()}
    return _best(library, [(score, index, words) for index, score in totals.items()], limit)

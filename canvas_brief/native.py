"""Index Google-native files on Drive as *links*, not downloads.

A .gdoc / .gsheet / .gslides on disk is a few hundred bytes of JSON carrying the
real document id. The document itself lives in Drive and opens in the browser.
Trying to materialize it (export, download, copy) is both unnecessary and lossy:
it goes stale the moment the student edits it, and it duplicates everything.

So instead we read the id out of the stub and index a *pointer*:
``gdrive://document/<id>``. That pointer is searchable and matchable exactly
like a local file, and opening it means opening the real document in the
browser the student is already signed into. Nothing is downloaded, and the
link is always the current version.

Only the stub is read (open, parse, close). No network, no credential, no write
to Drive.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .drivescan import SKIP_DIRS

# Extension -> the kind word used in the Drive URL.
KIND_BY_EXT = {
    ".gdoc": "document",
    ".gsheet": "spreadsheet",
    ".gslides": "presentation",
    ".gform": "form",
    ".gdraw": "drawing",
    ".gmap": "maps",
    ".gsite": "site",
}

URL_TEMPLATES = {
    "document": "https://docs.google.com/document/d/{id}/edit",
    "spreadsheet": "https://docs.google.com/spreadsheets/d/{id}/edit",
    "presentation": "https://docs.google.com/presentation/d/{id}/edit",
    "form": "https://docs.google.com/forms/d/{id}/edit",
    "drawing": "https://docs.google.com/drawings/d/{id}/edit",
}

SCHEME = "gdrive://"


def is_native_path(path: str) -> bool:
    return str(path or "").startswith(SCHEME)


def split_path(path: str) -> Optional[tuple]:
    """'gdrive://document/abc' -> ('document', 'abc')."""
    if not is_native_path(path):
        return None
    rest = path[len(SCHEME):]
    kind, _, identifier = rest.partition("/")
    if not kind or not identifier:
        return None
    return kind, identifier


def url_for(path: str) -> Optional[str]:
    parsed = split_path(path)
    if not parsed:
        return None
    kind, identifier = parsed
    template = URL_TEMPLATES.get(kind)
    if not template:
        return None
    return template.format(id=identifier)


def _read_id(stub: Path) -> Optional[str]:
    try:
        raw = stub.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if isinstance(data, dict):
        value = data.get("doc_id") or data.get("resource_id") or data.get("id")
        if isinstance(value, str) and value:
            return value
    return None


def scan(
    roots: Iterable[str],
    max_files: int = 20000,
) -> List[Dict[str, Any]]:
    """Find Google-native stubs under the given folders and index them as links.

    Returns rows shaped like the ones ``store.upsert_docs`` expects, but with a
    ``gdrive://`` path and a ``url``. ``excerpt`` holds the title so that name
    and text matching behave consistently with local files.
    """
    results: List[Dict[str, Any]] = []
    seen = set()

    for root_text in roots:
        root = Path(root_text).expanduser()
        if not root.is_dir():
            continue
        for current, dirnames, filenames in os.walk(str(root)):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for name in filenames:
                if name.startswith("."):
                    continue
                suffix = Path(name).suffix.lower()
                kind = KIND_BY_EXT.get(suffix)
                if not kind:
                    continue
                stub = Path(current) / name
                identifier = _read_id(stub)
                if not identifier:
                    continue
                path = "{}{}/{}".format(SCHEME, kind, identifier)
                if path in seen:
                    continue
                seen.add(path)
                try:
                    mtime = stub.stat().st_mtime
                except OSError:
                    mtime = 0.0
                title = stub.stem
                results.append(
                    {
                        "path": path,
                        "title": title,
                        # Kept as the title so keyword matching works the same
                        # as for a local document.
                        "excerpt": title,
                        "mtime": mtime,
                        "size": 0,
                        "sha256": "native:" + identifier,
                        "url": url_for(path) or "",
                    }
                )
                if len(results) >= max_files:
                    return results

    results.sort(key=lambda item: item["title"].lower())
    return results

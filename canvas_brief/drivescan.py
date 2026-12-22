"""Read-only scanner for a local documents folder.

Why this rather than the Google Drive API: Drive for Desktop (or iCloud Drive, or
Dropbox) already keeps real files on this disk. Reading that folder means no
OAuth, no API quota, no third-party traffic, and nothing that looks like
automation to Google. The only thing leaving this machine is HTTPS to Canvas.

Hard guarantee: every file is opened with mode "rb". There is no write path in
this module, and the scanner refuses to follow symlinks that escape the root.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from . import docs as docio

SKIP_DIRS = {
    ".git",
    ".svn",
    "node_modules",
    "__pycache__",
    ".Trash",
    ".thumbnails",
    "tmp",
}

# Files that are local caches, not coursework.
SKIP_SUFFIXES = {".tmp", ".lock", ".part", ".crdownload", ".icloud"}


def is_cloud_placeholder(path: Path) -> bool:
    """True for an item that is listed but not materialized on this disk.

    Google Drive's FileProvider presents a not-yet-downloaded file as a
    zero-length link with no target: os.readlink returns '' and os.stat raises
    FileNotFoundError. It becomes a normal file once downloaded. We cannot read
    it, but it is not gone — so it must never be treated as a deletion.
    """
    if path.is_dir():
        return False
    try:
        path.stat()
        return False
    except FileNotFoundError:
        try:
            return path.is_symlink() and os.readlink(str(path)) == ""
        except OSError:
            return False
    except OSError:
        return False


def scan(
    roots: Iterable[str],
    known: Optional[Dict[str, object]] = None,
    max_files: int = 5000,
    errors: Optional[List[str]] = None,
    cloud_only: Optional[List[str]] = None,
    roots_ok: Optional[List[str]] = None,
) -> List[Dict[str, object]]:
    """Walk the given folders and return metadata + an excerpt for each document.

    `known` maps path -> either a sha256 string (legacy) or a dict with
    sha256/mtime/size. When a file's size and mtime still match the stored
    record, its hash is reused and the file is not opened at all. That matters
    for cloud folders: in Google Drive's streaming mode, reading a file pulls
    it over the network, so re-hashing everything on every rescan would mean
    re-downloading the whole folder each time. With this check a no-change
    rescan is pure metadata.

    Files whose content changed are returned with an excerpt; unchanged files
    come back with excerpt '' so the caller keeps the previously extracted text.

    `errors` is filled with any folder we could not enumerate (for example when
    macOS privacy protection denies a background process access to a cloud
    folder). The caller must treat a non-empty errors list as "this scan is
    incomplete" and never as "these files were deleted".
    """
    prior_map: Dict[str, Dict[str, object]] = {}
    for key, value in (known or {}).items():
        if isinstance(value, dict):
            prior_map[str(key)] = value
        else:
            prior_map[str(key)] = {"sha256": value, "mtime": None, "size": None}

    def remember(message: str) -> None:
        if errors is not None:
            errors.append(message)

    results: List[Dict[str, object]] = []
    seen = 0

    for root_text in roots:
        root = Path(root_text).expanduser()
        if not root.exists() or not root.is_dir():
            continue
        try:
            # An unreadable root looks identical to an empty one to os.walk.
            # Probe it explicitly so we can tell the two apart.
            os.listdir(str(root))
        except OSError as exc:
            remember("{}: {}".format(root, exc))
            continue
        root_resolved = root.resolve()
        root_failed = {"value": False}

        def on_walk_error(exc: OSError) -> None:
            # A subfolder we could not descend into means this root was only
            # partially scanned, so it must not be pruned against.
            root_failed["value"] = True
            remember("{}: {}".format(getattr(exc, "filename", "?"), exc))

        for current, dirnames, filenames in os.walk(
            str(root), followlinks=False, onerror=on_walk_error
        ):
            dirnames[:] = [
                d
                for d in dirnames
                if d not in SKIP_DIRS and not d.startswith(".")
            ]
            for name in sorted(filenames):
                if seen >= max_files:
                    return results
                suffix = Path(name).suffix.lower()
                if suffix not in docio.DOC_EXTENSIONS or suffix in SKIP_SUFFIXES:
                    continue
                if name.startswith("~$") or name.startswith("."):
                    continue

                path = Path(current) / name
                key = str(path)

                # Not downloaded from the cloud yet: report it, never call it a
                # deletion, and do not let it abort the rest of the scan.
                if is_cloud_placeholder(path):
                    if cloud_only is not None:
                        cloud_only.append(key)
                    continue

                try:
                    resolved = path.resolve()
                except OSError:
                    continue
                if root_resolved not in resolved.parents and resolved != root_resolved:
                    continue  # symlink pointing outside the allowed root
                if not resolved.is_file():
                    continue

                seen += 1
                try:
                    stat = path.stat()
                except OSError:
                    continue

                prior = prior_map.get(key) or {}
                unchanged = (
                    prior.get("sha256")
                    and prior.get("size") == stat.st_size
                    and prior.get("mtime") is not None
                    and abs(float(prior.get("mtime") or 0) - stat.st_mtime) < 0.001
                )

                if unchanged:
                    digest = str(prior.get("sha256"))
                else:
                    digest = _hash_file(path)
                    if not digest:
                        continue

                excerpt = ""
                if not unchanged:
                    excerpt = docio.extract_text(path)[:1200]

                results.append(
                    {
                        "path": key,
                        "title": path.stem,
                        "mtime": stat.st_mtime,
                        "size": stat.st_size,
                        "sha256": digest,
                        "excerpt": excerpt,
                    }
                )

        if roots_ok is not None and not root_failed["value"]:
            roots_ok.append(str(root))

    return results


def _hash_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    try:
        with open(str(path), "rb") as handle:  # read-only, always
            while True:
                block = handle.read(chunk)
                if not block:
                    break
                digest.update(block)
    except OSError:
        return ""
    return digest.hexdigest()

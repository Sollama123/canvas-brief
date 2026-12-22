from __future__ import annotations

import os
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from . import config, drivescan, native, store
from .canvas import Canvas, CanvasError

# Canvas charges every open request against the student's quota before it starts,
# so a handful at a time is quick without ever getting near the limit.
PARALLEL_REQUESTS = 4

TEACHING_ROLES = {"teacher", "ta", "designer"}


class SyncError(Exception):
    """``token_rejected`` separates "make a new token" from "try again later"."""

    def __init__(self, message: str, token_rejected: bool = False) -> None:
        super().__init__(message)
        self.token_rejected = token_rejected


def scan_documents(
    conn: Any,
    cfg: Dict[str, Any],
    note: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Rescan the configured folders and report what actually changed.

    A file whose size and date match the last scan is not opened again. A file
    counts as changed only when its sha256 moves, which ignores pure mtime churn
    from the sync client.

    Returns lists, not counts, so the caller can show *which* files are new.
    """
    note = note or (lambda message: None)
    dirs = [d for d in (cfg.get("docs_dirs") or []) if d]
    note("Looking through your folders")
    links = index_drive_links(conn, dirs + list(cfg.get("ingest_from") or []))
    index = store.doc_index(conn)
    errors: List[str] = []
    cloud_only: List[str] = []
    roots_ok: List[str] = []
    documents = drivescan.scan(dirs, index, errors=errors, cloud_only=cloud_only, roots_ok=roots_ok)
    seen = {doc["path"] for doc in documents}

    new_files = [doc["path"] for doc in documents if doc["path"] not in index]
    changed_files = [
        doc["path"]
        for doc in documents
        if doc["path"] in index and index[doc["path"]].get("sha256") != doc["sha256"]
    ]

    # Prune only inside folders we fully read this time. A folder we could not
    # read (denied by macOS privacy, unmounted cloud drive, network hiccup)
    # looks exactly like one whose files were all deleted, and a cloud-only file
    # exists in Drive even though it is not on this disk. Neither may be
    # mistaken for a deletion.
    removed = store.prune_docs(
        conn,
        seen | set(cloud_only),
        scope_prefixes=[os.path.join(root, "") for root in roots_ok],
    )
    store.upsert_docs(conn, documents)

    if cloud_only:
        note("Documents: {} file(s) not downloaded from Drive yet".format(len(cloud_only)))

    return {
        "scanned": len(documents),
        "links": links,
        "new": sorted(new_files),
        "changed": sorted(changed_files),
        "removed": sorted(removed),
        "cloud_only": sorted(cloud_only),
        "errors": errors,
    }


def index_drive_links(conn: Any, roots: List[str]) -> int:
    """Index Google Docs, Sheets and Slides in these folders as links to open.

    Reads only the small pointer file each one leaves on disk. Links are dropped
    only when every folder could be read and is not suddenly empty, which is
    what a Drive that is still starting up looks like.
    """
    links = native.scan(roots)
    if links and all(os.path.isdir(os.path.expanduser(root)) for root in roots):
        store.replace_drive_links(conn, links)
    else:
        store.upsert_docs(conn, links)
    return store.count_google_docs(conn)


def _is_mine(course: Any) -> bool:
    """A course this person takes, not one they teach or one that is closed to them."""
    if not isinstance(course, dict) or course.get("id") is None:
        return False
    if course.get("access_restricted_by_date") or not course.get("name"):
        return False
    roles = {e.get("type") for e in course.get("enrollments") or [] if isinstance(e, dict)}
    return not roles or not roles <= TEACHING_ROLES


def run(
    conn: Any,
    cfg: Dict[str, Any],
    verbose: bool = False,
    skip_docs: bool = False,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Pull Canvas data and scan local documents.

    Shared by the CLI (`canvas-brief sync`), the scheduled job (`daily`) and the
    app, so there is exactly one sync implementation. Every Canvas call is a GET.

    Each part is stored only once Canvas has answered it in full. A part that
    fails keeps what the last sync stored and is named in ``problems``.
    """
    def note(message: str) -> None:
        if progress:
            progress(message)

    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=30)).date().isoformat()
    end = (now + timedelta(days=120)).date().isoformat()

    counts: Dict[str, int] = {}
    problems: List[str] = []
    run_id = store.start_sync(conn)

    try:
        client = Canvas(cfg.get("canvas_base_url") or "", config.get_token() or "", verbose=verbose)
        note("Reading your courses")
        courses = [course for course in client.courses() if _is_mine(course)]
        if courses:
            counts["courses"] = store.upsert_courses(conn, courses)
            store.retire_courses(conn, [course["id"] for course in courses])
        elif store.course_rows(conn):
            problems.append("Canvas lists no current courses. Showing the ones from last time.")
        names = {course["id"]: course["name"] for course in courses}

        missing: List[Any] = []
        failed: Dict[str, List[str]] = {}  # reason -> what it hit
        failed_courses = 0
        counts["assignments"] = 0
        with ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS) as pool:
            jobs: Dict[Future, Any] = {
                pool.submit(client.assignments, course_id): course_id for course_id in names
            }
            jobs[pool.submit(client.planner_items, start, end)] = "planner"
            jobs[pool.submit(client.missing_submissions)] = "missing"
            for finished, job in enumerate(as_completed(jobs), start=1):
                what = jobs[job]
                note("Reading assignments ({} of {})".format(finished, len(jobs)))
                try:
                    rows = job.result()
                except CanvasError as exc:
                    label = {"planner": "To-do list", "missing": "Missing work"}.get(
                        what, names.get(what)
                    )
                    failed.setdefault(str(exc), []).append(str(label))
                    failed_courses += what in names
                    continue
                if what == "planner":
                    counts["planner"] = store.replace_planner(conn, rows)
                elif what == "missing":
                    missing = rows
                else:
                    counts["assignments"] += store.replace_assignments(conn, what, rows)

        if names and failed_courses == len(names):
            raise CanvasError(0, next(iter(failed)))
        problems.extend("{}: {}".format(", ".join(sorted(hit)), why) for why, hit in failed.items())

        # After the assignments: each course's own answer resets its missing flags.
        counts["missing"] = store.mark_missing(
            conn, [item.get("id") for item in missing if isinstance(item, dict)]
        )
        store.set_meta(conn, "last_sync", now.isoformat())
    except CanvasError as exc:
        store.finish_sync(conn, run_id, "error", [str(exc)])
        raise SyncError(str(exc), token_rejected=exc.status == 401)
    except Exception as exc:
        store.finish_sync(
            conn, run_id, "error", ["The sync stopped ({}).".format(type(exc).__name__)]
        )
        raise

    if (cfg.get("docs_dirs") or cfg.get("ingest_from")) and not skip_docs:
        report = scan_documents(conn, cfg, note)
        counts["docs"] = report["scanned"]
        # An unreadable folder means part of the library is invisible. Say so
        # instead of reporting a clean sync.
        problems.extend("Your documents: {}".format(detail) for detail in report["errors"])

    store.finish_sync(conn, run_id, "ok", problems)
    return {
        "ok": True,
        "counts": counts,
        "problems": problems,
        "finished_at": now.isoformat(),
        "rate_remaining": client.rate_remaining,
    }

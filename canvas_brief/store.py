from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY,
    name TEXT,
    course_code TEXT,
    workflow_state TEXT,
    current_score REAL,
    current_grade TEXT,
    term TEXT,
    raw_json TEXT,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS assignments (
    id TEXT PRIMARY KEY,
    course_id TEXT,
    name TEXT,
    due_at TEXT,
    points_possible REAL,
    assignment_group_id TEXT,
    html_url TEXT,
    submission_types TEXT,
    has_submitted INTEGER,
    missing INTEGER,
    graded INTEGER,
    score REAL,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_assignments_course ON assignments(course_id);
CREATE INDEX IF NOT EXISTS idx_assignments_due ON assignments(due_at);

CREATE TABLE IF NOT EXISTS planner (
    id TEXT PRIMARY KEY,
    course_id TEXT,
    plannable_type TEXT,
    plannable_id TEXT,
    title TEXT,
    due_at TEXT,
    html_url TEXT,
    raw_json TEXT,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_planner_due ON planner(due_at);

CREATE TABLE IF NOT EXISTS docs (
    path TEXT PRIMARY KEY,
    title TEXT,
    mtime REAL,
    size INTEGER,
    sha256 TEXT,
    excerpt TEXT,
    signals TEXT,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL,
    finished_at REAL,
    status TEXT,
    detail TEXT
);

-- Marked done or hidden by you in the app. Canvas is never modified.
CREATE TABLE IF NOT EXISTS user_actions (
    assignment_id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    created_at REAL NOT NULL
);

-- Suggested work sessions. Local only; never written to your real calendar.
CREATE TABLE IF NOT EXISTS work_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id TEXT,
    course TEXT,
    title TEXT,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    status TEXT DEFAULT 'suggested',
    created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_sessions_start ON work_sessions(start_at);
"""


def _quarantine(target: Path) -> bool:
    """Move a corrupt database aside so a fresh one can be created.

    The bytes are preserved (renamed, never deleted): a corrupt file is already
    unusable, but it is still the user's data and might be salvageable by hand.
    The -wal and -shm sidecars must move with it or SQLite will try to replay a
    journal that does not belong to the new file.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    salvaged = target.with_name("{}.corrupt-{}".format(target.name, stamp))
    # Two recoveries in the same second must not overwrite each other.
    counter = 1
    while salvaged.exists():
        salvaged = target.with_name("{}.corrupt-{}-{}".format(target.name, stamp, counter))
        counter += 1
    try:
        target.rename(salvaged)
    except OSError:
        return False
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(target) + suffix)
        if sidecar.exists():
            try:
                sidecar.rename(str(salvaged) + suffix)
            except OSError:
                pass
    return True


def damaged_copies(target: Path) -> List[Path]:
    """Corrupt databases moved aside earlier, oldest first."""
    return sorted(target.parent.glob(target.name + ".corrupt-*[0-9]"))


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    target = path or config.db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        # WAL lets the app read while the scheduled job writes.
        conn.execute("PRAGMA journal_mode=WAL")
        return conn
    except sqlite3.OperationalError:
        conn.close()
        raise  # locked or unreadable right now, which says nothing about the data
    except sqlite3.DatabaseError:
        # The file is not a usable database (truncated, overwritten, half a
        # write). Rather than crash every command, move it aside and start over.
        # Close only afterwards: closing makes SQLite delete the -wal file.
        moved = _quarantine(target)
        conn.close()
        if not moved:
            raise
    return connect(target)


# Bump when SCHEMA or ADDED_COLUMNS changes. Changes only ever add; older data stays readable.
SCHEMA_VERSION = 2

ADDED_COLUMNS = {
    "assignments": (
        ("excused", "INTEGER DEFAULT 0"),
        ("redo", "INTEGER DEFAULT 0"),
        ("lock_at", "TEXT DEFAULT ''"),
    ),
    "planner": (
        ("assignment_id", "TEXT DEFAULT ''"),
        ("points", "REAL"),
        ("done", "INTEGER DEFAULT 0"),
        ("checked_off", "INTEGER DEFAULT 0"),
        ("missing", "INTEGER DEFAULT 0"),
    ),
}


def init(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
        return
    conn.executescript(SCHEMA)
    for table, columns in ADDED_COLUMNS.items():
        present = {row["name"] for row in conn.execute("PRAGMA table_info({})".format(table))}
        for name, kind in columns:
            if name not in present:
                conn.execute("ALTER TABLE {} ADD COLUMN {} {}".format(table, name, kind))
    # Before version 2 the planner's state lived only in raw_json.
    replace_planner(
        conn,
        [
            json.loads(row["raw_json"])
            for row in conn.execute("SELECT raw_json FROM planner WHERE raw_json IS NOT NULL")
        ],
    )
    conn.execute("PRAGMA user_version = {}".format(SCHEMA_VERSION))
    conn.commit()


# ------------------------------------------------------------------- courses


def upsert_courses(conn: sqlite3.Connection, courses: Iterable[Dict[str, Any]]) -> int:
    rows = []
    now = time.time()
    for course in courses:
        if not isinstance(course, dict) or course.get("id") is None:
            continue
        enrollment = _current_enrollment(course)
        rows.append(
            (
                str(course.get("id")),
                course.get("name") or course.get("course_code") or "",
                course.get("course_code") or "",
                course.get("workflow_state") or "",
                _as_float(enrollment.get("computed_current_score")),
                enrollment.get("computed_current_grade") or "",
                (course.get("term") or {}).get("name", "")
                if isinstance(course.get("term"), dict)
                else "",
                now,
            )
        )
    if not rows:
        return 0
    conn.executemany(
        """
        INSERT INTO courses (id, name, course_code, workflow_state, current_score,
                             current_grade, term, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name=excluded.name,
            course_code=excluded.course_code,
            workflow_state=excluded.workflow_state,
            current_score=excluded.current_score,
            current_grade=excluded.current_grade,
            term=excluded.term,
            updated_at=excluded.updated_at
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def retire_courses(conn: sqlite3.Connection, active_ids: Iterable[Any]) -> None:
    """Courses Canvas no longer lists as active stop showing, but keep their data."""
    active = {str(item) for item in active_ids}
    gone = [
        (row["id"],) for row in conn.execute("SELECT id FROM courses") if row["id"] not in active
    ]
    with conn:
        conn.executemany("UPDATE courses SET workflow_state = 'inactive' WHERE id = ?", gone)


# --------------------------------------------------------------- assignments


def upsert_assignments(
    conn: sqlite3.Connection, course_id: Any, assignments: Iterable[Dict[str, Any]]
) -> int:
    rows = []
    now = time.time()
    for item in assignments:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        submission = item.get("submission") if isinstance(item.get("submission"), dict) else {}
        rows.append(
            (
                str(item.get("id")),
                str(course_id),
                item.get("name") or "",
                item.get("due_at") or "",
                _as_float(item.get("points_possible")),
                str(item.get("assignment_group_id") or ""),
                item.get("html_url") or "",
                json.dumps(item.get("submission_types") or []),
                1 if submission.get("submitted_at") else 0,
                1
                if submission.get("missing") or submission.get("late_policy_status") == "missing"
                else 0,
                1
                if submission.get("graded_at") or submission.get("workflow_state") == "graded"
                else 0,
                _as_float(submission.get("score")),
                1 if submission.get("excused") else 0,
                1 if submission.get("redo_request") else 0,
                item.get("lock_at") or "",
                now,
            )
        )
    with conn:
        conn.executemany(
            """
            INSERT INTO assignments (id, course_id, name, due_at, points_possible,
                                     assignment_group_id, html_url, submission_types,
                                     has_submitted, missing, graded, score,
                                     excused, redo, lock_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                course_id=excluded.course_id,
                name=excluded.name,
                due_at=excluded.due_at,
                points_possible=excluded.points_possible,
                html_url=excluded.html_url,
                submission_types=excluded.submission_types,
                has_submitted=excluded.has_submitted,
                missing=excluded.missing,
                graded=excluded.graded,
                score=excluded.score,
                excused=excluded.excused,
                redo=excluded.redo,
                lock_at=excluded.lock_at,
                updated_at=excluded.updated_at
            """,
            rows,
        )
    return len(rows)


def replace_assignments(
    conn: sqlite3.Connection, course_id: Any, assignments: List[Dict[str, Any]]
) -> int:
    """Store a course's complete list and drop what its teacher deleted or unpublished.

    Only for a list Canvas answered in full: anything not in it is removed.
    """
    count = upsert_assignments(conn, course_id, assignments)
    keep = {str(item.get("id")) for item in assignments if isinstance(item, dict)}
    gone = [
        (row["id"],)
        for row in conn.execute("SELECT id FROM assignments WHERE course_id = ?", (str(course_id),))
        if row["id"] not in keep
    ]
    with conn:
        conn.executemany("DELETE FROM assignments WHERE id = ?", gone)
    return count


# ------------------------------------------------------------------- planner


def replace_planner(conn: sqlite3.Connection, items: Iterable[Dict[str, Any]]) -> int:
    """Store the planner feed, replacing the last one: it always covers the whole window."""
    rows = []
    now = time.time()
    for item in items:
        if not isinstance(item, dict) or item.get("plannable_id") is None:
            continue
        kind = item.get("plannable_type") or ""
        if kind == "announcement":
            continue
        plannable = item.get("plannable") if isinstance(item.get("plannable"), dict) else {}
        submissions = item.get("submissions") if isinstance(item.get("submissions"), dict) else {}
        override = (
            item.get("planner_override") if isinstance(item.get("planner_override"), dict) else {}
        )
        # A graded quiz or discussion has its own id here; assignment_id is the one the rest of Canvas uses.
        assignment_id = (
            item["plannable_id"] if kind == "assignment" else plannable.get("assignment_id")
        )
        missing = bool(submissions.get("missing"))
        rows.append(
            (
                "{}:{}".format(kind or "item", item["plannable_id"]),
                str(item.get("course_id") or plannable.get("course_id") or ""),
                kind,
                str(item["plannable_id"]),
                plannable.get("title") or plannable.get("name") or "Untitled",
                item.get("plannable_date")
                or plannable.get("due_at")
                or plannable.get("todo_date")
                or "",
                item.get("html_url") or "",
                str(assignment_id or ""),
                _as_float(plannable.get("points_possible")),
                1
                if submissions.get("submitted")
                or submissions.get("excused")
                or (submissions.get("graded") and not missing)
                else 0,
                1 if override.get("marked_complete") else 0,
                1 if missing else 0,
                now,
            )
        )
    with conn:
        conn.execute("DELETE FROM planner")
        conn.executemany(
            """
            INSERT OR REPLACE INTO planner (id, course_id, plannable_type, plannable_id, title,
                                            due_at, html_url, assignment_id, points, done,
                                            checked_off, missing, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
    return len(rows)


# ---------------------------------------------------------------------- docs


def upsert_docs(conn: sqlite3.Connection, docs: Iterable[Dict[str, Any]]) -> int:
    rows = []
    now = time.time()
    for doc in docs:
        rows.append(
            (
                doc["path"],
                doc.get("title") or "",
                float(doc.get("mtime") or 0),
                int(doc.get("size") or 0),
                doc.get("sha256") or "",
                (doc.get("excerpt") or "")[:4000],
                now,
            )
        )
    if not rows:
        return 0
    conn.executemany(
        """
        INSERT INTO docs (path, title, mtime, size, sha256, excerpt, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
            title=excluded.title,
            mtime=excluded.mtime,
            size=excluded.size,
            sha256=excluded.sha256,
            -- Unchanged files come back with excerpt '' (we did not re-open them).
            -- Keep the text we already extracted; replace it only when the
            -- content actually changed.
            excerpt=CASE WHEN excluded.sha256 = docs.sha256 THEN docs.excerpt ELSE excluded.excerpt END,
            updated_at=excluded.updated_at
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def doc_index(conn: sqlite3.Connection) -> Dict[str, Dict[str, Any]]:
    """path -> {sha256, mtime, size}, so the scanner can skip unchanged files.

    Passing mtime and size lets drivescan avoid re-reading (and, on a cloud
    folder, re-downloading) files that have not moved.
    """
    return {
        row["path"]: {"sha256": row["sha256"], "mtime": row["mtime"], "size": row["size"]}
        for row in conn.execute("SELECT path, sha256, mtime, size FROM docs")
    }


def docs_version(conn: sqlite3.Connection) -> tuple:
    """Changes whenever the indexed files do."""
    return tuple(conn.execute("SELECT COUNT(*), MAX(updated_at) FROM docs").fetchone())


def _under(folder: str) -> str:
    return folder.rstrip("/") + "/"


def count_docs_under(conn: sqlite3.Connection, folder: str) -> int:
    prefix = _under(folder)
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM docs WHERE substr(path, 1, ?) = ?", (len(prefix), prefix)
        ).fetchone()[0]
    )


def forget_docs_under(conn: sqlite3.Connection, folder: str, keep: Iterable[str] = ()) -> None:
    """Drop a folder's files from the index, except those in a folder still being read."""
    prefix = _under(folder)
    kept = tuple(_under(item) for item in keep)
    gone = [
        (row["path"],)
        for row in conn.execute("SELECT path FROM docs")
        if row["path"].startswith(prefix) and not row["path"].startswith(kept)
    ]
    with conn:
        conn.executemany("DELETE FROM docs WHERE path = ?", gone)


def count_google_docs(conn: sqlite3.Connection) -> int:
    """How many Google documents are indexed as links (path scheme gdrive://)."""
    row = conn.execute("SELECT COUNT(*) FROM docs WHERE path LIKE 'gdrive://%'").fetchone()
    return int(row[0]) if row else 0


def replace_drive_links(conn: sqlite3.Connection, links: List[Dict[str, Any]]) -> None:
    """Index these Google files and forget the ones that are gone from Drive."""
    upsert_docs(conn, links)
    keep = {link["path"] for link in links}
    gone = [
        (row["path"],)
        for row in conn.execute("SELECT path FROM docs WHERE path LIKE 'gdrive://%'")
        if row["path"] not in keep
    ]
    with conn:
        conn.executemany("DELETE FROM docs WHERE path = ?", gone)


def prune_docs(
    conn: sqlite3.Connection,
    keep_paths: Any,
    scope_prefixes: Optional[Any] = None,
) -> List[str]:
    """Drop rows for files that no longer exist in the scanned folders.

    Without this, deleting or renaming a file on disk would leave a stale row
    behind forever, and the "changed" detection below would report a phantom
    change on the next run.

    Two safety rules:

    * Rows with a URL-style scheme (gdrive://...) are links to Google documents,
      not local files. They are never in a folder scan's results, so they are
      excluded here or every rescan would delete them.
    * When `scope_prefixes` is given, only rows under those folders are
      considered. A folder that could not be read this time is simply left
      alone, instead of being treated as emptied.
    """
    keep = set(keep_paths)
    # An empty list means "nothing was fully scanned" and must prune nothing.
    # Only None means "no scoping requested".
    prefixes = tuple(scope_prefixes) if scope_prefixes is not None else None
    gone = []
    for row in conn.execute("SELECT path FROM docs"):
        path = row["path"]
        if path in keep or "://" in path:
            continue
        if prefixes is not None and not path.startswith(prefixes):
            continue
        gone.append(path)
    if gone:
        conn.executemany("DELETE FROM docs WHERE path = ?", [(path,) for path in gone])
        conn.commit()
    return gone


# ---------------------------------------------------------------------- meta


def set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, ValueError):
        return default


# ----------------------------------------------------------------- sync runs


def start_sync(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        "INSERT INTO sync_runs (started_at, status) VALUES (?, ?)", (time.time(), "running")
    )
    conn.commit()
    return int(cursor.lastrowid)


def finish_sync(conn: sqlite3.Connection, run_id: int, status: str, problems: List[str]) -> None:
    with conn:
        conn.execute(
            "UPDATE sync_runs SET finished_at = ?, status = ?, detail = ? WHERE id = ?",
            (time.time(), status, json.dumps(problems[:20]), run_id),
        )
        conn.execute("DELETE FROM sync_runs WHERE id <= ?", (run_id - 50,))


def last_sync_problems(conn: sqlite3.Connection) -> List[str]:
    """What went wrong the last time, including in the scheduled job nobody watched."""
    row = conn.execute(
        "SELECT detail FROM sync_runs WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()
    try:
        found = json.loads(row["detail"]) if row else []
    except (TypeError, ValueError):
        return []  # written by an older version
    return [str(item) for item in found] if isinstance(found, list) else []


# ------------------------------------------------------------- query helpers


# Finished as far as Canvas is concerned. A zero that Canvas filled in for work
# never handed in is not finished, and neither is work handed back to redo.
DONE_SQL = (
    "(a.excused = 1 OR (coalesce(a.redo, 0) = 0 AND coalesce(a.missing, 0) = 0"
    " AND (a.has_submitted = 1 OR a.graded = 1 OR a.score IS NOT NULL)))"
)


def open_assignments(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Unfinished assignments of current courses, undated ones included."""
    return [
        dict(row)
        for row in conn.execute(
            """
            SELECT a.id, a.course_id, a.name AS title, a.due_at, a.points_possible AS points,
                   a.html_url, a.missing, a.redo, a.lock_at, a.submission_types,
                   EXISTS (SELECT 1 FROM planner p
                           WHERE p.assignment_id = a.id AND p.checked_off = 1) AS checked_off
            FROM assignments a
            LEFT JOIN courses c ON c.id = a.course_id
            WHERE coalesce(c.workflow_state, '') != 'inactive' AND NOT {}
            """.format(DONE_SQL)
        )
    ]


def open_planner(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Unfinished planner entries that are not already in the assignments table."""
    return [
        dict(row)
        for row in conn.execute(
            """
            SELECT p.id, p.course_id, p.plannable_type, p.title, p.due_at, p.points,
                   p.html_url, p.missing, p.checked_off
            FROM planner p
            LEFT JOIN courses c ON c.id = p.course_id
            WHERE p.done = 0 AND coalesce(c.workflow_state, '') != 'inactive'
              AND NOT EXISTS (SELECT 1 FROM assignments a WHERE a.id = p.assignment_id)
            """
        )
    ]


def mark_missing(conn: sqlite3.Connection, ids: Iterable[Any]) -> int:
    """Flag assignments that Canvas' missing_submissions endpoint reports."""
    clean = [(str(item),) for item in ids if item not in (None, "")]
    with conn:
        conn.executemany("UPDATE assignments SET missing = 1 WHERE id = ?", clean)
    return len(clean)


def course_rows(conn: sqlite3.Connection) -> List[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM courses WHERE coalesce(workflow_state, '') != 'inactive' ORDER BY name"
        )
    )


def doc_search_rows(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Everything the matcher needs, in one read.

    The excerpt is trimmed: matches are decided by the first few thousand
    characters anyway, and this keeps a 900-file library at a couple of
    megabytes in memory instead of tens.
    """
    rows = conn.execute(
        "SELECT path, title, substr(coalesce(excerpt, ''), 1, 4000) AS excerpt, mtime FROM docs"
    )
    return [dict(row) for row in rows]


def doc_by_path(conn: sqlite3.Connection, path: str) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT path, title FROM docs WHERE path = ?", (path,)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------- internals


def _current_enrollment(course: Dict[str, Any]) -> Dict[str, Any]:
    """The student enrolment: someone who also helps teach has others, without a grade."""
    found = [e for e in course.get("enrollments") or [] if isinstance(e, dict)]
    students = [e for e in found if e.get("type") in ("student", "StudentEnrollment")]
    return (students or found or [{}])[0]


# ------------------------------------------------------------- user actions


def get_actions(conn: sqlite3.Connection) -> Dict[str, str]:
    """Map assignment id -> 'done' | 'hidden'."""
    return {
        str(row["assignment_id"]): str(row["action"])
        for row in conn.execute("SELECT assignment_id, action FROM user_actions")
    }


def set_action(conn: sqlite3.Connection, assignment_id: Any, action: str) -> None:
    if action not in ("done", "hidden"):
        raise ValueError("action must be 'done' or 'hidden'")
    conn.execute(
        """
        INSERT INTO user_actions (assignment_id, action, created_at)
        VALUES (?, ?, ?)
        ON CONFLICT(assignment_id) DO UPDATE SET action=excluded.action, created_at=excluded.created_at
        """,
        (str(assignment_id), action, time.time()),
    )
    conn.commit()


def clear_action(conn: sqlite3.Connection, assignment_id: Any) -> None:
    conn.execute("DELETE FROM user_actions WHERE assignment_id = ?", (str(assignment_id),))
    conn.commit()


# ------------------------------------------------------------ work sessions


def list_sessions(
    conn: sqlite3.Connection, include_dismissed: bool = False
) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM work_sessions"
    if not include_dismissed:
        sql += " WHERE status != 'dismissed'"
    sql += " ORDER BY start_at ASC"
    return [dict(row) for row in conn.execute(sql)]


def add_session(
    conn: sqlite3.Connection,
    assignment_id: Any,
    course: str,
    title: str,
    start_at: str,
    end_at: str,
    status: str = "suggested",
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO work_sessions (assignment_id, course, title, start_at, end_at, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (str(assignment_id), course, title, start_at, end_at, status, time.time()),
    )
    conn.commit()
    return int(cursor.lastrowid)


def update_session(conn: sqlite3.Connection, session_id: int, start_at: str, end_at: str) -> None:
    conn.execute(
        "UPDATE work_sessions SET start_at = ?, end_at = ?, status = 'moved' WHERE id = ?",
        (start_at, end_at, session_id),
    )
    conn.commit()


def set_session_status(conn: sqlite3.Connection, session_id: int, status: str) -> None:
    conn.execute("UPDATE work_sessions SET status = ? WHERE id = ?", (status, session_id))
    conn.commit()


# ------------------------------------------------------------ data inventory


def grade_estimates(conn: sqlite3.Connection) -> Dict[str, Dict[str, Any]]:
    """Course percentage computed from graded work.

    Some teachers never publish a running course total (Canvas returns
    current_score = null). The individual scores are still there, so a
    points-earned / points-possible figure can be derived. It is an estimate:
    it ignores assignment-group weighting and drops ungraded work.
    """
    estimates: Dict[str, Dict[str, Any]] = {}
    for row in conn.execute(
        """
        SELECT course_id,
               SUM(score) AS earned,
               SUM(points_possible) AS possible,
               COUNT(*) AS graded
        FROM assignments
        WHERE score IS NOT NULL AND points_possible > 0 AND coalesce(excused, 0) = 0
        GROUP BY course_id
        """
    ):
        possible = float(row["possible"] or 0)
        if possible <= 0:
            continue
        earned = float(row["earned"] or 0)
        estimates[str(row["course_id"])] = {
            "earned": round(earned, 2),
            "possible": round(possible, 2),
            "percent": round(100.0 * earned / possible, 1),
            "graded": int(row["graded"] or 0),
        }
    return estimates


CANVAS_TABLES = ("assignments", "planner", "courses", "sync_runs")
OWN_TABLES = ("docs", "meta", "user_actions", "work_sessions")


def clear_synced_data(conn: sqlite3.Connection) -> None:
    """Drop everything pulled from Canvas. What you marked or planned yourself stays."""
    with conn:
        for table in CANVAS_TABLES:
            conn.execute("DELETE FROM " + table)
        conn.execute("DELETE FROM meta WHERE key = 'last_sync'")


def clear_all(conn: sqlite3.Connection) -> None:
    """Empty every table and shrink the file.

    Emptied, not unlinked: this connection, the scheduled job and SQLite's -wal
    file all still refer to the database while it is open.
    """
    with conn:
        for table in CANVAS_TABLES + OWN_TABLES:
            conn.execute("DELETE FROM " + table)
    conn.execute("VACUUM")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

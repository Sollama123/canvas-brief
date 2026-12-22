"""View models and actions for the desktop app.

Plain functions on top of the store, the briefing and the sync. The app's bridge
calls them directly and gets JSON-able dicts back. Times leave here as ISO
strings; the window formats them the way the Mac is set up.
"""

from __future__ import annotations

import shutil
import subprocess
import webbrowser
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from . import briefing, config, docmatch, ingest, native, schedule, store, syncer
from .canvas import Canvas, CanvasError
from .priority import parse_when

SESSION_MINUTES = 45
# shortcut: fixed after-school hours, make them a setting if people ask for other ones
SESSION_HOURS = (16, 17, 18, 19, 20)
MAX_SUGGESTED_TASKS = 8
MAX_SESSIONS_PER_DAY = 2

Result = Dict[str, Any]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _local_date(value: Any) -> str:
    moment = parse_when(value)
    return moment.astimezone().date().isoformat() if moment else ""


# ----------------------------------------------------------------------- files

_library_cache: Tuple[Any, Optional[docmatch.Library]] = (None, None)


def _library(conn: Any) -> docmatch.Library:
    """The word index over the user's files, rebuilt only when the files changed."""
    global _library_cache
    stamp = (str(config.db_path()),) + store.docs_version(conn)
    key, library = _library_cache
    if library is None or key != stamp:
        library = docmatch.Library(store.doc_search_rows(conn))
        _library_cache = (stamp, library)
    return library


def attach_files(conn: Any, items: List[Dict[str, Any]]) -> None:
    """Put the student's own files on the work they plausibly belong to."""
    library = _library(conn)
    for item in items:
        item["files"] = docmatch.match(library, item["title"], item["course"], limit=3)


def reveal_doc(conn: Any, path: str) -> Result:
    """Show a file in Finder, or open a Google document in the browser.

    Only paths we indexed are ever touched. A ``gdrive://`` entry has no local
    file: the document lives in Drive, where the student is already signed in.
    """
    if native.is_native_path(path):
        url = native.url_for(path)
        if not url:
            return {"ok": False, "error": "That kind of Google file has no page to open."}
        webbrowser.open(url)
        return {"ok": True}
    if not store.doc_by_path(conn, path):
        return {"ok": False, "error": "That file is not in the index any more."}
    if not Path(path).exists():
        return {"ok": False, "error": "That file has moved or been deleted since the last scan."}
    subprocess.run(["open", "-R", path], check=False)
    return {"ok": True}


# --------------------------------------------------------------------- screens


def today(conn: Any, cfg: Dict[str, Any]) -> Result:
    """The first screen: what is due, what matters, what to do next."""
    data = briefing.assemble(conn, cfg)
    groups = data["groups"]
    due_soon = [item for name in briefing.DUE_SOON for item in groups[name]]
    attach_files(conn, due_soon + [data["focus"]] if data["focus"] else due_soon)
    synced_at = store.get_meta(conn, "last_sync")
    return {
        # The Keychain is only asked before the first sync; it costs a process.
        "connected": bool(cfg.get("canvas_base_url")) and bool(synced_at or config.get_token()),
        "canvas_url": cfg.get("canvas_base_url") or "",
        "synced_at": synced_at,
        "problems": store.last_sync_problems(conn),
        "token_days_left": config.token_days_left(cfg),
        "headline": data["headline"],
        "detail": data["detail"],
        "focus": data["focus"],
        "groups": groups,
    }


def week(conn: Any, cfg: Dict[str, Any], start: Optional[str] = None) -> Result:
    """Monday to Sunday: deadlines and suggested work sessions."""
    current = _now().astimezone().date()
    try:
        first = datetime.fromisoformat(start).date() if start else current
    except ValueError:
        first = current
    first -= timedelta(days=first.weekday())

    groups = briefing.assemble(conn, cfg)["groups"]
    sessions = _live_sessions(conn, groups)
    items = [item for name in briefing.GROUPS if name != "away" for item in groups[name]]
    days = []
    for offset in range(7):
        day = (first + timedelta(days=offset)).isoformat()
        days.append(
            {
                "date": day,
                "is_today": day == current.isoformat(),
                "items": sorted(
                    (item for item in items if item["date"] == day), key=lambda item: item["due"]
                ),
                "sessions": [s for s in sessions if _local_date(s["start_at"]) == day],
            }
        )
    return {
        "start": first.isoformat(),
        "prev": (first - timedelta(days=7)).isoformat(),
        "next": (first + timedelta(days=7)).isoformat(),
        "days": days,
        "session_count": len(sessions),
    }


def courses(conn: Any, cfg: Dict[str, Any]) -> Result:
    """Every current course with its grade and the open work in it."""
    data = briefing.assemble(conn, cfg)
    rows = []
    for course in data["courses"]:
        work = [
            item
            for name in briefing.DUE_SOON + ("later", "check", "undated")
            for item in data["groups"][name]
            if item["course_id"] == course["id"]
        ]
        rows.append(
            {
                **course,
                "items": work,
                "late": sum(item["group"] == "late" for item in work),
                "open": sum(item["group"] in briefing.DUE_SOON + ("later",) for item in work),
            }
        )
    return {"courses": rows}


def search(conn: Any, cfg: Dict[str, Any], query: str) -> Result:
    """Open work and the user's own files, from one search box."""
    words = (query or "").lower().split()
    groups = briefing.assemble(conn, cfg)["groups"]
    work = [
        item
        for name in briefing.GROUPS
        for item in groups[name]
        if words
        and all(word in "{} {}".format(item["title"], item["course"]).lower() for word in words)
    ]
    library = _library(conn)
    return {
        "work": work[:25],
        "files": docmatch.search(library, query or ""),
        "indexed": len(library.docs),
    }


# -------------------------------------------------------------------- sessions


def _live_sessions(conn: Any, groups: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Sessions still worth showing: not over, and for work that is still open."""
    still_open = {item["id"] for name in briefing.GROUPS if name != "away" for item in groups[name]}
    now = _now()
    return [
        session
        for session in store.list_sessions(conn)
        if str(session["assignment_id"]) in still_open
        and (parse_when(session["end_at"]) or now) > now
    ]


def suggest_sessions(conn: Any, cfg: Dict[str, Any]) -> Result:
    """Propose work sessions for late work and before each deadline. Local only."""
    now = _now()
    groups = briefing.assemble(conn, cfg)["groups"]
    planned = [
        (session, parse_when(session["start_at"]), parse_when(session["end_at"]))
        for session in store.list_sessions(conn, include_dismissed=True)
    ]
    # A suggestion that was dismissed should not come straight back.
    covered = {str(session["assignment_id"]) for session, _, end in planned if end and end > now}
    occupied = [
        (start, end)
        for session, start, end in planned
        if start and end and session["status"] != "dismissed"
    ]

    created = 0
    candidates = [
        item
        for name in briefing.DUE_SOON + ("later",)
        for item in groups[name]
        if item["kind"] not in ("event", "note") and item["hours"] <= 10 * 24
    ]
    candidates.sort(key=lambda item: -item["score"])
    for item in candidates[:MAX_SUGGESTED_TASKS]:
        if item["id"] in covered:
            continue
        hours = item["hours"] if item["hours"] > 0 else 72
        count = 1 if item["hours"] <= 24 else 2 if hours <= 72 else 3
        for start, end in _plan_slots(now + timedelta(hours=hours), now, count, occupied):
            store.add_session(
                conn, item["id"], item["course"], item["title"], start.isoformat(), end.isoformat()
            )
            occupied.append((start, end))
            created += 1
    return {"ok": True, "created": created}


def _plan_slots(
    deadline: datetime, now: datetime, count: int, occupied: List[Tuple[datetime, datetime]]
) -> List[Tuple[datetime, datetime]]:
    """Up to `count` free after-school slots before the deadline, one per day."""
    slots: List[Tuple[datetime, datetime]] = []
    day = now.astimezone().date()
    while len(slots) < count and day <= deadline.astimezone().date():
        full = sum(s.astimezone().date() == day for s, _ in occupied) >= MAX_SESSIONS_PER_DAY
        for hour in () if full else SESSION_HOURS:
            # Resolved per day, so 4 pm stays 4 pm across a clock change.
            start = datetime.combine(day, time(hour)).astimezone()
            end = start + timedelta(minutes=SESSION_MINUTES)
            if start < now + timedelta(minutes=30) or end > deadline:
                continue
            if any(start < taken_end and taken_start < end for taken_start, taken_end in occupied):
                continue
            slots.append((start, end))
            break
        day += timedelta(days=1)
    return slots


def move_session(conn: Any, session_id: int, new_start: str) -> Result:
    """``new_start`` is local wall-clock time, as the week grid shows it."""
    try:
        start = datetime.fromisoformat(str(new_start).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return {"ok": False, "error": "That is not a time."}
    end = start + timedelta(minutes=SESSION_MINUTES)
    store.update_session(conn, int(session_id), start.isoformat(), end.isoformat())
    return {"ok": True}


def dismiss_session(conn: Any, session_id: int) -> Result:
    store.set_session_status(conn, int(session_id), "dismissed")
    return {"ok": True}


def restore_session(conn: Any, session_id: int) -> Result:
    store.set_session_status(conn, int(session_id), "suggested")
    return {"ok": True}


def export_sessions(conn: Any, cfg: Dict[str, Any], open_file: bool = False) -> Result:
    """Write the sessions to an .ics file.

    Nothing reaches a calendar without the student's own confirmation: opening
    the file makes Calendar ask first.
    """
    from . import ics

    sessions = _live_sessions(conn, briefing.assemble(conn, cfg)["groups"])
    if not sessions:
        return {"ok": False, "error": "No work sessions to export yet. Suggest some first."}
    target = sessions_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(ics.build(sessions), encoding="utf-8")
    if open_file:
        subprocess.run(["open", str(target)], check=False)
    return {"ok": True, "path": str(target), "count": len(sessions)}


def sessions_path() -> Path:
    return config.home() / "Canvas-Brief-sessions.ics"


# --------------------------------------------------------------------- actions


def set_action(conn: Any, item_id: str, action: str) -> Result:
    """Mark work done or hidden here, or bring it back. Canvas is never changed."""
    if action == "clear":
        store.clear_action(conn, item_id)
    else:
        store.set_action(conn, item_id, action)
    return {"ok": True}


def refresh(conn: Any, cfg: Dict[str, Any], progress: Any = None) -> Result:
    copied = copy_from_cloud(cfg)
    result = syncer.run(conn, cfg, progress=progress)
    result["problems"] += copied["problems"]
    return result


def connect(conn: Any, cfg: Dict[str, Any], url: str, token: str, expires: str = "") -> Result:
    """Check the address and token with Canvas, and only then save them."""
    base = config.normalize_base_url(url)
    if not base:
        return {
            "ok": False,
            "field": "url",
            "error": "Enter your school's Canvas address, for example school.instructure.com.",
        }
    token = (token or "").strip()
    problem = config.token_problem(token)
    if problem:
        return {"ok": False, "field": "token", "error": problem}
    try:
        user = Canvas(base, token).self_user()
    except CanvasError as exc:
        return {"ok": False, "field": "token" if exc.status == 401 else "url", "error": str(exc)}
    try:
        config.save_token(token)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {
            "ok": False,
            "field": "token",
            "error": "The Keychain did not accept the token. Unlock it and try again.",
        }
    cfg["token_expires_on"] = expires or None
    set_address(conn, cfg, base)
    return {"ok": True, "name": user.get("short_name") or user.get("name") or ""}


def set_address(conn: Any, cfg: Dict[str, Any], base: str) -> None:
    if cfg.get("canvas_base_url") not in ("", None, base):
        # Another school numbers its courses from 1 too; never mix the two.
        store.clear_synced_data(conn)
    cfg["canvas_base_url"] = base
    config.save(cfg)


# ------------------------------------------------------------------- documents


def copy_from_cloud(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Copy new files from the configured cloud folder into the local one.

    Only the app can do this: macOS keeps background jobs out of
    ~/Library/CloudStorage, so the scheduled job works from the local copy.
    """
    sources = [str(s) for s in cfg.get("ingest_from") or []]
    dest = cfg.get("ingest_to")
    if not sources or not dest:
        return {"copied": 0, "problems": []}
    problems = [
        "{} is not available right now.".format(Path(s).name)
        for s in sources
        if not Path(s).is_dir()
    ]
    try:
        result = ingest.copy_documents(sources, str(dest), max_files=int(cfg["ingest_max_files"]))
    except OSError as exc:
        return {"copied": 0, "problems": problems + ["Could not copy files: {}".format(exc)]}
    if result["failed"]:
        problems.append("{} files could not be copied.".format(len(result["failed"])))
    return {"copied": result["copied"], "problems": problems}


def rescan_docs(conn: Any, cfg: Dict[str, Any]) -> Result:
    """Look through the folders again. Canvas is not contacted."""
    if not (cfg.get("docs_dirs") or cfg.get("ingest_from")):
        return {"ok": False, "error": "No document folders configured yet."}
    copied = copy_from_cloud(cfg)
    report = syncer.scan_documents(conn, cfg)
    return {
        "ok": True,
        "scanned": report["scanned"],
        "links": report["links"],
        "new": len(report["new"]),
        "changed": len(report["changed"]),
        "removed": len(report["removed"]),
        "copied": copied["copied"],
        "problems": copied["problems"] + report["errors"],
    }


# -------------------------------------------------------------------- settings


def settings(conn: Any, cfg: Dict[str, Any]) -> Result:
    folders = [
        {
            "path": str(folder),
            "exists": Path(folder).is_dir(),
            "count": store.count_docs_under(conn, str(folder)),
        }
        for folder in cfg.get("docs_dirs") or []
    ]
    damaged = store.damaged_copies(config.db_path())
    return {
        "canvas_url": cfg.get("canvas_base_url") or "",
        "token_present": bool(config.get_token()),
        "token_expires_on": cfg.get("token_expires_on"),
        "token_days_left": config.token_days_left(cfg),
        "folders": folders,
        "drive_links": store.count_google_docs(conn),
        "copies_from": [str(s) for s in cfg.get("ingest_from") or []],
        "copies_to": cfg.get("ingest_to") or "",
        "schedule_on": schedule.installed(cfg),
        "schedule_hour": int(cfg.get("schedule_hour", 7)),
        "schedule_minute": int(cfg.get("schedule_minute", 30)),
        "notify": bool(cfg.get("notify", True)),
        "home": str(config.home()),
        "recovered": str(damaged[-1]) if damaged else "",
    }


def add_folder(cfg: Dict[str, Any], path: str) -> Result:
    folder = Path(path).expanduser()
    if not folder.is_dir():
        return {"ok": False, "error": "That folder does not exist."}
    if str(folder) not in cfg["docs_dirs"]:
        cfg["docs_dirs"] = cfg["docs_dirs"] + [str(folder)]
        config.save(cfg)
    return {"ok": True}


def remove_folder(conn: Any, cfg: Dict[str, Any], path: str) -> Result:
    """Stop reading a folder and forget what was indexed from it. The files stay."""
    cfg["docs_dirs"] = [folder for folder in cfg["docs_dirs"] if folder != path]
    config.save(cfg)
    store.forget_docs_under(conn, path, keep=cfg["docs_dirs"])
    return {"ok": True}


def set_notify(cfg: Dict[str, Any], on: bool) -> Result:
    cfg["notify"] = bool(on)
    config.save(cfg)
    return {"ok": True}


def set_schedule(cfg: Dict[str, Any], on: bool, hour: int = 7, minute: int = 30) -> Result:
    """Turn the daily background sync on or off."""
    if not on:
        schedule.remove(cfg)
        return {"ok": True}
    cfg["schedule_hour"] = max(0, min(23, int(hour)))
    cfg["schedule_minute"] = max(0, min(59, int(minute)))
    config.save(cfg)
    try:
        schedule.install(cfg)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True}


def forget_token() -> Result:
    config.delete_token()
    return {"ok": True}


def delete_data(conn: Any, cfg: Dict[str, Any], scope: str = "synced") -> Result:
    """Erase what this app stored on the Mac. The Keychain token is separate."""
    config.brief_path().unlink(missing_ok=True)
    if scope != "all":
        store.clear_synced_data(conn)
        return {"ok": True}
    schedule.remove(cfg)
    store.clear_all(conn)
    config.config_path().unlink(missing_ok=True)
    sessions_path().unlink(missing_ok=True)
    for damaged in config.home().glob("canvas.db.corrupt-*"):
        damaged.unlink()
    shutil.rmtree(config.home() / "logs", ignore_errors=True)
    return {"ok": True}


# ----------------------------------------------------------------------- links


def allowed_url(url: str, cfg: Dict[str, Any]) -> bool:
    """Only open links that belong to this Canvas instance.

    Item links come from Canvas data, which teachers and other students can
    write to, so a click here must not be able to open just anything.
    """
    try:
        parts = urlsplit(url)
        base = urlsplit(cfg.get("canvas_base_url") or "")
        host = parts.hostname or ""
        if parts.username or parts.password:
            return False
    except ValueError:
        return False
    if base.hostname and (parts.scheme, host) == (base.scheme, base.hostname):
        return True
    return parts.scheme == "https" and host.endswith(".instructure.com")


def open_url(url: str, cfg: Dict[str, Any]) -> Result:
    if not allowed_url(url, cfg):
        return {
            "ok": False,
            "error": "That link does not lead to your Canvas, so it was not opened.",
        }
    webbrowser.open(url)
    return {"ok": True}


def open_token_page(address: str) -> Result:
    """The page in Canvas where a student makes a token, at the address they typed."""
    base = config.normalize_base_url(address)
    if not base:
        return {"ok": False, "error": "Enter your school's Canvas address first."}
    webbrowser.open(base + "/profile/settings")
    return {"ok": True}

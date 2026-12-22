from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from . import __version__, briefing, config, render, schedule, store, syncer, views
from .canvas import Canvas, CanvasError
from .priority import span


@contextmanager
def _database() -> Iterator[Any]:
    conn = store.connect()
    try:
        store.init(conn)
        yield conn
    finally:
        conn.close()


# --------------------------------------------------------------------- doctor


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = config.load()
    ok = True

    def line(label: str, text: Any) -> None:
        print("{:<14}{}".format(label, text))

    line("version", "{} (Python {})".format(__version__, sys.version.split()[0]))
    line("data", config.home())

    base_url = cfg.get("canvas_base_url") or ""
    line("Canvas", base_url or "MISSING  run: canvas-brief config --base-url <address>")
    token = config.get_token()
    source = "environment" if os.environ.get("CANVAS_TOKEN") else "Keychain"
    line(
        "token",
        "found ({})".format(source) if token else "MISSING  add it in the app, or see the README",
    )
    ok = bool(base_url and token)
    left = config.token_days_left(cfg)
    if left is not None:
        line("", "expires in {} days".format(left) if left >= 0 else "has EXPIRED")

    with _database() as conn:
        for folder in cfg.get("docs_dirs") or []:
            found = Path(folder).is_dir()
            line(
                "folder",
                "{} ({})".format(
                    folder,
                    "{} files indexed".format(store.count_docs_under(conn, folder))
                    if found
                    else "NOT FOUND",
                ),
            )
            ok = ok and found
    line("daily sync", "on" if schedule.installed(cfg) else "off")

    if base_url and token:
        try:
            client = Canvas(base_url, token)
            line("signed in as", client.self_user().get("name"))
            line("courses", len(client.courses()))
        except CanvasError as exc:
            line("Canvas check", "FAILED: {}".format(exc))
            ok = False

    print("\n" + ("Ready." if ok else "Needs attention."))
    return 0 if ok else 1


# --------------------------------------------------------------- sync and brief


def cmd_sync(args: argparse.Namespace) -> int:
    try:
        with _database() as conn:
            result = syncer.run(
                conn,
                config.load(),
                verbose=getattr(args, "verbose", False),
                skip_docs=getattr(args, "skip_docs", False),
                progress=print,
            )
    except syncer.SyncError as exc:
        print("Sync failed: {}".format(exc), file=sys.stderr)
        return 2 if exc.token_rejected else 1
    for problem in result["problems"]:
        print("warning: {}".format(problem))
    print("done {}".format(json.dumps(result["counts"], sort_keys=True)))
    return 0


def _write_brief(conn: Any, cfg: Dict[str, Any], output: Optional[str] = None) -> Path:
    warnings: List[str] = list(store.last_sync_problems(conn))
    left = config.token_days_left(cfg)
    if left is not None and left <= 7:
        warnings.append(
            "Your Canvas token runs out {}. Make a new one in Canvas.".format(
                "in {} days".format(left)
                if left > 0
                else "today"
                if left == 0
                else "soon or already has"
            )
        )
    last_sync = store.get_meta(conn, "last_sync")
    if not last_sync:
        warnings.append("Nothing synced yet. Run: canvas-brief sync")
    target = Path(output) if output else config.brief_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render.build(briefing.assemble(conn, cfg), last_sync=last_sync, warnings=warnings),
        encoding="utf-8",
    )
    return target


def cmd_brief(args: argparse.Namespace) -> int:
    with _database() as conn:
        target = _write_brief(conn, config.load(), args.output)
    print("brief written to {}".format(target))
    if args.open:
        webbrowser.open(target.resolve().as_uri())
    return 0


def _summarize(data: Dict[str, Any]) -> str:
    """One short line for a notification: the one next thing, then the counts."""
    focus = data["focus"]
    if not focus:
        return data["headline"]
    hours = focus["hours"]
    when = "{} late".format(span(-hours)) if hours < 0 else "due in {}".format(span(hours))
    text = "{} ({}).".format(focus["title"], when)
    counts = [
        "{} {}".format(len(data["groups"][name]), label)
        for name, label in (("late", "late"), ("today", "due today"))
        if data["groups"][name]
    ]
    return "{} {}".format(text, ", ".join(counts)).strip()


def _notify(title: str, message: str) -> None:
    """A local macOS notification. The text is passed as data, never as script."""
    script = (
        "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"
    )
    try:
        subprocess.run(
            ["osascript", "-e", script, "--", title, message], capture_output=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        pass


def cmd_daily(args: argparse.Namespace) -> int:
    """Sync, write the page, notify. This is what the scheduled job runs."""
    code = cmd_sync(args)
    cfg = config.load()
    notify = cfg.get("notify", True)
    if code == 2 and notify:
        # Without this a token that ran out would just look like a quiet week.
        _notify(
            "Canvas Brief needs a new token",
            "Canvas no longer accepts the saved one. Open the app to replace it.",
        )
    if code != 0:
        return code
    with _database() as conn:
        _write_brief(conn, cfg)
        if notify:
            _notify("Today's school work", _summarize(briefing.assemble(conn, cfg)))
    return 0


# ------------------------------------------------------------------- documents


def cmd_ingest(args: argparse.Namespace) -> int:
    """Copy documents from a synced cloud folder into a local one.

    The destination should be somewhere macOS does not protect (a folder
    directly in your home folder), so the scheduled job can read it.
    """
    from . import ingest

    cfg = config.load()
    sources = args.source or cfg.get("ingest_from") or []
    if not sources:
        print("Nothing to copy. Pass --source /path/to/folder.")
        return 1
    dest = args.dest or cfg.get("ingest_to") or str(Path.home() / "School")
    result = ingest.copy_documents(
        sources, dest, progress=print, max_files=int(cfg["ingest_max_files"])
    )
    for message in result["failed"][:10]:
        print("  ! {}".format(message))
    return 0 if args.no_scan else cmd_rescan(args)


def cmd_rescan(args: argparse.Namespace) -> int:
    """Look through the document folders again. Does not contact Canvas."""
    with _database() as conn:
        report = syncer.scan_documents(conn, config.load(), note=print if args.verbose else None)
    print(
        "{} files | {} Google documents | new {} | changed {} | removed {}".format(
            report["scanned"],
            report["links"],
            len(report["new"]),
            len(report["changed"]),
            len(report["removed"]),
        )
    )
    if report["cloud_only"]:
        print("{} files are in the cloud but not on this Mac".format(len(report["cloud_only"])))
    for message in report["errors"][:5]:
        print("could not read {}; what was indexed there is kept".format(message))
    return 1 if report["errors"] else 0


def cmd_find(args: argparse.Namespace) -> int:
    """Search your indexed documents. Works offline."""
    with _database() as conn:
        found = views.search(conn, config.load(), args.query)
    results = found["files"][: args.limit]
    if not results:
        print("no file matches '{}' ({} indexed)".format(args.query, found["indexed"]))
        return 1
    for hit in results:
        print("{:<7}{}".format(hit["kind"], hit["title"]))
        print("       {}".format((hit["folder"] or "Google Drive").replace(str(Path.home()), "~")))
        if args.text and hit["snippet"]:
            print("       {}".format(hit["snippet"]))
    return 0


# -------------------------------------------------------- calendar and schedule


def cmd_export_ics(args: argparse.Namespace) -> int:
    """Write the suggested work sessions to an .ics file. No calendar is touched."""
    with _database() as conn:
        result = views.export_sessions(conn, config.load(), open_file=args.open)
    if not result["ok"]:
        print(result["error"])
        return 1
    print("wrote {} sessions to {}".format(result["count"], result["path"]))
    return 0


def cmd_schedule(args: argparse.Namespace) -> int:
    cfg = config.load()
    if args.remove:
        for path in schedule.remove(cfg):
            print("removed {}".format(path))
        return 0
    for key, value in (
        ("schedule_hour", args.hour),
        ("schedule_minute", args.minute),
        ("docs_rescan_minutes", args.docs_every),
    ):
        if value is not None:
            cfg[key] = value
    if not (0 <= cfg["schedule_hour"] <= 23 and 0 <= cfg["schedule_minute"] <= 59):
        print("The time must be between 0:00 and 23:59.", file=sys.stderr)
        return 1
    config.save(cfg)
    try:
        path = schedule.install(cfg)
    except (OSError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(
        "syncs daily at {:02d}:{:02d} ({})".format(
            cfg["schedule_hour"], cfg["schedule_minute"], path
        )
    )
    return 0


# --------------------------------------------------------------------- config


def cmd_config(args: argparse.Namespace) -> int:
    cfg = config.load()
    if args.base_url:
        base = config.normalize_base_url(args.base_url)
        if not base:
            print("That is not a Canvas address. Example: school.instructure.com", file=sys.stderr)
            return 1
        with _database() as conn:
            views.set_address(conn, cfg, base)
    if args.token:
        try:
            config.save_token(getpass.getpass("Canvas token (not shown): ").strip())
        except (OSError, ValueError) as exc:
            print(exc, file=sys.stderr)
            return 1
        cfg["token_expires_on"] = None
        config.save(cfg)
    if args.clear_docs:
        cfg["docs_dirs"] = []
    for folder in args.docs_dir or []:
        path = Path(folder).expanduser().resolve()
        if not path.is_dir():
            print("No such folder: {}".format(path), file=sys.stderr)
            return 1
        if str(path) not in cfg["docs_dirs"]:
            cfg["docs_dirs"] = cfg["docs_dirs"] + [str(path)]
    if args.docs_dir or args.clear_docs:
        config.save(cfg)
    print(json.dumps({k: v for k, v in cfg.items() if not k.startswith("_")}, indent=2))
    return 0


# ------------------------------------------------------------------------ main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="canvas-brief",
        description="Local-first daily study briefing from Canvas + your own files.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    doctor = sub.add_parser("doctor", help="check the address, token and folders")
    doctor.set_defaults(func=cmd_doctor)

    sync = sub.add_parser("sync", help="pull Canvas data and scan documents")
    sync.add_argument("--verbose", action="store_true")
    sync.add_argument("--skip-docs", action="store_true", help="don't scan local folders")
    sync.set_defaults(func=cmd_sync)

    daily = sub.add_parser("daily", help="sync then render (used by the scheduler)")
    daily.add_argument("--verbose", action="store_true")
    daily.add_argument("--skip-docs", action="store_true")
    daily.set_defaults(func=cmd_daily)

    brief = sub.add_parser("brief", help="render today's briefing from the local database")
    brief.add_argument("--open", action="store_true", help="open it in the browser")
    brief.add_argument("--output", help="write somewhere other than the default path")
    brief.set_defaults(func=cmd_brief)

    sched = sub.add_parser("schedule", help="sync every day in the background")
    sched.add_argument("--hour", type=int)
    sched.add_argument("--minute", type=int)
    sched.add_argument(
        "--docs-every",
        type=int,
        metavar="MINUTES",
        help="also rescan document folders every N minutes (0 disables)",
    )
    sched.add_argument("--remove", action="store_true")
    sched.set_defaults(func=cmd_schedule)

    rescan = sub.add_parser("rescan", help="rescan local document folders only (no Canvas)")
    rescan.add_argument("--verbose", action="store_true")
    rescan.set_defaults(func=cmd_rescan)

    find = sub.add_parser("find", help="search your indexed documents (offline, read-only)")
    find.add_argument("query", help="words to look for; all must appear")
    find.add_argument("--limit", type=int, default=25)
    find.add_argument("--text", action="store_true", help="show a snippet from the file")
    find.set_defaults(func=cmd_find)

    export_ics = sub.add_parser(
        "export-ics",
        help="write suggested work sessions to an .ics file (nothing is added to a calendar)",
    )
    export_ics.add_argument("--open", action="store_true", help="also hand the file to the system")
    export_ics.set_defaults(func=cmd_export_ics)

    ingest = sub.add_parser(
        "ingest", help="copy documents out of a synced cloud folder into a local one"
    )
    ingest.add_argument("--source", action="append", help="folder to copy from (repeatable)")
    ingest.add_argument("--dest", help="local folder to copy into (default ~/School)")
    ingest.add_argument("--no-scan", action="store_true", help="copy only, do not rescan")
    ingest.add_argument("--verbose", action="store_true")
    ingest.set_defaults(func=cmd_ingest)

    conf = sub.add_parser("config", help="view or change configuration")
    conf.add_argument("--base-url", help="e.g. school.instructure.com")
    conf.add_argument("--token", action="store_true", help="paste a new token into the Keychain")
    conf.add_argument("--docs-dir", action="append", help="folder of course documents (repeatable)")
    conf.add_argument("--clear-docs", action="store_true")
    conf.add_argument("--show", action="store_true")
    conf.set_defaults(func=cmd_config)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())

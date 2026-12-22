"""Desktop shell for canvas-brief.

pywebview renders a local HTML file inside macOS's own WKWebView. There is no
HTTP server, no socket and no port: JavaScript calls Python directly through the
in-process bridge.

The window only ever shows ``ui/index.html`` from disk, and every outbound link
goes through ``open_url()``, which refuses anything that is not this Canvas
instance, so a remote page can never end up holding a reference to this bridge.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import webview

from . import __version__, config, store, syncer, views

UI_DIR = Path(__file__).resolve().parent / "ui"

Result = Dict[str, Any]


def _page() -> str:
    """Inline the UI into one HTML string.

    Why: pywebview starts its built-in HTTP server whenever a window is given a
    local URL, even with http_server=False. Loading via ``html=`` avoids it, so
    no socket is ever opened.
    """
    page = (UI_DIR / "index.html").read_text(encoding="utf-8")
    css = (UI_DIR / "app.css").read_text(encoding="utf-8")
    js = (UI_DIR / "app.js").read_text(encoding="utf-8")
    page = page.replace('<link rel="stylesheet" href="app.css">', "<style>\n" + css + "\n</style>")
    return page.replace('<script src="app.js"></script>', "<script>\n" + js + "\n</script>")


class Api:
    """What the window may ask for. pywebview exposes every name without a leading _."""

    def __init__(self) -> None:
        self._window: Optional[Any] = None
        self._sync_lock = threading.Lock()
        self._settings_lock = threading.Lock()
        self._progress = ""

    def _call(self, func: Callable[..., Result], *args: Any) -> Result:
        """Run one view function. Failures become a message, never a crash.

        Each call opens its own SQLite connection, because pywebview runs every
        call on its own thread. That is cheap with WAL.
        """
        try:
            conn = store.connect()
            try:
                store.init(conn)
                return func(conn, config.load(), *args)
            finally:
                conn.close()
        except syncer.SyncError as exc:
            return {"ok": False, "error": str(exc), "token_rejected": exc.token_rejected}
        except Exception as exc:  # noqa: BLE001 - report to the UI, never crash
            traceback.print_exc()
            return {"ok": False, "error": "Something went wrong ({}).".format(type(exc).__name__)}

    def _change(self, func: Callable[..., Result], *args: Any) -> Result:
        """Like _call, one at a time, for calls that rewrite the settings file."""
        with self._settings_lock:
            return self._call(func, *args)

    # --------------------------------------------------------------- screens

    def today(self) -> Result:
        return self._call(views.today)

    def week(self, start: Optional[str] = None) -> Result:
        return self._call(views.week, start)

    def courses(self) -> Result:
        return self._call(views.courses)

    def search(self, query: str) -> Result:
        return self._call(views.search, query)

    def settings(self) -> Result:
        return {**self._call(views.settings), "version": __version__}

    # ------------------------------------------------------------------ sync

    def refresh(self) -> Result:
        def note(message: str) -> None:
            self._progress = message

        with self._sync_lock:
            self._progress = ""
            return self._call(views.refresh, note)

    def progress(self) -> str:
        return self._progress

    def rescan_docs(self) -> Result:
        with self._sync_lock:
            return self._call(views.rescan_docs)

    # ------------------------------------------------------------------ work

    def set_action(self, item_id: str, action: str) -> Result:
        return self._call(lambda conn, _cfg: views.set_action(conn, item_id, action))

    def suggest_sessions(self) -> Result:
        return self._call(views.suggest_sessions)

    def move_session(self, session_id: int, start: str) -> Result:
        return self._call(lambda conn, _cfg: views.move_session(conn, session_id, start))

    def dismiss_session(self, session_id: int) -> Result:
        return self._call(lambda conn, _cfg: views.dismiss_session(conn, session_id))

    def restore_session(self, session_id: int) -> Result:
        return self._call(lambda conn, _cfg: views.restore_session(conn, session_id))

    def export_sessions(self) -> Result:
        return self._call(views.export_sessions, True)

    # -------------------------------------------------------------- settings

    def connect(self, url: str, token: str, expires: str = "") -> Result:
        with self._sync_lock:
            return self._change(views.connect, url, token, expires)

    def forget_token(self) -> Result:
        return self._call(lambda _conn, _cfg: views.forget_token())

    def set_notify(self, on: bool) -> Result:
        return self._change(lambda _conn, cfg: views.set_notify(cfg, on))

    def set_schedule(self, on: bool, hour: int = 7, minute: int = 30) -> Result:
        return self._change(lambda _conn, cfg: views.set_schedule(cfg, on, hour, minute))

    def add_folder(self) -> Result:
        """Ask for a folder with the system's own dialog and remember it."""
        kind = getattr(webview, "FileDialog", None)
        chosen = self._window.create_file_dialog(
            kind.FOLDER if kind else webview.FOLDER_DIALOG  # pywebview 6 and 5
        )
        if not chosen:
            return {"ok": False, "cancelled": True}
        path = chosen if isinstance(chosen, str) else chosen[0]
        return self._change(lambda _conn, cfg: views.add_folder(cfg, str(path)))

    def remove_folder(self, path: str) -> Result:
        return self._change(views.remove_folder, path)

    def delete_data(self, scope: str) -> Result:
        with self._sync_lock:
            return self._change(views.delete_data, scope)

    # ----------------------------------------------------------------- links

    def open_url(self, url: str) -> Result:
        return self._call(lambda _conn, cfg: views.open_url(url, cfg))

    def open_token_page(self, url: str) -> Result:
        return self._call(lambda _conn, _cfg: views.open_token_page(url))

    def reveal_doc(self, path: str) -> Result:
        return self._call(lambda conn, _cfg: views.reveal_doc(conn, path))

    def reveal_data(self) -> Result:
        subprocess.run(["open", str(config.home())], check=False)
        return {"ok": True}


def _background() -> str:
    """The page's own background, so opening the app in dark mode does not flash white."""
    try:
        from Foundation import NSUserDefaults

        dark = NSUserDefaults.standardUserDefaults().stringForKey_("AppleInterfaceStyle") == "Dark"
    except ImportError:
        dark = False
    return "#121614" if dark else "#f6f7f5"


def main(argv: Optional[List[str]] = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    api = Api()
    api._window = webview.create_window(
        "Canvas Brief",
        html=_page(),
        js_api=api,
        width=1080,
        height=780,
        min_size=(640, 520),
        background_color=_background(),
        text_select=True,
    )
    webview.start(debug="--debug" in args, http_server=False, private_mode=True, gui="cocoa")
    return 0


if __name__ == "__main__":
    sys.exit(main())

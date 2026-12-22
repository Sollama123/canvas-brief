from __future__ import annotations

import getpass
import json
import os
import re
import subprocess
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

APP_NAME = "canvas-brief"
KEYCHAIN_SERVICE = "canvas-token"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def home() -> Path:
    """Where this app keeps its own state. Override with CANVAS_BRIEF_HOME."""
    override = os.environ.get("CANVAS_BRIEF_HOME")
    return Path(override) if override else Path.home() / ".config" / APP_NAME


def config_path() -> Path:
    return home() / "config.json"


def db_path() -> Path:
    return home() / "canvas.db"


def brief_path() -> Path:
    return home() / "brief.html"


DEFAULTS: Dict[str, Any] = {
    "canvas_base_url": "",
    "docs_dirs": [],
    "docs_rescan_minutes": 0,
    "ingest_from": [],
    "ingest_to": "",
    "ingest_max_files": 5000,
    "notify": True,
    "schedule_hour": 7,
    "schedule_minute": 30,
    # The date the student picked when creating the token, if they told us.
    "token_expires_on": None,
    # launchd label; overridable so a fork does not collide with an install
    "launch_agent_label": "com.canvasbrief.app",
}


def load() -> Dict[str, Any]:
    cfg: Dict[str, Any] = dict(DEFAULTS)
    path = config_path()
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            cfg.update(stored)
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        # A damaged config must not take the tool down, but save() would overwrite it, so keep a copy.
        try:
            path.replace(path.with_suffix(".json.damaged"))
        except OSError:
            pass
    cfg["_path"] = str(path)
    return cfg


def save(cfg: Dict[str, Any]) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(clean, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path


# ---------------------------------------------------------------------- token


def get_token() -> Optional[str]:
    """Resolve the Canvas token without ever writing it to disk ourselves.

    Order: environment variable, then the macOS Keychain. We never read a token
    out of config.json or any file inside the repository.
    """
    env = os.environ.get("CANVAS_TOKEN")
    if env and env.strip():
        return env.strip()
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None if result.returncode == 0 else None


def token_problem(token: str) -> Optional[str]:
    """Why this cannot be a Canvas token, or None. Also what makes it safe to quote below."""
    if not token:
        return "Paste your token first."
    if not re.fullmatch(r"[A-Za-z0-9~._+/=-]{16,512}", token):
        return "That does not look like a Canvas token. Copy the whole token, with no spaces."
    return None


def save_token(token: str) -> None:
    """Store the Canvas token in the login Keychain. Raises ValueError or OSError.

    The command goes to ``security`` on stdin: an argument would be readable by
    every process on the Mac for as long as it runs, and would be quoted in full
    in any error message.
    """
    problem = token_problem(token)
    if problem:
        raise ValueError(problem)
    command = 'add-generic-password -a "{}" -s {} -w "{}" -U\n'.format(
        re.sub(r'["\\\r\n]', "", getpass.getuser()), KEYCHAIN_SERVICE, token
    )
    result = subprocess.run(
        ["security", "-i"], input=command, capture_output=True, text=True, timeout=20
    )
    if result.returncode != 0:
        raise OSError("The Keychain did not accept the token. Unlock it and try again.")


def delete_token() -> None:
    subprocess.run(
        ["security", "delete-generic-password", "-s", KEYCHAIN_SERVICE],
        capture_output=True,
        timeout=20,
    )


def token_days_left(cfg: Dict[str, Any], today: Optional[date] = None) -> Optional[int]:
    """Days until the expiry date the student gave us; Canvas does not report it."""
    try:
        expires = date.fromisoformat(str(cfg.get("token_expires_on") or ""))
    except ValueError:
        return None
    return (expires - (today or date.today())).days


def normalize_base_url(raw: str) -> str:
    """Accept 'school.instructure.com' or any full Canvas link pasted from the browser.

    Always https, because the token travels with every request; plain http is kept
    only for a server on this Mac. Returns '' for something that has no host.
    """
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text if "://" in text else "https://" + text)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return ""
    if not re.fullmatch(r"[a-z0-9.:-]+", host) or (host not in LOCAL_HOSTS and "." not in host):
        return ""
    scheme = "http" if host in LOCAL_HOSTS and parts.scheme == "http" else "https"
    return "{}://{}{}".format(
        scheme, "[{}]".format(host) if ":" in host else host, ":{}".format(port) if port else ""
    )

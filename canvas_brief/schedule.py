"""The scheduled background job: a launchd agent that runs `daily` once a day."""

from __future__ import annotations

import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from . import config

REPO_ROOT = Path(__file__).resolve().parent.parent


def agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def _paths(cfg: Dict[str, Any]) -> Tuple[Path, Path]:
    label = str(cfg.get("launch_agent_label") or config.DEFAULTS["launch_agent_label"])
    return agents_dir() / (label + ".plist"), agents_dir() / (label + ".docs.plist")


def installed(cfg: Dict[str, Any]) -> bool:
    return _paths(cfg)[0].exists()


def _python() -> str:
    """The job needs only the standard library, so prefer an interpreter that
    does not disappear the day the app's .venv is rebuilt."""
    if ".venv" in sys.executable:
        for candidate in (
            "/Library/Developer/CommandLineTools/usr/bin/python3",
            "/usr/local/bin/python3",
            "/opt/homebrew/bin/python3",
        ):
            if Path(candidate).exists():
                return candidate
    return sys.executable or "/usr/bin/python3"


def _launchctl(*args: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(["launchctl"] + list(args), capture_output=True, text=True, timeout=20)


def _install(path: Path, command: str, when: Dict[str, Any]) -> None:
    logs = config.home() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    job = {
        "Label": path.stem,
        "ProgramArguments": [_python(), "-m", "canvas_brief", command],
        "WorkingDirectory": str(REPO_ROOT),
        "EnvironmentVariables": {
            "PYTHONPATH": str(REPO_ROOT),
            "CANVAS_BRIEF_HOME": str(config.home()),
        },
        "StandardOutPath": str(logs / (command + ".log")),
        "StandardErrorPath": str(logs / (command + ".err")),
    }
    job.update(when)
    path.write_bytes(plistlib.dumps(job))
    _launchctl("unload", str(path))
    result = _launchctl("load", str(path))
    if result.returncode != 0 or result.stderr.strip():
        raise OSError("macOS did not accept the scheduled job: {}".format(result.stderr.strip()))


def install(cfg: Dict[str, Any]) -> Path:
    """(Re)write the jobs from the saved settings. Raises OSError if launchd refuses."""
    daily, docs = _paths(cfg)
    _install(
        daily,
        "daily",
        {
            "StartCalendarInterval": {
                "Hour": int(cfg.get("schedule_hour", 7)),
                "Minute": int(cfg.get("schedule_minute", 30)),
            }
        },
    )
    every = int(cfg.get("docs_rescan_minutes") or 0)
    if every > 0:
        _install(docs, "rescan", {"StartInterval": every * 60})
    else:
        _remove(docs)
    return daily


def remove(cfg: Dict[str, Any]) -> List[Path]:
    return [path for path in _paths(cfg) if _remove(path)]


def _remove(path: Path) -> bool:
    if not path.exists():
        return False
    _launchctl("unload", str(path))
    path.unlink()
    return True

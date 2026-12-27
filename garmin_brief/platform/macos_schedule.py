"""macOS scheduler: a launchd LaunchAgent.

StartCalendarInterval means a run missed while the Mac was asleep fires on wake. The job
is triggered at the morning time and at each sleep-sync retry time; every run does one
pass and exits, so no run depends on the Mac staying awake. `caffeinate -i` still wraps
the command so a run in progress is not interrupted by idle sleep.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path
from typing import Callable

from garmin_brief.platform.base import JobSpec, ScheduleError, ScheduleStatus

LABEL = "com.garmin-daily-brief.morning"
CAFFEINATE = "/usr/bin/caffeinate"
BASE_PATH = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]

Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _run(cmd: list[str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=30)


def plist_path(label: str = LABEL) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"


def _path_value(spec: JobSpec) -> str:
    dirs = [str(Path(spec.uv_path).parent)]
    if spec.claude_path:
        dirs.append(str(Path(spec.claude_path).parent))
    dirs += BASE_PATH
    return ":".join(dict.fromkeys(dirs))  # launchd gives jobs a minimal PATH, so spell it out


def build_plist(spec: JobSpec, label: str = LABEL, extra_args: list[str] | None = None) -> dict:
    logs = spec.logs_dir or spec.project_root / "logs"
    return {
        "Label": label,
        "ProgramArguments": [CAFFEINATE, "-i", *spec.run_args(), *(extra_args or [])],
        "WorkingDirectory": str(spec.project_root),
        # One dict per trigger. A trigger missed while the Mac sleeps fires once on wake
        # (coalesced); the job itself decides whether that run is the final attempt.
        "StartCalendarInterval": [{"Hour": h, "Minute": m} for h, m in spec.times],
        "EnvironmentVariables": {"PATH": _path_value(spec), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        "StandardOutPath": str(logs / "launchd.out.log"),
        "StandardErrorPath": str(logs / "launchd.err.log"),
        "ProcessType": "Background",
    }


def _domain() -> str:
    return f"gui/{os.getuid()}"


def install(spec: JobSpec, *, label: str = LABEL, path: Path | None = None, extra_args: list[str] | None = None,
            run: Runner = _run) -> Path:
    path = path or plist_path(label)
    (spec.logs_dir or spec.project_root / "logs").mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    run(["launchctl", "bootout", f"{_domain()}/{label}"])  # replace any previous version; error if none is fine
    with path.open("wb") as fh:
        plistlib.dump(build_plist(spec, label, extra_args), fh)
    proc = run(["launchctl", "bootstrap", _domain(), str(path)])
    if proc.returncode != 0:
        raise ScheduleError(f"launchctl bootstrap failed: {(proc.stderr or proc.stdout).strip()}")
    return path


def remove(*, label: str = LABEL, path: Path | None = None, run: Runner = _run) -> bool:
    """Unload and delete the job. Returns False if nothing was installed."""
    path = path or plist_path(label)
    existed = path.exists()
    run(["launchctl", "bootout", f"{_domain()}/{label}"])
    if existed:
        path.unlink()
    return existed


def status(*, label: str = LABEL, path: Path | None = None, run: Runner = _run) -> ScheduleStatus:
    path = path or plist_path(label)
    if not path.exists():
        return ScheduleStatus(False, detail="not installed")
    times: tuple[str, ...] | None
    project: str | None = None
    try:
        data = plistlib.loads(path.read_bytes())
        raw = data["StartCalendarInterval"]
        entries = raw if isinstance(raw, list) else [raw]
        times = tuple(f"{t['Hour']:02d}:{t['Minute']:02d}" for t in entries)
        schedule = "daily " + ", ".join(times)
        project = data.get("WorkingDirectory")
    except (OSError, KeyError, TypeError, plistlib.InvalidFileException):
        schedule, times = None, None
    proc = run(["launchctl", "print", f"{_domain()}/{label}"])
    if proc.returncode != 0:
        return ScheduleStatus(True, schedule, "installed but not loaded (run: python -m garmin_brief schedule install)", times, project)
    info = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            k, _, v = line.strip().partition(" = ")
            info[k.strip()] = v.strip()
    parts = ["loaded", f"state: {info.get('state', 'unknown')}"]
    if "last exit code" in info:
        parts.append(f"last exit code: {info['last exit code']}")
    if "runs" in info:
        parts.append(f"runs: {info['runs']}")
    return ScheduleStatus(True, schedule, ", ".join(parts), times, project)

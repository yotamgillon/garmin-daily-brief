"""`doctor`: check that everything needed is in place and say what to fix."""

from __future__ import annotations

import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from garmin_brief import freshness as fresh_mod
from garmin_brief import garmin_client as gcl
from garmin_brief.backfill import MIN_HISTORY_FILES
from garmin_brief.config import CONFIG_PATH, DATA_DIR, LOGS_DIR, PROJECT_ROOT, RAW_DIR, REPORTS_DIR, Config, ConfigError, load_config
from garmin_brief.normalize import has_device_data, normalize_day
from garmin_brief.platform import Notification, NotifyError, ScheduleError, notify, schedule_status

OK, WARN, FAIL, INFO = "ok", "warn", "FAIL", "info"


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str
    fix: str = ""


def check_python() -> Check:
    v = sys.version_info
    text = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) >= (3, 11):
        return Check("Python", OK, text)
    return Check("Python", FAIL, f"{text} (3.11+ required)", "Install Python 3.11 or newer (uv does this for you: uv python install 3.12)")


def check_uv(which: Callable[[str], str | None] = shutil.which) -> Check:
    path = which("uv")
    if path:
        return Check("uv", OK, path)
    return Check("uv", WARN, "not on PATH (the scheduled job runs through uv)", "Install uv: https://docs.astral.sh/uv/")


def check_config(path: Path = CONFIG_PATH) -> tuple[Check, Config | None]:
    try:
        cfg = load_config(path)
    except ConfigError as exc:
        return Check("Config", FAIL, str(exc), "Run: python -m garmin_brief setup"), None
    return Check("Config", OK, f"language={cfg.language}, timezone={cfg.timezone}, morning at {cfg.morning_time}"), cfg


def check_library() -> Check:
    try:
        return Check("garminconnect library", OK, importlib.metadata.version("garminconnect"))
    except importlib.metadata.PackageNotFoundError:
        return Check("garminconnect library", FAIL, "not installed", "Run: uv sync")


def check_login(cfg: Config | None, session_factory: Callable[[], gcl.GarminSession] = gcl.GarminSession.from_tokens) -> list[Check]:
    """Tokens present and accepted by Garmin, plus how fresh the data is."""
    try:
        session = session_factory()
    except gcl.LoginRequired as exc:
        return [Check("Garmin login", FAIL, str(exc), "Run this yourself in your terminal: python -m garmin_brief login")]
    except gcl.RateLimited:
        return [Check("Garmin login", WARN, "Garmin is rate limiting requests right now", "Wait a while and run doctor again")]
    except gcl.GarminError as exc:
        return [Check("Garmin login", WARN, f"could not reach Garmin: {exc}", "Check your internet connection")]
    checks = [Check("Garmin login", OK, "tokens accepted")]
    if cfg is not None:
        fresh = fresh_mod.evaluate(session.last_sync(), cfg)
        if not fresh.known:
            checks.append(Check("Device sync", WARN, "Garmin did not report a last sync time"))
        elif fresh.stale:
            checks.append(Check("Device sync", WARN, fresh.line(), "Open Garmin Connect on your phone to sync"))
        else:
            checks.append(Check("Device sync", OK, fresh.line()))
    return checks


def check_history(cfg: Config | None, raw_dir: Path = RAW_DIR) -> Check:
    """Count cached days that actually have device data (empty pre-device days do not count)."""
    tz = cfg.tz if cfg else ZoneInfo("UTC")
    n = 0
    for f in sorted(raw_dir.glob("*.json")) if raw_dir.exists() else []:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if has_device_data(normalize_day(raw, tz)):
            n += 1
    if n >= MIN_HISTORY_FILES:
        return Check("History", OK, f"{n} days with data cached (baselines available)")
    return Check("History", WARN, f"{n} days with data cached, baselines are still forming",
                 "Run: python -m garmin_brief backfill (a new device simply has little history yet)")


def _same_path(a: str, b: Path) -> bool:
    try:
        return os.path.normcase(Path(a).resolve()) == os.path.normcase(b.resolve())
    except OSError:
        return os.path.normcase(a) == os.path.normcase(str(b))


def check_scheduler(cfg: Config | None, status_fn=schedule_status, project_root: Path = PROJECT_ROOT) -> Check:
    try:
        st = status_fn()
    except ScheduleError as exc:
        return Check("Scheduled job", WARN, str(exc))
    if not st.installed:
        return Check("Scheduled job", WARN, "not installed (no automatic morning brief)", "Run: python -m garmin_brief schedule install")
    detail = f"{st.schedule or 'installed'}; {st.detail}".rstrip("; ")
    if st.project and not _same_path(st.project, project_root):
        # The job name is machine-wide: a second clone would otherwise report another checkout's job as its own.
        return Check("Scheduled job", WARN, f"installed, but it runs a different copy of this project ({st.project})",
                     "Run: python -m garmin_brief schedule install  (this replaces that job; only one copy can be scheduled)")
    if cfg is not None:
        expected = tuple(f"{h:02d}:{m:02d}" for h, m in cfg.trigger_times())
        matches = (st.times == expected) if st.times is not None else bool(st.schedule and cfg.morning_time in st.schedule)
        if not matches:
            return Check("Scheduled job", WARN, f"{detail} (config says {', '.join(expected)})", "Run: python -m garmin_brief schedule install")
    return Check("Scheduled job", OK, detail)


def check_claude(which: Callable[[str], str | None] = shutil.which, run=subprocess.run) -> Check:
    path = which("claude")
    if not path:
        return Check("Claude CLI", FAIL, "`claude` not found on PATH",
                     "Install Claude Code (https://docs.claude.com/en/docs/claude-code) and sign in, then run `claude` once")
    try:
        out = run([path, "--version"], capture_output=True, text=True, timeout=20)
        return Check("Claude CLI", OK, (out.stdout or "").strip() or path)
    except (OSError, subprocess.SubprocessError):
        return Check("Claude CLI", WARN, f"found at {path} but `--version` failed", "Run `claude` in a terminal and make sure you are signed in")


def check_notification(cfg: Config | None, send: bool = True, notify_fn=notify) -> Check:
    if not send:
        return Check("Notification", INFO, "skipped (--no-notify)")
    title = "Garmin daily brief"
    try:
        method = notify_fn(Notification(title, "doctor: test notification"), cfg.macos_notifier if cfg else "osascript")
    except NotifyError as exc:
        return Check("Notification", FAIL, str(exc), "Allow notifications for your terminal / Script Editor in System Settings > Notifications (macOS)")
    hint = ""
    if sys.platform == "darwin":
        hint = "If you did not see it: System Settings > Notifications > Script Editor, allow notifications."
    return Check("Notification", OK, f"sent via {method}; you should see it now", hint)


def check_optional_terminal_notifier(which: Callable[[str], str | None] = shutil.which) -> Check | None:
    if sys.platform != "darwin":
        return None
    if which("terminal-notifier"):
        return Check("terminal-notifier (optional)", INFO, "installed; to use it set [notifications] macos_notifier = \"terminal-notifier\" in config.toml. It needs its own macOS notification permission")
    return Check("terminal-notifier (optional)", INFO, "not installed. Optional: brew install terminal-notifier makes a click open the report, but macOS must allow it; the default osascript works without it")


def check_privacy(paths: tuple[str, ...] = ("config.toml", "data/", "reports/", "logs/"), root: Path = PROJECT_ROOT, run=subprocess.run) -> Check | None:
    """Private files must be git-ignored (only meaningful inside a git checkout)."""
    if not (root / ".git").exists() or not shutil.which("git"):
        return None
    leaks = [p for p in paths if run(["git", "check-ignore", "-q", p], cwd=root, capture_output=True).returncode != 0]
    if leaks:
        return Check("Privacy (.gitignore)", FAIL, f"not git-ignored: {', '.join(leaks)}", "Add them to .gitignore before committing anything")
    return Check("Privacy (.gitignore)", OK, "config, data, reports and logs are git-ignored")


def run_doctor(*, send_notification: bool = True) -> list[Check]:
    checks = [check_python(), check_uv()]
    config_check, cfg = check_config()
    checks += [config_check, check_library(), *check_login(cfg), check_history(cfg), check_scheduler(cfg),
               check_claude(), check_notification(cfg, send_notification)]
    for extra in (check_optional_terminal_notifier(), check_privacy()):
        if extra:
            checks.append(extra)
    return checks


def format_report(checks: list[Check]) -> str:
    lines = []
    for c in checks:
        lines.append(f"[{c.status:>4}] {c.name}: {c.detail}")
        if c.fix:
            lines.append(f"       -> {c.fix}")
    fails = sum(1 for c in checks if c.status == FAIL)
    warns = sum(1 for c in checks if c.status == WARN)
    lines.append("")
    lines.append("All good." if not fails and not warns else f"{fails} problem(s), {warns} warning(s). Fix the lines marked with ->")
    return "\n".join(lines)


def exit_code(checks: list[Check]) -> int:
    return 1 if any(c.status == FAIL for c in checks) else 0

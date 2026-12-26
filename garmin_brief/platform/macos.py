"""macOS notifications. terminal-notifier (click opens the report) if installed,
otherwise osascript (shows the text, cannot open anything on click)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from garmin_brief.platform.base import Notification, NotifyError

OSASCRIPT = [
    "osascript",
    "-e", "on run argv",
    "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
    "-e", "end run",
]


def _terminal_notifier_command(note: Notification, notifier: str) -> list[str]:
    cmd = [notifier, "-title", note.title, "-message", note.message]
    if note.open_path:
        cmd += ["-open", note.open_path.resolve().as_uri()]
    return cmd


def _osascript_command(note: Notification) -> list[str]:
    message = note.message
    if note.open_path:
        message += f"\n{note.open_path}"
    return [*OSASCRIPT, note.title, message]


def build_command(note: Notification) -> list[str]:
    """Preferred command. Text is passed as arguments, never spliced into script code,
    so quotes and Hebrew need no escaping."""
    notifier = shutil.which("terminal-notifier")
    return _terminal_notifier_command(note, notifier) if notifier else _osascript_command(note)


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=20)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise NotifyError(f"{Path(cmd[0]).name} exited {proc.returncode}: {detail[0] if detail else 'no output'}")


def send(note: Notification) -> str:
    """Try terminal-notifier (click opens the report); if it is missing or macOS has not
    allowed it, fall back to osascript. Returns the method that worked."""
    notifier = shutil.which("terminal-notifier")
    failure = ""
    if notifier:
        try:
            _run(_terminal_notifier_command(note, notifier))
            return "terminal-notifier"
        except (OSError, subprocess.SubprocessError, NotifyError) as exc:
            failure = str(exc)
    try:
        _run(_osascript_command(note))
    except (OSError, subprocess.SubprocessError, NotifyError) as exc:
        raise NotifyError(f"notification failed ({failure + '; ' if failure else ''}{exc})") from exc
    return "osascript-fallback" if notifier else "osascript"

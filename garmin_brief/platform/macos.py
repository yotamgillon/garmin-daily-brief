"""macOS notifications. terminal-notifier (click opens the report) if installed,
otherwise osascript (shows the text, cannot open anything on click)."""

from __future__ import annotations

import shutil
import subprocess

from garmin_brief.platform.base import Notification, NotifyError

OSASCRIPT = [
    "osascript",
    "-e", "on run argv",
    "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
    "-e", "end run",
]


def build_command(note: Notification) -> list[str]:
    """Command to run. Text is passed as arguments, never spliced into script code,
    so quotes and Hebrew need no escaping."""
    notifier = shutil.which("terminal-notifier")
    if notifier:
        cmd = [notifier, "-title", note.title, "-message", note.message]
        if note.open_path:
            cmd += ["-open", note.open_path.resolve().as_uri()]
        return cmd
    message = note.message
    if note.open_path:
        message += f"\n{note.open_path}"
    return [*OSASCRIPT, note.title, message]


def send(note: Notification) -> str:
    cmd = build_command(note)
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise NotifyError(f"notification failed: {type(exc).__name__}") from exc
    return "terminal-notifier" if cmd[0].endswith("terminal-notifier") else "osascript"

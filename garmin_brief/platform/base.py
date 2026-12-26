"""Shared notification types. One implementation per OS lives beside this file."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class NotifyError(Exception):
    """The OS notification could not be shown."""


@dataclass(frozen=True)
class Notification:
    title: str
    message: str
    open_path: Path | None = None  # file to open when the notification is clicked, where supported


class ScheduleError(Exception):
    """The scheduled job could not be installed, removed or queried."""


@dataclass(frozen=True)
class JobSpec:
    """Everything an OS scheduler needs to run `python -m garmin_brief morning`."""

    project_root: Path
    uv_path: str
    hour: int
    minute: int
    claude_path: str | None = None
    logs_dir: Path | None = None

    @property
    def time_text(self) -> str:
        return f"{self.hour:02d}:{self.minute:02d}"

    def run_args(self) -> list[str]:
        """uv invocation (without any wrapper) that runs the morning job."""
        return [self.uv_path, "run", "--quiet", "--project", str(self.project_root), "python", "-m", "garmin_brief", "morning"]


@dataclass(frozen=True)
class ScheduleStatus:
    installed: bool
    schedule: str | None = None  # e.g. "daily 09:45"
    detail: str = ""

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
    """Everything an OS scheduler needs to run `python -m garmin_brief morning --scheduled`.

    `times` are the clock times (hour, minute) of every trigger: the morning time and then
    each sleep-sync retry. Each run does one pass and exits, so it works even if the
    computer slept through earlier triggers."""

    project_root: Path
    uv_path: str
    times: tuple[tuple[int, int], ...]
    claude_path: str | None = None
    logs_dir: Path | None = None

    @property
    def hour(self) -> int:
        return self.times[0][0]

    @property
    def minute(self) -> int:
        return self.times[0][1]

    @property
    def time_text(self) -> str:
        return f"{self.hour:02d}:{self.minute:02d}"

    @property
    def times_text(self) -> tuple[str, ...]:
        return tuple(f"{h:02d}:{m:02d}" for h, m in self.times)

    @property
    def schedule_text(self) -> str:
        return "daily " + ", ".join(self.times_text)

    @property
    def interval_minutes(self) -> int:
        if len(self.times) < 2:
            return 0
        return (self.times[1][0] * 60 + self.times[1][1]) - (self.times[0][0] * 60 + self.times[0][1])

    def run_args(self) -> list[str]:
        """uv invocation (without any wrapper) that runs the morning job."""
        return [self.uv_path, "run", "--quiet", "--project", str(self.project_root), "python", "-m", "garmin_brief",
                "morning", "--scheduled"]


@dataclass(frozen=True)
class ScheduleStatus:
    installed: bool
    schedule: str | None = None  # e.g. "daily 09:45, 10:05, 10:25, 10:45"
    detail: str = ""
    times: tuple[str, ...] | None = None  # trigger times as HH:MM when the OS reports them all
    project: str | None = None  # the project folder the installed job runs in (None = unknown)

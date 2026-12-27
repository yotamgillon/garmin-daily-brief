"""Per-OS implementations (notifications now, scheduler later)."""

from __future__ import annotations

import sys

from garmin_brief.platform.base import JobSpec, Notification, NotifyError, ScheduleError, ScheduleStatus


def notify(note: Notification, macos_notifier: str = "osascript") -> str:
    """Show a native notification on the current OS. Returns the method used."""
    if sys.platform == "darwin":
        from garmin_brief.platform import macos
        return macos.send(note, use_terminal_notifier=macos_notifier == "terminal-notifier")
    if sys.platform == "win32":
        from garmin_brief.platform import windows
        return windows.send(note)
    raise NotifyError(f"notifications are not supported on {sys.platform}")


def install_schedule(spec: JobSpec) -> str:
    """Install (or replace) the daily morning job. Returns where it was installed."""
    if sys.platform == "darwin":
        from garmin_brief.platform import macos_schedule
        return str(macos_schedule.install(spec))
    if sys.platform == "win32":
        from garmin_brief.platform import windows_schedule
        return f"Task Scheduler task {windows_schedule.install(spec)}"
    raise ScheduleError(f"scheduling is not supported on {sys.platform}")


def remove_schedule() -> bool:
    if sys.platform == "darwin":
        from garmin_brief.platform import macos_schedule
        return macos_schedule.remove()
    if sys.platform == "win32":
        from garmin_brief.platform import windows_schedule
        return windows_schedule.remove()
    raise ScheduleError(f"scheduling is not supported on {sys.platform}")


def schedule_status() -> ScheduleStatus:
    if sys.platform == "darwin":
        from garmin_brief.platform import macos_schedule
        return macos_schedule.status()
    if sys.platform == "win32":
        from garmin_brief.platform import windows_schedule
        return windows_schedule.status()
    raise ScheduleError(f"scheduling is not supported on {sys.platform}")


__all__ = ["JobSpec", "Notification", "NotifyError", "ScheduleError", "ScheduleStatus", "install_schedule",
           "notify", "remove_schedule", "schedule_status"]

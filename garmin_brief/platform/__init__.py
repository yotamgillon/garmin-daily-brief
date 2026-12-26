"""Per-OS implementations (notifications now, scheduler later)."""

from __future__ import annotations

import sys

from garmin_brief.platform.base import Notification, NotifyError


def notify(note: Notification) -> str:
    """Show a native notification on the current OS. Returns the method used."""
    if sys.platform == "darwin":
        from garmin_brief.platform import macos
        return macos.send(note)
    if sys.platform == "win32":
        from garmin_brief.platform import windows
        return windows.send(note)
    raise NotifyError(f"notifications are not supported on {sys.platform}")


__all__ = ["Notification", "NotifyError", "notify"]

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

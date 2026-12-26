"""Data freshness: how long ago did the band last sync to Garmin Connect?

Code cannot force a sync, so we measure it, show it in every summary and, when
it is stale, tell the user to open Garmin Connect on their phone.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from garmin_brief.config import SYNC_STATUS_PATH, Config

SYNC_PROMPT = {
    "en": "open Garmin Connect on your phone to sync",
    "he": "פתח את Garmin Connect בטלפון כדי לסנכרן",
}


@dataclass(frozen=True)
class Freshness:
    last_sync_local: str | None  # ISO time in the user's timezone, None if unknown
    age_hours: float | None
    stale: bool
    known: bool
    stale_after_hours: float

    def to_dict(self) -> dict:
        return asdict(self)

    def line(self, language: str = "en") -> str:
        """One-line description for summaries and the morning brief."""
        if not self.known:
            return "Last sync: unknown" if language == "en" else "סנכרון אחרון: לא ידוע"
        when = datetime.fromisoformat(self.last_sync_local).strftime("%Y-%m-%d %H:%M")
        age = _age_text(self.age_hours or 0.0, language)
        if language == "he":
            return f"סנכרון אחרון: {when} ({age})"
        return f"Last sync: {when} ({age if age == 'just now' else age + ' ago'})"

    def notification_hint(self, language: str = "en") -> str | None:
        """Text to add to the notification, or None when data is fresh/unknown."""
        if not (self.known and self.stale):
            return None
        text = SYNC_PROMPT.get(language, SYNC_PROMPT["en"])
        return text[0].upper() + text[1:] if language == "en" else text


def _age_text(hours: float, language: str = "en") -> str:
    """Human age. English: '23 min' / '1.5 h' / '2.0 days' (caller adds 'ago').
    Hebrew: complete phrase such as 'לפני 23 דקות'."""
    if hours * 60 < 1:
        return "ממש עכשיו" if language == "he" else "just now"
    if language == "he":
        if hours < 1:
            m = round(hours * 60)
            return "לפני דקה" if m == 1 else f"לפני {m} דקות"
        if hours < 48:
            return f"לפני {hours:.1f} שעות"
        return f"לפני {hours / 24:.1f} ימים"
    if hours < 1:
        return f"{round(hours * 60)} min"
    if hours < 48:
        return f"{hours:.1f} h"
    return f"{hours / 24:.1f} days"


def evaluate(last_sync: datetime | None, cfg: Config, now: datetime | None = None) -> Freshness:
    """Compare the last sync (any tz-aware datetime) with now."""
    if last_sync is None:
        return Freshness(None, None, False, False, cfg.stale_after_hours)
    now = now or datetime.now(timezone.utc)
    age = max((now - last_sync).total_seconds() / 3600, 0.0)
    return Freshness(
        last_sync_local=last_sync.astimezone(cfg.tz).isoformat(),
        age_hours=round(age, 2),
        stale=age > cfg.stale_after_hours,
        known=True,
        stale_after_hours=cfg.stale_after_hours,
    )


def save(fresh: Freshness, path: Path = SYNC_STATUS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fresh.to_dict(), ensure_ascii=False), encoding="utf-8")


def load(cfg: Config, path: Path = SYNC_STATUS_PATH, now: datetime | None = None) -> Freshness:
    """Re-evaluate the last saved sync against the current time. Unknown if never saved."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        last = datetime.fromisoformat(saved["last_sync_local"])
    except (OSError, ValueError, KeyError, TypeError):
        return evaluate(None, cfg)
    return evaluate(last, cfg, now)

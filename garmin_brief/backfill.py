"""One-off history download for baselines: newest day first, with progress,
stopping early once the account has no device data any further back."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from garmin_brief.config import RAW_DIR, Config
from garmin_brief.digest import load_raw
from garmin_brief.fetch import fetch_day, is_cached_final
from garmin_brief.garmin_client import GarminSession
from garmin_brief.normalize import has_device_data, normalize_day

DEFAULT_DAYS = 30
STOP_AFTER_EMPTY = 3  # consecutive days with no device data => history starts after this


@dataclass(frozen=True)
class BackfillResult:
    fetched: int
    from_cache: int
    empty_days: int
    stopped_early: bool
    oldest_with_data: date | None


def backfill(
    session: GarminSession,
    cfg: Config,
    *,
    days: int = DEFAULT_DAYS,
    end: date | None = None,
    stop_after_empty: int = STOP_AFTER_EMPTY,
    raw_dir: Path = RAW_DIR,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> BackfillResult:
    """Fetch up to `days` days ending at `end` (default yesterday), newest first.
    Already-final cached days are reused, not refetched."""
    end = end or (cfg.today() - timedelta(days=1))
    fetched = cached = empty_total = streak = 0
    oldest_with_data: date | None = None
    stopped = False
    for i in range(days):
        day = end - timedelta(days=i)
        if is_cached_final(day, cfg, raw_dir):
            source = "cached"
            cached += 1
        else:
            fetch_day(session, day, cfg, raw_dir=raw_dir, sleep=sleep)
            source = "fetched"
            fetched += 1
        raw = load_raw(day, raw_dir) or {}
        has_data = has_device_data(normalize_day(raw, cfg.tz))
        if has_data:
            streak = 0
            oldest_with_data = day
        else:
            streak += 1
            empty_total += 1
        log(f"[{i + 1}/{days}] {day.isoformat()} {source}{'' if has_data else ' (no device data)'}")
        if streak >= stop_after_empty:
            stopped = True
            log(f"stopping early: {streak} days in a row with no device data, history starts after this.")
            break
    return BackfillResult(fetched, cached, empty_total, stopped, oldest_with_data)


MIN_HISTORY_FILES = 7


def has_history(raw_dir: Path = RAW_DIR) -> bool:
    """True if enough days are cached that a backfill has evidently been done already."""
    return raw_dir.exists() and sum(1 for _ in raw_dir.glob("*.json")) >= MIN_HISTORY_FILES

"""Fetch raw Garmin data per day and cache it as data/raw/YYYY-MM-DD.json."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from garmin_brief.config import RAW_DIR, Config
from garmin_brief.garmin_client import GarminError, GarminSession, RateLimited


def raw_path(day: date, raw_dir: Path = RAW_DIR) -> Path:
    return raw_dir / f"{day.isoformat()}.json"


def date_range(start: date, end: date) -> list[date]:
    if end < start:
        raise ValueError("end date is before start date")
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def is_cached_final(day: date, cfg: Config, raw_dir: Path = RAW_DIR) -> bool:
    """A cached day is final only if it was fetched after that day ended
    (local time). Today, and days fetched on their own date, get refetched."""
    path = raw_path(day, raw_dir)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        fetched = datetime.fromisoformat(data["fetched_at"])
    except (OSError, ValueError, KeyError):
        return False
    return fetched.astimezone(cfg.tz).date() > day


def _with_backoff(fn: Callable[[], object], cfg: Config, sleep: Callable[[float], None]) -> object:
    delay = max(cfg.fetch_delay_seconds, 1.0)
    for attempt in range(cfg.fetch_max_retries + 1):
        try:
            return fn()
        except (RateLimited, GarminError):
            if attempt == cfg.fetch_max_retries:
                raise
            sleep(delay * (2**attempt))
    raise AssertionError("unreachable")


def fetch_day(
    session: GarminSession,
    day: date,
    cfg: Config,
    *,
    raw_dir: Path = RAW_DIR,
    sleep: Callable[[float], None] = time.sleep,
    now: datetime | None = None,
) -> Path:
    """Fetch every section for one day and write the cache file.

    A section that fails after retries is recorded under "errors" and the rest
    continue, so a missing metric never aborts the day. LoginRequired always
    propagates.
    """
    sections: dict[str, object] = {}
    errors: dict[str, str] = {}
    rate_limited = False
    for name in GarminSession.SECTIONS:
        try:
            sections[name] = _with_backoff(
                lambda n=name: session.fetch_section(n, day.isoformat()), cfg, sleep
            )
        except (RateLimited, GarminError) as exc:
            errors[name] = str(exc)[:200]
            rate_limited = rate_limited or isinstance(exc, RateLimited)
        sleep(cfg.fetch_delay_seconds)

    if not sections:
        # Every section failed: Garmin/network is down or we are rate limited. Do not
        # cache an empty day or pretend success; let the caller report it.
        if rate_limited:
            raise RateLimited(f"every section failed for {day.isoformat()} (rate limited)")
        raise GarminError(f"every section failed for {day.isoformat()}")

    payload = {
        "date": day.isoformat(),
        "fetched_at": (now or cfg.now()).isoformat(),
        "sections": sections,
        "errors": errors,
    }
    raw_dir.mkdir(parents=True, exist_ok=True)
    path = raw_path(day, raw_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return path


def fetch_days(
    session: GarminSession,
    days: list[date],
    cfg: Config,
    *,
    force: bool = False,
    raw_dir: Path = RAW_DIR,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Fetch the given days, skipping final cached ones. Returns (fetched, skipped)."""
    fetched = skipped = 0
    for day in days:
        if not force and is_cached_final(day, cfg, raw_dir):
            skipped += 1
            continue
        fetch_day(session, day, cfg, raw_dir=raw_dir, sleep=sleep, now=now)
        fetched += 1
        log(f"fetched {day.isoformat()}")
    return fetched, skipped


def period_days_to_fetch(start: date, end: date, today: date, cfg: Config, raw_dir: Path = RAW_DIR) -> list[date]:
    """Days of the requested period (never beyond today) that are not final in the cache.
    Baseline history is deliberately NOT included: that is `backfill`'s job."""
    if start > today:
        return []
    return [d for d in date_range(start, min(end, today)) if not is_cached_final(d, cfg, raw_dir)]

"""Period parsing and local-time helpers ("yesterday", ISO weeks, months)."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from garmin_brief.config import Config


class PeriodError(ValueError):
    """Bad period argument."""


@dataclass(frozen=True)
class Period:
    kind: str  # day | week | month | range
    label: str
    start: date
    end: date  # inclusive, as requested (may be in the future)


def today_local(cfg: Config, now: datetime | None = None) -> date:
    """Today's date in the user's timezone. `now` may be any aware datetime."""
    now = now or datetime.now(cfg.tz)
    return now.astimezone(cfg.tz).date()


def yesterday_local(cfg: Config, now: datetime | None = None) -> date:
    return today_local(cfg, now) - timedelta(days=1)


def parse_day(value: str) -> Period:
    d = _iso_date(value)
    return Period("day", d.isoformat(), d, d)


def parse_week(value: str) -> Period:
    """ISO week like 2026-W07 (Monday to Sunday)."""
    try:
        year_s, week_s = value.upper().split("-W")
        start = date.fromisocalendar(int(year_s), int(week_s), 1)
    except (ValueError, TypeError) as exc:
        raise PeriodError(f"invalid week {value!r}, expected YYYY-Www (e.g. 2026-W07)") from exc
    return Period("week", f"{int(year_s)}-W{int(week_s):02d}", start, start + timedelta(days=6))


def parse_month(value: str) -> Period:
    try:
        year_s, month_s = value.split("-")
        year, month = int(year_s), int(month_s)
        last = calendar.monthrange(year, month)[1]
        start = date(year, month, 1)
    except (ValueError, TypeError) as exc:
        raise PeriodError(f"invalid month {value!r}, expected YYYY-MM") from exc
    return Period("month", f"{year:04d}-{month:02d}", start, date(year, month, last))


def parse_range(start: str, end: str) -> Period:
    s, e = _iso_date(start), _iso_date(end)
    if e < s:
        raise PeriodError("range end is before start")
    return Period("range", f"{s.isoformat()}..{e.isoformat()}", s, e)


def days_in(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise PeriodError(f"invalid date {value!r}, expected YYYY-MM-DD") from exc


def resolve_keyword(kind: str, value: str, cfg: Config, now: datetime | None = None) -> str:
    """Turn today/yesterday, this/last week, this/last month into concrete values
    (local time). Any other value is returned unchanged for the normal parser."""
    today = today_local(cfg, now)
    word = value.strip().lower()
    if kind == "day" and word in ("today", "yesterday"):
        return (today - timedelta(days=1 if word == "yesterday" else 0)).isoformat()
    if kind == "week" and word in ("this", "last"):
        iso = (today - timedelta(days=7 if word == "last" else 0)).isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if kind == "month" and word in ("this", "last"):
        first = today.replace(day=1)
        target = first if word == "this" else (first - timedelta(days=1))
        return f"{target.year:04d}-{target.month:02d}"
    return value


def parse_last(n: int, cfg: Config, now: datetime | None = None) -> Period:
    """The last N complete days, ending yesterday."""
    if n < 1:
        raise PeriodError("--last needs at least 1 day")
    end = yesterday_local(cfg, now)
    start = end - timedelta(days=n - 1)
    return Period("range", f"last {n} days", start, end)

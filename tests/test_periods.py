from datetime import date, datetime, timezone

import pytest

from garmin_brief.config import Config
from garmin_brief.periods import (
    PeriodError, days_in, parse_day, parse_month, parse_range, parse_week, today_local, yesterday_local,
)

CFG = Config(timezone="Asia/Jerusalem")


def test_week_is_monday_to_sunday():
    p = parse_week("2026-W07")
    assert (p.start, p.end) == (date(2026, 2, 9), date(2026, 2, 15))
    assert p.start.weekday() == 0 and p.end.weekday() == 6


def test_week_one_starts_in_previous_year():
    assert parse_week("2026-W01").start == date(2025, 12, 29)


def test_week_53_exists_in_2026_but_not_2027():
    assert parse_week("2026-W53").end == date(2027, 1, 3)
    with pytest.raises(PeriodError):
        parse_week("2027-W53")


@pytest.mark.parametrize("bad", ["2026-07", "W07", "2026-W", "2026-W00", "abc"])
def test_bad_week(bad):
    with pytest.raises(PeriodError):
        parse_week(bad)


def test_month_boundaries_including_leap_february():
    assert parse_month("2028-02").end == date(2028, 2, 29)
    assert parse_month("2027-02").end == date(2027, 2, 28)
    assert parse_month("2026-12").end == date(2026, 12, 31)
    assert len(days_in(*(lambda p: (p.start, p.end))(parse_month("2026-11")))) == 30


@pytest.mark.parametrize("bad", ["2026-13", "2026-00", "2026", "x-y"])
def test_bad_month(bad):
    with pytest.raises(PeriodError):
        parse_month(bad)


def test_range_validation():
    assert parse_range("2026-03-01", "2026-03-01").kind == "range"
    with pytest.raises(PeriodError):
        parse_range("2026-03-02", "2026-03-01")
    with pytest.raises(PeriodError):
        parse_day("2026-02-30")


def test_yesterday_is_local_not_utc_just_after_local_midnight():
    # 22:30 UTC on Mar 10 is 00:30 on Mar 11 in Jerusalem (UTC+2)
    now = datetime(2026, 3, 10, 22, 30, tzinfo=timezone.utc)
    assert today_local(CFG, now) == date(2026, 3, 11)
    assert yesterday_local(CFG, now) == date(2026, 3, 10)


def test_yesterday_is_local_not_utc_just_before_local_midnight():
    # 21:59 UTC Mar 10 is 23:59 Mar 10 local
    now = datetime(2026, 3, 10, 21, 59, tzinfo=timezone.utc)
    assert yesterday_local(CFG, now) == date(2026, 3, 9)


def test_dst_switch_day_yesterday():
    # Israel moves to UTC+3 on 2026-03-27 at 02:00 local. 21:30 UTC Mar 26 = 23:30 local (+2)
    assert today_local(CFG, datetime(2026, 3, 26, 21, 30, tzinfo=timezone.utc)) == date(2026, 3, 26)
    # 21:30 UTC Mar 27 = 00:30 Mar 28 local (+3)
    assert today_local(CFG, datetime(2026, 3, 27, 21, 30, tzinfo=timezone.utc)) == date(2026, 3, 28)


from garmin_brief.periods import parse_last, resolve_keyword  # noqa: E402

# 2026-03-11 00:30 in Jerusalem (a Wednesday), which is still Mar 10 in UTC
LATE = datetime(2026, 3, 10, 22, 30, tzinfo=timezone.utc)


def test_keywords_use_local_date():
    assert resolve_keyword("day", "today", CFG, LATE) == "2026-03-11"
    assert resolve_keyword("day", "yesterday", CFG, LATE) == "2026-03-10"
    assert resolve_keyword("day", "2026-01-05", CFG, LATE) == "2026-01-05"  # passthrough


def test_week_keywords_cross_year_boundary():
    jan = datetime(2026, 1, 2, 9, 0, tzinfo=timezone.utc)  # Friday of ISO week 2026-W01
    assert resolve_keyword("week", "this", CFG, jan) == "2026-W01"
    assert resolve_keyword("week", "last", CFG, jan) == "2025-W52"


def test_month_keywords_cross_year_boundary():
    jan = datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc)
    assert resolve_keyword("month", "this", CFG, jan) == "2026-01"
    assert resolve_keyword("month", "last", CFG, jan) == "2025-12"


def test_last_n_days_ends_yesterday_local():
    p = parse_last(7, CFG, LATE)
    assert (p.start, p.end) == (date(2026, 3, 4), date(2026, 3, 10))
    with pytest.raises(PeriodError):
        parse_last(0, CFG, LATE)

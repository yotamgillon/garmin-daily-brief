import json
from datetime import date, datetime, timedelta

from garmin_brief.backfill import backfill
from garmin_brief.config import Config
from garmin_brief.fetch import period_days_to_fetch
from garmin_brief.garmin_client import GarminSession

CFG = Config(timezone="Asia/Jerusalem", fetch_delay_seconds=0, fetch_max_retries=0)
END = date(2026, 3, 10)  # "yesterday" in these tests


class FakeSession:
    """Has device data for days >= first_day, nothing before."""

    def __init__(self, first_day: date):
        self.first_day = first_day
        self.fetched_days: set[str] = set()

    def fetch_section(self, name, day):
        self.fetched_days.add(day)
        has = date.fromisoformat(day) >= self.first_day
        if name == "stats":
            return {"totalSteps": 5000 if has else 0, "restingHeartRate": 55 if has else None}
        return {}


def run(tmp_path, session, **kw):
    lines: list[str] = []
    res = backfill(session, CFG, end=END, raw_dir=tmp_path, sleep=lambda _: None, log=lines.append, **kw)
    return res, lines


def test_fetches_requested_days_newest_first_with_progress(tmp_path):
    res, lines = run(tmp_path, FakeSession(date(2026, 1, 1)), days=5)
    assert (res.fetched, res.from_cache, res.stopped_early) == (5, 0, False)
    assert lines[0] == "[1/5] 2026-03-10 fetched"
    assert lines[-1] == "[5/5] 2026-03-06 fetched"
    assert res.oldest_with_data == date(2026, 3, 6)


def test_stops_early_after_three_consecutive_empty_days(tmp_path):
    session = FakeSession(date(2026, 3, 5))  # data Mar 5..10, nothing before
    res, lines = run(tmp_path, session, days=30)
    assert res.stopped_early and res.empty_days == 3 and res.fetched == 9
    assert res.oldest_with_data == date(2026, 3, 5)
    assert "2026-03-01" not in session.fetched_days     # never went further back
    assert "stopping early" in lines[-1]


def test_single_gap_does_not_stop_backfill(tmp_path):
    class Gap(FakeSession):
        def fetch_section(self, name, day):
            r = super().fetch_section(name, day)
            if name == "stats" and day == "2026-03-08":  # band not worn that day
                return {"totalSteps": 0, "restingHeartRate": None}
            return r
    res, _ = run(tmp_path, Gap(date(2026, 1, 1)), days=6)
    assert not res.stopped_early and res.empty_days == 1 and res.oldest_with_data == date(2026, 3, 5)


def test_cached_final_days_are_reused_not_refetched(tmp_path):
    run(tmp_path, FakeSession(date(2026, 1, 1)), days=3)
    # backfill ran "today" so those days were fetched on their own date? make them final:
    for f in tmp_path.glob("*.json"):
        data = json.loads(f.read_text(encoding="utf-8"))
        data["fetched_at"] = (datetime.fromisoformat(data["date"]) + timedelta(days=2)).isoformat() + "+02:00"
        f.write_text(json.dumps(data), encoding="utf-8")
    session = FakeSession(date(2026, 1, 1))
    res, lines = run(tmp_path, session, days=3)
    assert (res.fetched, res.from_cache) == (0, 3)
    assert session.fetched_days == set()
    assert lines[0].endswith("cached")


def test_all_empty_history_stops_after_three(tmp_path):
    res, _ = run(tmp_path, FakeSession(date(2030, 1, 1)), days=30)
    assert res.stopped_early and res.fetched == 3 and res.oldest_with_data is None


def test_digest_fetch_scope_is_only_the_requested_period(tmp_path):
    today = date(2026, 3, 20)
    # no baseline days included even though none are cached
    assert period_days_to_fetch(date(2026, 3, 19), date(2026, 3, 19), today, CFG, tmp_path) == [date(2026, 3, 19)]
    # future days are never requested
    assert period_days_to_fetch(date(2026, 3, 19), date(2026, 3, 25), today, CFG, tmp_path) == [date(2026, 3, 19), date(2026, 3, 20)]
    assert period_days_to_fetch(date(2026, 3, 25), date(2026, 3, 26), today, CFG, tmp_path) == []

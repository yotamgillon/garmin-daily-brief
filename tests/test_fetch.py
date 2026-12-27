import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from garmin_brief.config import Config
from garmin_brief.fetch import date_range, fetch_day, fetch_days, is_cached_final
from garmin_brief.garmin_client import GarminError, GarminSession, LoginRequired

CFG = Config(timezone="Asia/Jerusalem", fetch_delay_seconds=0, fetch_max_retries=1)


class FakeSession:
    def __init__(self, failing=(), login_error=False):
        self.calls = []
        self.failing = set(failing)
        self.login_error = login_error

    def fetch_section(self, name, day):
        self.calls.append((name, day))
        if self.login_error:
            raise LoginRequired("expired")
        if name in self.failing:
            raise GarminError("boom")
        return {"ok": name}


def no_sleep(_):
    pass


def test_date_range_inclusive():
    assert date_range(date(2026, 2, 27), date(2026, 3, 2)) == [
        date(2026, 2, 27), date(2026, 2, 28), date(2026, 3, 1), date(2026, 3, 2)
    ]


def test_date_range_rejects_reversed():
    with pytest.raises(ValueError):
        date_range(date(2026, 3, 2), date(2026, 3, 1))


def test_missing_section_is_recorded_not_fatal(tmp_path):
    s = FakeSession(failing={"spo2"})
    path = fetch_day(s, date(2026, 3, 1), CFG, raw_dir=tmp_path, sleep=no_sleep)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "spo2" in data["errors"]
    assert "spo2" not in data["sections"]
    assert data["sections"]["sleep"] == {"ok": "sleep"}


def test_login_required_propagates(tmp_path):
    with pytest.raises(LoginRequired):
        fetch_day(FakeSession(login_error=True), date(2026, 3, 1), CFG, raw_dir=tmp_path, sleep=no_sleep)


def _write(tmp_path, day, fetched_at):
    (tmp_path / f"{day.isoformat()}.json").write_text(
        json.dumps({"date": day.isoformat(), "fetched_at": fetched_at.isoformat(), "sections": {}, "errors": {}}),
        encoding="utf-8",
    )


def test_final_only_when_fetched_after_day_ended_local(tmp_path):
    tz = ZoneInfo("Asia/Jerusalem")
    day = date(2026, 3, 1)
    # fetched 23:50 local on the same day: not final
    _write(tmp_path, day, datetime(2026, 3, 1, 23, 50, tzinfo=tz))
    assert not is_cached_final(day, CFG, tmp_path)
    # fetched 00:10 local next day (still 22:10 UTC the same day): final
    _write(tmp_path, day, datetime(2026, 3, 2, 0, 10, tzinfo=tz))
    assert is_cached_final(day, CFG, tmp_path)


def test_fetch_days_skips_final_unless_force(tmp_path):
    tz = ZoneInfo("Asia/Jerusalem")
    day = date(2026, 3, 1)
    _write(tmp_path, day, datetime(2026, 3, 3, 8, 0, tzinfo=tz))
    s = FakeSession()
    assert fetch_days(s, [day], CFG, raw_dir=tmp_path, sleep=no_sleep, log=lambda m: None) == (0, 1)
    assert s.calls == []
    assert fetch_days(s, [day], CFG, force=True, raw_dir=tmp_path, sleep=no_sleep, log=lambda m: None) == (1, 0)
    assert len(s.calls) == len(GarminSession.SECTIONS)


def test_corrupt_cache_is_refetched(tmp_path):
    (tmp_path / "2026-03-01.json").write_text("{not json", encoding="utf-8")
    assert not is_cached_final(date(2026, 3, 1), CFG, tmp_path)


def test_total_failure_raises_and_caches_nothing(tmp_path):
    from garmin_brief.garmin_client import RateLimited

    class Down:
        def fetch_section(self, name, day):
            raise GarminError("network down")

    class Limited:
        def fetch_section(self, name, day):
            raise RateLimited("429")

    with pytest.raises(GarminError):
        fetch_day(Down(), date(2026, 3, 1), CFG, raw_dir=tmp_path, sleep=no_sleep)
    with pytest.raises(RateLimited):
        fetch_day(Limited(), date(2026, 3, 1), CFG, raw_dir=tmp_path, sleep=no_sleep)
    assert list(tmp_path.glob("*.json")) == []


def test_notifier_config_validation(tmp_path):
    from garmin_brief.config import ConfigError, load_config
    p = tmp_path / "c.toml"
    p.write_text('timezone = "UTC"\n[notifications]\nmacos_notifier = "bogus"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="macos_notifier"):
        load_config(p)
    p.write_text('timezone = "UTC"\n', encoding="utf-8")
    assert load_config(p).macos_notifier == "osascript"

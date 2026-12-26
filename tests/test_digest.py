from datetime import date, datetime, timedelta

from garmin_brief.config import Config
from garmin_brief.digest import build_digest
from garmin_brief.freshness import evaluate
from garmin_brief.normalize import flat_metrics, normalize_day
from garmin_brief.periods import parse_day, parse_month, parse_range, parse_week
from tests.conftest import load_fixture, make_day, write_days


def run(raw_dir, cfg, now, period, fresh=None):
    return build_digest(period, cfg, fresh, raw_dir=raw_dir, now=now)


def test_normalize_full_day_values(cfg):
    day = normalize_day(load_fixture("raw_full.json"), cfg.tz)
    assert day["sleep"]["total_h"] == 7.0
    assert day["sleep"]["efficiency_pct"] == round(100 * 25200 / 27000, 1)
    assert day["sleep"]["bedtime"] == "23:10" and day["sleep"]["wake_time"] == "06:30"  # UTC+2 in March
    assert day["sleep"]["score"] == 82
    assert day["hrv"] == {"last_night_ms": 48, "weekly_avg_ms": 50, "status": "BALANCED"}
    assert day["body_battery"]["morning"] == 80
    assert day["stress"]["rest_min"] == 480.0 and day["stress"]["high_min"] == 20.0
    assert day["intensity_min"] == {"moderate": 20, "vigorous": 5}
    assert day["activities"][0]["duration_min"] == 40.0
    assert day["missing"] == []


def test_sleep_times_follow_configured_timezone():
    ny = Config(timezone="America/New_York")  # US DST began 2026-03-08, so UTC-4 on Mar 9-10
    day = normalize_day(load_fixture("raw_full.json"), ny.tz)
    assert day["sleep"]["bedtime"] == "17:10" and day["sleep"]["wake_time"] == "00:30"


def test_morning_readiness_is_first_reading_after_wake(cfg):
    # wake = 04:30 UTC; readings at 00:30 (before sleep ended), 05:00, 15:00
    day = normalize_day(load_fixture("raw_full.json"), cfg.tz)
    assert day["training_readiness"] == {"score": 72, "level": "HIGH", "latest_score": 65}


def test_sparse_day_never_crashes_and_marks_missing(cfg):
    day = normalize_day(load_fixture("raw_sparse.json"), cfg.tz)
    assert day["sleep"] is None and day["hrv"] is None
    assert day["stress"] is None            # -1 sentinels are "no data", not -1
    assert day["resting_hr"] == 58          # falls back to the resting_hr section
    assert day["steps"] == 4000
    assert day["body_battery"] is None
    assert "sleep" in day["missing"] and "hrv" in day["missing"]
    assert day["fetch_errors"] == ["hrv", "spo2"]
    assert flat_metrics(day)["sleep_h"] is None


def test_body_battery_morning_falls_back_to_series_after_wake(cfg):
    raw = load_fixture("raw_full.json")
    del raw["sections"]["stats"]["bodyBatteryAtWakeTime"]
    assert normalize_day(raw, cfg.tz)["body_battery"]["morning"] == 78


def test_everything_missing_is_fine(cfg):
    day = normalize_day({"date": "2026-03-01", "sections": {}, "errors": {}}, cfg.tz)
    assert day["sleep"] is None and day["steps"] is None
    assert all(v is None for v in flat_metrics(day).values())


def test_digest_math_and_minmax(tmp_path, cfg, now):
    steps = [1000, 2000, 3000, 6000]
    write_days(tmp_path, [make_day(date(2026, 3, 10) + timedelta(days=i), totalSteps=s) for i, s in enumerate(steps)])
    d = run(tmp_path, cfg, now, parse_range("2026-03-10", "2026-03-13"))
    s = d["summary"]["steps"]
    assert (s["avg"], s["min"], s["max"], s["sum"], s["n"]) == (3000.0, 1000, 6000, 12000.0, 4)
    assert (s["min_date"], s["max_date"]) == ("2026-03-10", "2026-03-13")
    assert d["period"]["days_with_data"] == 4


def test_baselines_exclude_the_period_and_compute_delta(tmp_path, cfg, now):
    # 30 baseline days at 1000 steps then a 3-day period at 4000
    base = [make_day(date(2026, 2, 8) + timedelta(days=i), totalSteps=1000) for i in range(30)]
    period = [make_day(date(2026, 3, 10) + timedelta(days=i), totalSteps=4000) for i in range(3)]
    # 2026-03-10 - 30 days = 2026-02-08
    write_days(tmp_path, base + period)
    d = run(tmp_path, cfg, now, parse_range("2026-03-10", "2026-03-12"))
    assert d["baselines"]["7d"]["window"] == ["2026-03-03", "2026-03-09"]
    assert d["baselines"]["30d"]["window"] == ["2026-02-08", "2026-03-09"]
    assert d["baselines"]["30d"]["metrics"]["steps"]["avg"] == 1000.0
    assert d["comparison"]["steps"]["delta_vs_7d"] == 3000.0
    assert d["comparison"]["steps"]["delta_vs_30d"] == 3000.0


def test_baseline_with_partial_history_reports_n(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 8), totalSteps=2000), make_day(date(2026, 3, 9), totalSteps=4000),
                          make_day(date(2026, 3, 10), totalSteps=9000)])
    d = run(tmp_path, cfg, now, parse_day("2026-03-10"))
    b = d["baselines"]["7d"]
    assert b["days_with_data"] == 2 and b["metrics"]["steps"] == {"avg": 3000.0, "n": 2}
    assert d["comparison"]["steps"]["delta_vs_7d"] == 6000.0


def test_missing_metric_is_skipped_in_averages_not_zeroed(tmp_path, cfg, now):
    full = make_day(date(2026, 3, 10), restingHeartRate=60)
    sparse = load_fixture("raw_sparse.json")
    sparse["date"] = "2026-03-11"
    write_days(tmp_path, [full, sparse])
    d = run(tmp_path, cfg, now, parse_range("2026-03-10", "2026-03-11"))
    assert d["summary"]["sleep_h"]["n"] == 1        # sparse day has no sleep
    assert d["summary"]["steps"]["n"] == 2
    assert d["summary"]["resting_hr"]["avg"] == 59.0  # (60 + 58) / 2
    assert "sleep" in d["days"][1]["missing"]


def test_uncached_day_is_flagged_not_fatal(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 10))])
    d = run(tmp_path, cfg, now, parse_range("2026-03-10", "2026-03-11"))
    assert d["days"][1] == {"date": "2026-03-11", "available": False}
    assert any("no cached data" in n for n in d["notes"])
    assert d["period"]["days_with_data"] == 1


def test_today_is_partial_and_daytime_totals_excluded(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 19), totalSteps=9000), make_day(date(2026, 3, 20), totalSteps=300)])
    d = run(tmp_path, cfg, now, parse_range("2026-03-19", "2026-03-20"))
    assert d["days"][1]["partial"] is True
    assert d["summary"]["steps"]["n"] == 1 and d["summary"]["steps"]["avg"] == 9000.0
    assert d["summary"]["sleep_h"]["n"] == 2        # last night's sleep is complete
    assert any("in progress" in n for n in d["notes"])


def test_period_in_future_is_clamped_to_today(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 19))])
    d = run(tmp_path, cfg, now, parse_range("2026-03-19", "2026-03-25"))
    assert d["period"]["end"] == "2026-03-20" and d["period"]["days"] == 2
    assert any("past today" in n for n in d["notes"])


def test_midnight_edge_today_rolls_over_in_local_time(tmp_path, cfg):
    # 22:30 UTC Mar 10 = 00:30 Mar 11 local, so Mar 11 is "today" (partial) and Mar 10 is complete
    late = datetime.fromisoformat("2026-03-10T22:30:00+00:00")
    write_days(tmp_path, [make_day(date(2026, 3, 10), totalSteps=8000), make_day(date(2026, 3, 11), totalSteps=100)])
    d = run(tmp_path, cfg, late, parse_range("2026-03-10", "2026-03-11"))
    assert "partial" not in d["days"][0] and d["days"][1]["partial"] is True
    assert d["summary"]["steps"]["avg"] == 8000.0


def test_week_digest_across_month_boundary(tmp_path, cfg, now):
    p = parse_week("2026-W09")  # Mon 2026-02-23 .. Sun 2026-03-01
    write_days(tmp_path, [make_day(p.start + timedelta(days=i)) for i in range(7)])
    d = run(tmp_path, cfg, now, p)
    assert d["period"]["days"] == 7 and d["period"]["start"] == "2026-02-23" and d["period"]["end"] == "2026-03-01"
    assert d["days"][-1]["date"] == "2026-03-01"


def test_month_digest_day_count(tmp_path, cfg, now):
    p = parse_month("2026-02")
    write_days(tmp_path, [make_day(date(2026, 2, 1) + timedelta(days=i)) for i in range(28)])
    d = run(tmp_path, cfg, now, p)
    assert d["period"]["days"] == 28 and d["period"]["days_with_data"] == 28


def test_freshness_block_and_line_included(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 19))])
    fresh = evaluate(datetime.fromisoformat("2026-03-20T04:00:00+02:00"), cfg, now)  # 5h old -> stale
    d = run(tmp_path, cfg, now, parse_day("2026-03-19"), fresh)
    assert d["freshness"]["stale"] is True
    assert d["freshness"]["line"] == "Last sync: 2026-03-20 04:00 (5.0 h ago)"


def test_digest_is_json_serializable_and_has_no_none(tmp_path, cfg, now):
    import json
    sparse = load_fixture("raw_sparse.json")
    write_days(tmp_path, [sparse])
    d = run(tmp_path, cfg, now, parse_day("2026-03-11"))
    text = json.dumps(d, ensure_ascii=False)
    assert "null" not in text


def test_forming_baseline_is_labelled_with_day_count(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 8), totalSteps=2000), make_day(date(2026, 3, 9), totalSteps=4000),
                          make_day(date(2026, 3, 10), totalSteps=9000)])
    d = run(tmp_path, cfg, now, parse_day("2026-03-10"))
    assert d["baselines"]["7d"]["note"] == "baseline: 2 days"
    assert d["baselines"]["30d"]["note"] == "baseline: 2 days"
    assert d["comparison"]["steps"]["baseline_7d_note"] == "baseline: 2 days"


def test_empty_baseline_is_labelled_zero_days(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 10))])
    d = run(tmp_path, cfg, now, parse_day("2026-03-10"))
    assert d["baselines"]["7d"]["note"] == "baseline: 0 days"
    assert d["comparison"]["steps"]["baseline_30d_note"] == "baseline: 0 days"
    assert "delta_vs_7d" not in d["comparison"]["steps"]


def test_full_week_baseline_has_no_note(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 3) + timedelta(days=i)) for i in range(8)])
    d = run(tmp_path, cfg, now, parse_day("2026-03-10"))
    assert "note" not in d["baselines"]["7d"]
    assert "baseline_7d_note" not in d["comparison"]["steps"]
    assert d["baselines"]["30d"]["days_with_data"] == 7 and "note" not in d["baselines"]["30d"]


def test_days_without_device_data_do_not_pollute_baselines_or_stats(tmp_path, cfg, now):
    empty = {"date": "2026-03-09", "fetched_at": "2026-03-10T08:00:00+02:00", "errors": {},
             "sections": {"stats": {"totalSteps": 0}, "activities": []}}
    write_days(tmp_path, [empty, make_day(date(2026, 3, 10), totalSteps=5000)])
    d = run(tmp_path, cfg, now, parse_day("2026-03-10"))
    assert d["baselines"]["7d"]["days_with_data"] == 0           # the empty day is not a baseline day
    assert d["baselines"]["7d"]["note"] == "baseline: 0 days"
    assert "activity_count" not in d["baselines"]["7d"]["metrics"]
    d2 = run(tmp_path, cfg, now, parse_range("2026-03-09", "2026-03-10"))
    assert d2["summary"]["activity_count"]["n"] == 1             # empty day not counted as "0 activities"


def test_baseline_reports_the_dates_it_is_really_built_from(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 6)), make_day(date(2026, 3, 8)), make_day(date(2026, 3, 10))])
    d = run(tmp_path, cfg, now, parse_day("2026-03-10"))
    b = d["baselines"]["7d"]
    assert (b["days_with_data"], b["data_from"], b["data_to"]) == (2, "2026-03-06", "2026-03-08")


def test_period_days_with_data_counts_device_data_not_cache_files(tmp_path, cfg, now):
    empty = {"date": "2026-03-09", "fetched_at": "2026-03-10T08:00:00+02:00", "errors": {},
             "sections": {"stats": {"totalSteps": 0}, "activities": []}}
    write_days(tmp_path, [empty, make_day(date(2026, 3, 10))])
    d = run(tmp_path, cfg, now, parse_range("2026-03-09", "2026-03-10"))
    assert d["period"]["days"] == 2 and d["period"]["days_with_data"] == 1
    assert any("device reported no data on: 2026-03-09" in n for n in d["notes"])


def test_single_day_baseline_label_is_singular(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 9)), make_day(date(2026, 3, 10))])
    d = run(tmp_path, cfg, now, parse_day("2026-03-10"))
    assert d["baselines"]["7d"]["note"] == "baseline: 1 day"


def test_in_progress_day_does_not_feed_readiness_or_resting_hr_stats(tmp_path, cfg, now):
    write_days(tmp_path, [make_day(date(2026, 3, 19), restingHeartRate=60), make_day(date(2026, 3, 20), restingHeartRate=90)])
    d = run(tmp_path, cfg, now, parse_range("2026-03-19", "2026-03-20"))
    assert d["summary"]["resting_hr"]["n"] == 1 and d["summary"]["resting_hr"]["avg"] == 60.0
    assert d["summary"]["training_readiness"]["n"] == 1
    assert d["days"][1]["resting_hr"] == 90                      # still visible in the day itself


def test_readiness_is_unavailable_when_no_sleep_so_no_wake_time(cfg):
    raw = load_fixture("raw_full.json")
    raw["sections"]["sleep"] = {"dailySleepDTO": {"sleepTimeSeconds": None}}
    assert normalize_day(raw, cfg.tz)["training_readiness"] is None

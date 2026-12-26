from datetime import datetime, timedelta, timezone

from garmin_brief.config import Config
from garmin_brief.freshness import evaluate, save

CFG = Config(timezone="Asia/Jerusalem", stale_after_hours=3.0)
NOW = datetime(2026, 3, 10, 6, 0, tzinfo=timezone.utc)


def test_fresh_within_threshold():
    f = evaluate(NOW - timedelta(hours=1), CFG, NOW)
    assert f.known and not f.stale
    assert f.notification_hint("en") is None


def test_exactly_threshold_is_not_stale_but_just_over_is():
    assert not evaluate(NOW - timedelta(hours=3), CFG, NOW).stale
    assert evaluate(NOW - timedelta(hours=3, minutes=1), CFG, NOW).stale


def test_stale_hint_in_both_languages():
    f = evaluate(NOW - timedelta(hours=5), CFG, NOW)
    assert f.notification_hint("en") == "Open Garmin Connect on your phone to sync"
    assert "Garmin Connect" in f.notification_hint("he")


def test_unknown_sync_is_not_stale_and_says_unknown():
    f = evaluate(None, CFG, NOW)
    assert not f.known and not f.stale
    assert f.notification_hint("en") is None
    assert "unknown" in f.line("en")


def test_last_sync_shown_in_local_timezone():
    f = evaluate(datetime(2026, 3, 10, 4, 30, tzinfo=timezone.utc), CFG, NOW)  # UTC+2 in March
    assert "2026-03-10 06:30" in f.line("en")
    assert "1.5 h ago" in f.line("en")


def test_future_sync_clamped_not_negative():
    f = evaluate(NOW + timedelta(minutes=5), CFG, NOW)
    assert f.age_hours == 0.0 and not f.stale


def test_save_roundtrip(tmp_path):
    import json
    p = tmp_path / "s.json"
    save(evaluate(NOW - timedelta(hours=4), CFG, NOW), p)
    assert json.loads(p.read_text(encoding="utf-8"))["stale"] is True


def test_hebrew_line_is_natural_hebrew():
    f = evaluate(NOW - timedelta(minutes=23), CFG, NOW)
    assert f.line("he").endswith("(לפני 23 דקות)")
    assert evaluate(NOW - timedelta(minutes=1), CFG, NOW).line("he").endswith("(לפני דקה)")
    assert evaluate(NOW - timedelta(hours=5), CFG, NOW).line("he").endswith("(לפני 5.0 שעות)")
    assert evaluate(NOW - timedelta(hours=72), CFG, NOW).line("he").endswith("(לפני 3.0 ימים)")


def test_under_a_minute_reads_as_just_now():
    f = evaluate(NOW - timedelta(seconds=20), CFG, NOW)
    assert f.line("en").endswith("(just now)") and f.line("he").endswith("(ממש עכשיו)")

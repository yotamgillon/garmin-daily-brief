import subprocess
import sys
from pathlib import Path

import pytest

from garmin_brief import doctor as d
from garmin_brief import garmin_client as gcl
from garmin_brief import setup_wizard as sw
from garmin_brief.config import Config, load_config
from garmin_brief.platform.base import Notification, NotifyError, ScheduleStatus
from tests.conftest import make_day, write_days

EXAMPLE = Path(__file__).resolve().parent.parent / "config.example.toml"


# --- setup wizard ---------------------------------------------------------------------------------

def answers(**kw):
    base = dict(name="Dana", language="he", timezone="Asia/Jerusalem", sleep_goal_hours=7.5, morning_time="09:45")
    base.update(kw)
    return sw.Answers(**base)


def test_rendered_config_loads_and_keeps_comments(tmp_path):
    text = sw.render_config(EXAMPLE.read_text(encoding="utf-8"), answers())
    p = tmp_path / "config.toml"
    p.write_text(text, encoding="utf-8")
    cfg = load_config(p)
    assert (cfg.name, cfg.language, cfg.timezone, cfg.sleep_goal_hours, cfg.morning_time) == ("Dana", "he", "Asia/Jerusalem", 7.5, "09:45")
    assert "# local time, HH:MM" in text and "[freshness]" in text           # template comments/sections survive
    assert cfg.sleep_retry_count == 3 and cfg.stale_after_hours == 3.0      # untouched defaults


def test_time_is_only_replaced_inside_morning_section():
    text = sw.render_config("time = \"01:00\"\n[morning]\ntime = \"07:30\"  # x\n", answers(morning_time="10:15"))
    assert text.splitlines()[0] == 'time = "01:00"' and 'time = "10:15"  # x' in text


def test_name_with_quotes_and_hebrew_stays_valid_toml(tmp_path):
    text = sw.render_config(EXAMPLE.read_text(encoding="utf-8"), answers(name='ד"ר "דנה" \\ O\'Neil'))
    p = tmp_path / "c.toml"
    p.write_text(text, encoding="utf-8")
    assert load_config(p).name == 'ד"ר "דנה" \\ O\'Neil'


def test_collect_answers_reprompts_until_valid_and_uses_defaults():
    replies = iter(["", "fr", "en", "", "25:00", "08:15", "", ""])   # name, language(x2), tz default, time(x2), goal
    said = []
    got = sw.collect_answers(lambda prompt, default: next(replies), {}, said.append)
    assert (got.language, got.morning_time, got.sleep_goal_hours) == ("en", "08:15", 8.0)
    assert len(said) == 2 and "Not valid" in said[0]


def test_collect_answers_uses_flags_without_prompting_and_rejects_bad_flags():
    def no_prompt(prompt, default):
        raise AssertionError("should not prompt")
    got = sw.collect_answers(no_prompt, {"name": "A", "language": "he", "timezone": "UTC", "time": "06:00", "sleep_goal": "7"})
    assert got == sw.Answers("A", "he", "UTC", 7.0, "06:00")
    with pytest.raises(ValueError, match="--time"):
        sw.collect_answers(no_prompt, {"name": "A", "language": "he", "timezone": "UTC", "time": "6am", "sleep_goal": "7"})


def test_detect_timezone_returns_valid_iana_or_none():
    tz = sw.detect_timezone()
    assert tz is None or sw._valid_tz(tz)


# --- doctor ---------------------------------------------------------------------------------------

CFG = Config(timezone="Asia/Jerusalem", morning_time="09:45")


def test_python_and_uv_checks(monkeypatch):
    assert d.check_python().status == d.OK
    assert d.check_uv(lambda n: "/bin/uv").status == d.OK
    c = d.check_uv(lambda n: None)
    assert c.status == d.WARN and "astral.sh" in c.fix


def test_config_check_missing_file_tells_how_to_fix(tmp_path):
    c, cfg = d.check_config(tmp_path / "nope.toml")
    assert c.status == d.FAIL and cfg is None and "setup" in c.fix


def test_login_check_reports_expired_tokens_with_login_command():
    def expired():
        raise gcl.LoginRequired("tokens expired")
    [c] = d.check_login(CFG, expired)
    assert c.status == d.FAIL and c.fix.endswith("python -m garmin_brief login")


def test_login_check_rate_limit_and_network_are_warnings_not_failures():
    def limited():
        raise gcl.RateLimited("429")
    def down():
        raise gcl.GarminError("no route")
    assert d.check_login(CFG, limited)[0].status == d.WARN
    assert d.check_login(CFG, down)[0].status == d.WARN


def test_login_check_flags_stale_sync_with_phone_hint():
    from datetime import datetime, timedelta, timezone

    class S:
        def last_sync(self):
            return datetime.now(timezone.utc) - timedelta(hours=6)
    checks = d.check_login(CFG, lambda: S())
    assert [c.status for c in checks] == [d.OK, d.WARN] and "phone" in checks[1].fix


def test_history_counts_only_days_with_device_data(tmp_path):
    empty = {"date": "2026-03-01", "fetched_at": "x", "errors": {}, "sections": {"stats": {"totalSteps": 0}, "activities": []}}
    from datetime import date, timedelta
    write_days(tmp_path, [empty] + [make_day(date(2026, 3, 2) + timedelta(days=i)) for i in range(3)])
    c = d.check_history(CFG, tmp_path)
    assert c.status == d.WARN and c.detail.startswith("3 days with data")
    write_days(tmp_path, [make_day(date(2026, 3, 10) + timedelta(days=i)) for i in range(5)])
    assert d.check_history(CFG, tmp_path).status == d.OK


def test_scheduler_check_cases():
    times = ("09:45", "10:05", "10:25", "10:45")
    ok = d.check_scheduler(CFG, lambda: ScheduleStatus(True, "daily " + ", ".join(times), "loaded", times))
    assert ok.status == d.OK
    assert d.check_scheduler(CFG, lambda: ScheduleStatus(False, detail="not installed")).status == d.WARN
    drift = d.check_scheduler(CFG, lambda: ScheduleStatus(True, "daily 07:30", "loaded", ("07:30",)))
    assert drift.status == d.WARN and "schedule install" in drift.fix
    # same first time but different retry settings than config => also drift
    old_retries = d.check_scheduler(CFG, lambda: ScheduleStatus(True, "daily 09:45", "loaded", ("09:45",)))
    assert old_retries.status == d.WARN
    # Windows only reports the start time
    assert d.check_scheduler(CFG, lambda: ScheduleStatus(True, "daily 09:45", "Status: Ready", None)).status == d.OK


def test_scheduler_check_warns_when_job_belongs_to_another_copy(tmp_path):
    times = ("09:45", "10:05", "10:25", "10:45")
    here, other = tmp_path / "mine", tmp_path / "other"
    here.mkdir(); other.mkdir()
    foreign = d.check_scheduler(CFG, lambda: ScheduleStatus(True, "daily 09:45", "loaded", times, str(other)), here)
    assert foreign.status == d.WARN and "different copy" in foreign.detail and "schedule install" in foreign.fix
    mine = d.check_scheduler(CFG, lambda: ScheduleStatus(True, "daily 09:45", "loaded", times, str(here)), here)
    assert mine.status == d.OK
    unknown = d.check_scheduler(CFG, lambda: ScheduleStatus(True, "daily 09:45", "loaded", times, None), here)
    assert unknown.status == d.OK


def test_claude_check():
    assert d.check_claude(lambda n: None).status == d.FAIL
    ok = d.check_claude(lambda n: "/x/claude", lambda *a, **k: subprocess.CompletedProcess(a, 0, "2.1 (Claude Code)\n", ""))
    assert ok.status == d.OK and "2.1" in ok.detail


def test_notification_check_success_failure_and_skip():
    sent = []
    ok = d.check_notification(CFG, True, lambda note, mode: sent.append((note, mode)) or "osascript")
    assert ok.status == d.OK and sent[0][1] == "osascript" and "osascript" in ok.detail
    def broken(note, mode):
        raise NotifyError("denied")
    assert d.check_notification(CFG, True, broken).status == d.FAIL
    assert d.check_notification(CFG, False, broken).status == d.INFO


def test_terminal_notifier_is_only_ever_informational(monkeypatch):
    monkeypatch.setattr(d.sys, "platform", "darwin")
    for installed in ("/bin/terminal-notifier", None):
        c = d.check_optional_terminal_notifier(lambda n: installed)
        assert c.status == d.INFO and "optional" in c.name.lower() and c.fix == ""
    monkeypatch.setattr(d.sys, "platform", "win32")
    assert d.check_optional_terminal_notifier(lambda n: None) is None


def test_privacy_check_flags_unignored_private_paths(tmp_path):
    (tmp_path / ".git").mkdir()
    monkey_run = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1 if cmd[-1] == "data/" else 0)
    c = d.check_privacy(root=tmp_path, run=monkey_run)
    assert c.status == d.FAIL and "data/" in c.detail
    assert d.check_privacy(root=tmp_path, run=lambda cmd, **k: subprocess.CompletedProcess(cmd, 0)).status == d.OK


def test_report_format_and_exit_code():
    checks = [d.Check("A", d.OK, "fine"), d.Check("B", d.FAIL, "broken", "do this"), d.Check("C", d.WARN, "meh")]
    text = d.format_report(checks)
    assert "[  ok] A: fine" in text and "[FAIL] B: broken" in text and "-> do this" in text
    assert "1 problem(s), 1 warning(s)" in text and d.exit_code(checks) == 1
    assert d.exit_code([d.Check("A", d.WARN, "x")]) == 0 and "All good." in d.format_report([d.Check("A", d.OK, "x")])


def test_library_logger_is_silenced_so_profile_ids_stay_out_of_logs():
    import logging
    assert logging.getLogger("garminconnect").level == logging.ERROR

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from garmin_brief.claude_runner import ClaudeError, build_command, build_prompt, load_skill_body
from garmin_brief.config import Config
from garmin_brief.garmin_client import GarminError, LoginRequired, RateLimited
from garmin_brief.morning import extract_headline, fallback_brief, run_morning
from garmin_brief.platform import macos, windows
from garmin_brief.platform.base import Notification
from tests.conftest import load_fixture

CFG = Config(timezone="Asia/Jerusalem", language="en", morning_time="09:45", sleep_retry_count=3, sleep_retry_minutes=20,
             fetch_delay_seconds=0, fetch_max_retries=0)
# triggers: 09:45, 10:05, 10:25, 10:45 (last)
T0945 = datetime.fromisoformat("2026-03-20T09:45:00+02:00")
T1005 = datetime.fromisoformat("2026-03-20T10:05:00+02:00")
T1045 = datetime.fromisoformat("2026-03-20T10:45:20+02:00")      # the last trigger, fired a few seconds late
NOW = T0945
SYNC_FRESH = NOW.astimezone(timezone.utc) - timedelta(minutes=30)


class FakeSession:
    def __init__(self, sleep_ready=True, last_sync=SYNC_FRESH, error=None):
        self.full = load_fixture("raw_full.json")["sections"]
        self.sleep_ready = sleep_ready
        self._last_sync = last_sync
        self.error = error

    def fetch_section(self, name, day):
        if self.error:
            raise self.error
        if name == "sleep" and day == "2026-03-20" and not self.sleep_ready:
            return {"dailySleepDTO": {"sleepTimeSeconds": None}}
        return copy.deepcopy(self.full.get(name, {}))

    def last_sync(self):
        return self._last_sync


class Harness:
    """One tmp workspace shared by consecutive runs, like the scheduler's successive triggers."""

    def __init__(self, tmp_path):
        self.tmp, self.sent, self.prompts = tmp_path, [], []

    def run(self, session=None, *, now=NOW, scheduled=False, cfg=CFG, claude=None, factory=None, notify=True):
        session = session or FakeSession()

        def default_claude(prompt):
            self.prompts.append(prompt)
            return "Slept 7h, steady day\n\n**Last night**\n- fine\n"

        return run_morning(
            cfg, factory or (lambda: session), scheduled=scheduled, now=now,
            notify=(lambda n: (self.sent.append(n), "fake")[1]) if notify else None,
            claude=claude or default_claude,
            raw_dir=self.tmp / "raw", reports_dir=self.tmp / "reports", logs_dir=self.tmp / "logs",
            state_path=self.tmp / "state.json", skill_body="SKILL TEXT",
        )

    @property
    def report(self):
        return self.tmp / "reports" / "2026-03-20.md"


def run(tmp_path, session=None, **kw):
    h = Harness(tmp_path)
    return h.run(session, **kw), h.sent, h


def test_manual_run_sends_immediately_report_and_headline(tmp_path):
    result, sent, h = run(tmp_path)
    assert result.status == "ok" and result.exit_code == 0 and result.sleep_synced
    text = h.report.read_text(encoding="utf-8")
    assert text.startswith("Slept 7h, steady day") and "not medical advice" in text.lower()   # disclaimer appended
    assert sent[0].message == "Slept 7h, steady day" and sent[0].open_path == h.report


def test_prompt_contains_skill_and_digest_with_both_days(tmp_path):
    _, _, h = run(tmp_path)
    prompt = h.prompts[0]
    assert "SKILL TEXT" in prompt and '"date":"2026-03-19"' in prompt and '"date":"2026-03-20"' in prompt
    assert '"freshness"' in prompt


# --- scheduled triggers --------------------------------------------------------------------------

def test_trigger_times_from_config():
    assert CFG.trigger_times() == [(9, 45), (10, 5), (10, 25), (10, 45)]
    assert Config(morning_time="23:00", sleep_retry_count=0).trigger_times() == [(23, 0)]
    assert Config(morning_time="08:00", sleep_retry_count=2, sleep_retry_minutes=0).trigger_times() == [(8, 0)]


def test_schedule_must_end_before_midnight(tmp_path):
    from garmin_brief.config import ConfigError, load_config
    p = tmp_path / "c.toml"
    p.write_text('timezone = "UTC"\n[morning]\ntime = "23:30"\nsleep_retry_count = 3\nsleep_retry_minutes = 20\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="before midnight"):
        load_config(p)


def test_early_trigger_without_sleep_waits_quietly(tmp_path):
    result, sent, h = run(tmp_path, FakeSession(sleep_ready=False), scheduled=True, now=T0945)
    assert result.status == "pending" and result.exit_code == 0 and result.attempt == 1
    assert sent == [] and h.prompts == [] and not h.report.exists()          # no notification, no Claude call, no report
    log = (tmp_path / "logs" / "morning-2026-03-20.log").read_text(encoding="utf-8")
    assert "waiting_for_sleep" in log


def test_trigger_with_sleep_sends_and_later_triggers_skip(tmp_path):
    h = Harness(tmp_path)
    first = h.run(FakeSession(sleep_ready=False), scheduled=True, now=T0945)
    second = h.run(FakeSession(sleep_ready=True), scheduled=True, now=T1005)       # sleep arrived
    assert (first.status, second.status) == ("pending", "ok") and second.sleep_synced and second.attempt == 2
    assert len(h.sent) == 1 and len(h.prompts) == 1
    third = h.run(FakeSession(sleep_ready=True), scheduled=True, now=T1005 + timedelta(minutes=20))
    assert third.status == "skipped" and len(h.sent) == 1 and len(h.prompts) == 1   # already sent today


def test_last_trigger_sends_even_without_sleep_and_says_so(tmp_path):
    h = Harness(tmp_path)
    for t in (T0945, T1005, T1005 + timedelta(minutes=20)):
        assert h.run(FakeSession(sleep_ready=False), scheduled=True, now=t).status == "pending"
    final = h.run(FakeSession(sleep_ready=False), scheduled=True, now=T1045)
    assert final.status == "ok" and not final.sleep_synced and final.report_path.exists()
    assert "has not synced yet" in h.prompts[0] and len(h.sent) == 1
    assert h.run(FakeSession(sleep_ready=False), scheduled=True, now=T1045 + timedelta(minutes=1)).status == "skipped"


def test_run_after_the_last_trigger_counts_as_final(tmp_path):
    """Mac asleep through every trigger: launchd fires once on wake, long after 10:45."""
    late = datetime.fromisoformat("2026-03-20T13:51:00+02:00")
    result, sent, h = run(tmp_path, FakeSession(sleep_ready=False), scheduled=True, now=late)
    assert result.status == "ok" and result.report_path.exists() and len(sent) == 1


def test_manual_run_without_sleep_does_not_block_later_triggers(tmp_path):
    h = Harness(tmp_path)
    assert h.run(FakeSession(sleep_ready=False), scheduled=False, now=T0945).status == "ok"   # user asked by hand
    nxt = h.run(FakeSession(sleep_ready=True), scheduled=True, now=T1005)
    assert nxt.status == "ok" and nxt.sleep_synced and len(h.sent) == 2


def test_manual_run_with_sleep_completes_the_day(tmp_path):
    h = Harness(tmp_path)
    h.run(FakeSession(sleep_ready=True), scheduled=False, now=T0945)
    assert h.run(FakeSession(sleep_ready=True), scheduled=True, now=T1005).status == "skipped"


def test_stale_sync_adds_phone_sync_hint_to_notification(tmp_path):
    old = NOW.astimezone(timezone.utc) - timedelta(hours=5)
    result, sent, _ = run(tmp_path, FakeSession(last_sync=old))
    assert result.stale
    assert sent[0].message.endswith("\nOpen Garmin Connect on your phone to sync")


def test_fresh_sync_has_no_hint(tmp_path):
    _, sent, _ = run(tmp_path)
    assert "Garmin Connect" not in sent[0].message


def test_hebrew_notification_and_report_roundtrip(tmp_path):
    cfg = Config(timezone="Asia/Jerusalem", language="he", fetch_delay_seconds=0, fetch_max_retries=0)
    old = NOW.astimezone(timezone.utc) - timedelta(hours=5)
    result, sent, _ = run(tmp_path, FakeSession(last_sync=old), cfg=cfg, claude=lambda p: "ישנת טוב, יום יציב\n\nגוף הדוח\n")
    text = result.report_path.read_text(encoding="utf-8")
    assert "יציב" in text and "מידע בלבד, לא ייעוץ רפואי." in text
    assert sent[0].title == "תדריך הבוקר של Garmin" and "לסנכרן" in sent[0].message


def test_login_expired_notifies_exact_message_and_exits_3(tmp_path):
    def expired():
        raise LoginRequired("x")
    result, sent, h = run(tmp_path, factory=expired)
    assert (result.status, result.exit_code) == ("login_expired", 3)
    assert sent[0].message == "Garmin login expired, run: python -m garmin_brief login"
    assert not (tmp_path / "reports").exists()


def test_login_expired_is_announced_once_per_day_not_at_every_trigger(tmp_path):
    h = Harness(tmp_path)

    def expired():
        raise LoginRequired("x")
    for t in (T0945, T1005, T1005 + timedelta(minutes=20), T1045):
        assert h.run(factory=expired, scheduled=True, now=t).exit_code == 3
    assert len(h.sent) == 1


def test_transient_garmin_trouble_is_quiet_until_the_last_trigger(tmp_path):
    h = Harness(tmp_path)
    early = h.run(FakeSession(error=GarminError("boom")), scheduled=True, now=T0945)
    assert early.status == "pending" and h.sent == []
    final = h.run(FakeSession(error=GarminError("boom")), scheduled=True, now=T1045)
    assert (final.status, final.exit_code) == ("error", 1) and len(h.sent) == 1
    rl = Harness(tmp_path / "rl").run(FakeSession(error=RateLimited("429")), scheduled=False)
    assert (rl.status, rl.exit_code) == ("rate_limited", 4)


def test_claude_failure_falls_back_to_plain_report(tmp_path):
    def boom(prompt):
        raise ClaudeError("claude exited with code 1")
    result, sent, h = run(tmp_path, claude=boom)
    assert result.status == "ok_fallback" and result.exit_code == 0
    assert "Claude summary unavailable" in result.report_path.read_text(encoding="utf-8")
    assert sent


def test_notification_failure_never_fails_the_job(tmp_path):
    h = Harness(tmp_path)
    result = run_morning(CFG, lambda: FakeSession(), now=NOW, notify=lambda n: (_ for _ in ()).throw(RuntimeError("no display")),
                         claude=lambda p: "Headline\n", raw_dir=tmp_path / "raw", reports_dir=tmp_path / "reports",
                         logs_dir=tmp_path / "logs", state_path=tmp_path / "s.json", skill_body="x")
    assert result.exit_code == 0 and result.report_path.exists()


def test_log_has_dates_and_status_but_no_health_values(tmp_path):
    run(tmp_path)
    lines = (tmp_path / "logs" / "morning-2026-03-20.log").read_text(encoding="utf-8").splitlines()
    log = "\n".join(line.split(" ", 1)[1] for line in lines)      # drop the timestamps: their digits are not health data
    assert "report_saved" in log and "2026-03-20" in log
    for secret in ("7.0", "steps", "8000", "Slept 7h", "score", "55"):
        assert secret not in log


def test_extract_headline_strips_markdown_and_truncates():
    assert extract_headline("\n\n## **Good** night, _steady_ day\nbody") == "Good night, steady day"
    assert len(extract_headline("x" * 300)) == 100 and extract_headline("x" * 300).endswith("…")
    assert extract_headline("") == ""


def test_fallback_brief_handles_missing_sleep():
    text = fallback_brief({"days": [{"steps": 5}, {}], "freshness": {"line": "Last sync: x"}}, "en")
    assert "Sleep not synced yet" in text and "not medical advice" in text.lower()


# --- claude runner -------------------------------------------------------------------------------

def test_claude_command_is_locked_down():
    cmd = build_command("/usr/bin/claude")
    assert cmd[:2] == ["/usr/bin/claude", "-p"]
    assert cmd[cmd.index("--tools") + 1] == ""          # no built-in tools at all
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in cmd
    assert not any(a in cmd for a in ("--allowedTools", "--dangerously-skip-permissions", "--bare"))


def test_skill_body_strips_frontmatter():
    body = load_skill_body()
    assert not body.startswith("---") and "Output format" in body


def test_prompt_is_compact_utf8_json():
    p = build_prompt({"language": "he", "x": "שלום"}, "S")
    assert '{"language":"he","x":"שלום"}' in p


# --- notifiers -----------------------------------------------------------------------------------

def test_macos_osascript_passes_text_as_arguments_not_code(monkeypatch):
    monkeypatch.setattr(macos.shutil, "which", lambda name: None)
    note = Notification('He said "hi" \\ ו', "ישנת\nline2", Path("/tmp/r.md"))
    cmd = macos.build_command(note)
    assert cmd[0] == "osascript" and cmd[-2] == 'He said "hi" \\ ו'
    assert cmd[-1].startswith("ישנת\nline2") and "/tmp/r.md" in cmd[-1]
    assert not any('He said' in part for part in cmd[:-2])   # never spliced into the script


def test_macos_defaults_to_osascript_even_when_terminal_notifier_is_installed(monkeypatch, tmp_path):
    monkeypatch.setattr(macos.shutil, "which", lambda name: "/opt/homebrew/bin/terminal-notifier")
    assert macos.build_command(Notification("T", "M", tmp_path / "r.md"))[0] == "osascript"


def test_macos_terminal_notifier_is_opt_in_with_click_to_open(monkeypatch, tmp_path):
    monkeypatch.setattr(macos.shutil, "which", lambda name: "/opt/homebrew/bin/terminal-notifier")
    cmd = macos.build_command(Notification("T", "M", tmp_path / "r.md"), use_terminal_notifier=True)
    assert cmd[0].endswith("terminal-notifier") and "-open" in cmd and cmd[cmd.index("-open") + 1].startswith("file://")


def test_windows_toast_passes_text_by_environment_only():
    note = Notification("Title ' \" $(calc)", "הודעה", Path("C:/r/2026-03-20.md"))
    cmd, env = windows.build_command(), windows.build_env(note)
    assert cmd[:4] == ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand"]
    assert env["GB_TITLE"] == "Title ' \" $(calc)" and env["GB_MESSAGE"] == "הודעה"
    import base64
    script = base64.b64decode(cmd[-1]).decode("utf-16-le")
    assert "calc" not in script and "הודעה" not in script       # user text is not in the code
    assert "GB_TITLE" in script and "activationType" in script


def test_macos_falls_back_to_osascript_when_terminal_notifier_is_not_allowed(monkeypatch):
    calls = []

    class P:
        def __init__(self, rc, err=""):
            self.returncode, self.stderr, self.stdout = rc, err, ""

    def fake_run(cmd, **kw):
        calls.append(cmd[0])
        return P(3, "Notifications are not allowed for this application") if cmd[0].endswith("terminal-notifier") else P(0)

    monkeypatch.setattr(macos.shutil, "which", lambda n: "/opt/homebrew/bin/terminal-notifier")
    monkeypatch.setattr(macos.subprocess, "run", fake_run)
    assert macos.send(Notification("T", "M", Path("/tmp/r.md")), use_terminal_notifier=True) == "osascript-fallback"
    assert calls == ["/opt/homebrew/bin/terminal-notifier", "osascript"]


def test_macos_reports_both_failures(monkeypatch):
    class P:
        returncode, stderr, stdout = 1, "boom", ""
    monkeypatch.setattr(macos.shutil, "which", lambda n: None)
    monkeypatch.setattr(macos.subprocess, "run", lambda cmd, **kw: P())
    from garmin_brief.platform.base import NotifyError
    with pytest.raises(NotifyError, match="osascript exited 1: boom"):
        macos.send(Notification("T", "M"))


def test_macos_default_send_never_touches_terminal_notifier(monkeypatch):
    calls = []

    class P:
        returncode, stderr, stdout = 0, "", ""

    monkeypatch.setattr(macos.shutil, "which", lambda n: "/opt/homebrew/bin/terminal-notifier")
    monkeypatch.setattr(macos.subprocess, "run", lambda cmd, **kw: calls.append(cmd[0]) or P())
    assert macos.send(Notification("T", "M")) == "osascript" and calls == ["osascript"]

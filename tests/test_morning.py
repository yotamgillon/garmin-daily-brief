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

CFG = Config(timezone="Asia/Jerusalem", language="en", sleep_retry_count=3, sleep_retry_minutes=20, fetch_delay_seconds=0, fetch_max_retries=0)
NOW = datetime.fromisoformat("2026-03-20T07:30:00+02:00")
SYNC_FRESH = NOW.astimezone(timezone.utc) - timedelta(minutes=30)


class FakeSession:
    def __init__(self, sleep_after_fetches=0, last_sync=SYNC_FRESH, error=None):
        self.full = load_fixture("raw_full.json")["sections"]
        self.sleep_after = sleep_after_fetches  # today's sleep appears after this many "today" fetch rounds
        self.today_rounds = 0
        self._last_sync = last_sync
        self.error = error

    def fetch_section(self, name, day):
        if self.error:
            raise self.error
        if day == "2026-03-20" and name == "stats":
            self.today_rounds += 1
        if name == "sleep" and day == "2026-03-20" and self.today_rounds <= self.sleep_after:
            return {"dailySleepDTO": {"sleepTimeSeconds": None}}
        return copy.deepcopy(self.full.get(name, {}))

    def last_sync(self):
        return self._last_sync


def run(tmp_path, session=None, claude=None, **kw):
    sent, waits = [], []
    result = run_morning(
        CFG if "cfg" not in kw else kw.pop("cfg"), session or FakeSession(), now=NOW,
        notify=lambda n: (sent.append(n), "fake")[1],
        claude=claude or (lambda prompt: "Slept 7h, steady day\n\n**Last night**\n- fine\n"),
        sleep=waits.append,
        raw_dir=tmp_path / "raw", reports_dir=tmp_path / "reports", logs_dir=tmp_path / "logs",
        skill_body="SKILL TEXT", **kw,
    )
    return result, sent, waits


def test_happy_path_saves_report_and_notifies_with_headline(tmp_path):
    result, sent, waits = run(tmp_path)
    assert result.status == "ok" and result.exit_code == 0 and result.sleep_synced and waits == []
    report = tmp_path / "reports" / "2026-03-20.md"
    assert result.report_path == report
    text = report.read_text(encoding="utf-8")
    assert text.startswith("Slept 7h, steady day") and "not medical advice" in text.lower()  # disclaimer appended
    assert sent[0].message == "Slept 7h, steady day" and sent[0].open_path == report


def test_prompt_contains_skill_and_digest_with_both_days(tmp_path):
    seen = []
    run(tmp_path, claude=lambda p: seen.append(p) or "Headline\n")
    prompt = seen[0]
    assert "SKILL TEXT" in prompt and '"date":"2026-03-19"' in prompt and '"date":"2026-03-20"' in prompt
    assert '"freshness"' in prompt


def test_waits_and_retries_when_sleep_not_synced_then_succeeds(tmp_path):
    result, sent, waits = run(tmp_path, session=FakeSession(sleep_after_fetches=2))
    assert result.sleep_synced and result.retries == 2
    assert waits == [20 * 60, 20 * 60]          # configured delay, between retries


def test_gives_up_after_configured_retries_and_says_sleep_not_synced(tmp_path):
    seen = []
    result, sent, waits = run(tmp_path, session=FakeSession(sleep_after_fetches=99), claude=lambda p: seen.append(p) or "Headline\n")
    assert not result.sleep_synced and result.retries == 3 and len(waits) == 3
    assert "has not synced yet" in seen[0]
    assert result.status == "ok" and result.report_path.exists()   # brief still sent


def test_retry_settings_come_from_config(tmp_path):
    cfg = Config(timezone="Asia/Jerusalem", sleep_retry_count=1, sleep_retry_minutes=5, fetch_delay_seconds=0, fetch_max_retries=0)
    result, _, waits = run(tmp_path, session=FakeSession(sleep_after_fetches=99), cfg=cfg)
    assert waits == [300] and result.retries == 1


def test_retries_can_be_disabled(tmp_path):
    result, _, waits = run(tmp_path, session=FakeSession(sleep_after_fetches=99), retries_allowed=0)
    assert waits == [] and result.retries == 0 and not result.sleep_synced


def test_stale_sync_adds_phone_sync_hint_to_notification(tmp_path):
    old = NOW.astimezone(timezone.utc) - timedelta(hours=5)
    result, sent, _ = run(tmp_path, session=FakeSession(last_sync=old))
    assert result.stale
    assert sent[0].message.endswith("\nOpen Garmin Connect on your phone to sync")


def test_fresh_sync_has_no_hint(tmp_path):
    _, sent, _ = run(tmp_path)
    assert "Garmin Connect" not in sent[0].message


def test_hebrew_notification_and_report_roundtrip(tmp_path):
    cfg = Config(timezone="Asia/Jerusalem", language="he", fetch_delay_seconds=0, fetch_max_retries=0)
    old = NOW.astimezone(timezone.utc) - timedelta(hours=5)
    result, sent, _ = run(tmp_path, session=FakeSession(last_sync=old), cfg=cfg,
                          claude=lambda p: "ישנת טוב, יום יציב\n\nגוף הדוח\n")
    text = result.report_path.read_text(encoding="utf-8")
    assert "יציב" in text and "מידע בלבד, לא ייעוץ רפואי." in text
    assert sent[0].title == "תדריך הבוקר של Garmin" and "לסנכרן" in sent[0].message


def test_login_expired_notifies_exact_message_and_exits_3(tmp_path):
    result, sent, _ = run(tmp_path, session=FakeSession(error=LoginRequired("x")))
    assert (result.status, result.exit_code) == ("login_expired", 3)
    assert sent[0].message == "Garmin login expired, run: python -m garmin_brief login"
    assert not (tmp_path / "reports").exists()


def test_rate_limit_and_garmin_error_exit_codes(tmp_path):
    r1, s1, _ = run(tmp_path / "a", session=FakeSession(error=RateLimited("429")))
    r2, s2, _ = run(tmp_path / "b", session=FakeSession(error=GarminError("boom")))
    assert (r1.exit_code, r2.exit_code) == (4, 1) and s1 and s2


def test_claude_failure_falls_back_to_plain_report(tmp_path):
    def boom(prompt):
        raise ClaudeError("claude exited with code 1")
    result, sent, _ = run(tmp_path, claude=boom)
    assert result.status == "ok_fallback" and result.exit_code == 0
    assert "Claude summary unavailable" in result.report_path.read_text(encoding="utf-8")
    assert sent  # still notified


def test_notification_failure_never_fails_the_job(tmp_path):
    def broken(note):
        raise RuntimeError("no display")
    result = run_morning(CFG, FakeSession(), now=NOW, notify=broken, claude=lambda p: "Headline\n", sleep=lambda s: None,
                         raw_dir=tmp_path / "raw", reports_dir=tmp_path / "reports", logs_dir=tmp_path / "logs", skill_body="x")
    assert result.exit_code == 0 and result.report_path.exists()


def test_log_has_dates_and_status_but_no_health_values(tmp_path):
    run(tmp_path)
    log = (tmp_path / "logs" / "morning-2026-03-20.log").read_text(encoding="utf-8")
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

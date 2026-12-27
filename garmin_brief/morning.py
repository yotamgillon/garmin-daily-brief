"""The morning job: fetch yesterday + today, build the digest, have Claude write the
brief, save it and notify.

The scheduler triggers this at the morning time and then every `sleep_retry_minutes`
(`sleep_retry_count` more times). Each run makes ONE pass and exits, so nothing depends on
the computer staying awake between retries. Before the last trigger, a run that finds last
night's sleep not yet synced exits quietly and waits for the next trigger; the last trigger
(or any run after it, e.g. coalesced after wake) sends the brief with what exists. A manual
run (no --scheduled) always sends immediately.

Logs contain dates and status only, never health values.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from garmin_brief import freshness as fresh_mod
from garmin_brief.claude_runner import ClaudeError, build_prompt, load_skill_body, run_claude
from garmin_brief.config import DATA_DIR, LOGS_DIR, RAW_DIR, REPORTS_DIR, Config
from garmin_brief.digest import DISCLAIMER, build_digest, load_raw
from garmin_brief.fetch import fetch_days
from garmin_brief.garmin_client import GarminError, LoginRequired, RateLimited
from garmin_brief.normalize import normalize_day
from garmin_brief.periods import parse_range
from garmin_brief.platform.base import Notification

TITLES = {"en": "Garmin morning brief", "he": "תדריך הבוקר של Garmin"}
LOGIN_EXPIRED = {
    "en": "Garmin login expired, run: python -m garmin_brief login",
    "he": "ההתחברות ל-Garmin פגה. יש להריץ: python -m garmin_brief login",
}
FAILED = {"en": "Morning brief failed, see logs/", "he": "תדריך הבוקר נכשל, ראו logs/"}
RATE_LIMITED = {"en": "Garmin is rate limiting requests, will retry next time", "he": "Garmin מגבילה בקשות, הניסיון הבא יהיה בהפעלה הבאה"}
DISCLAIMER_HE = "מידע בלבד, לא ייעוץ רפואי."


class _Fail(Exception):
    """Internal: carries the exit code and notification text for a failed run."""

    def __init__(self, status: str, code: int, text: dict) -> None:
        super().__init__(status)
        self.status, self.code, self.text = status, code, text


@dataclass(frozen=True)
class MorningResult:
    status: str  # ok | ok_fallback | pending | skipped | login_expired | rate_limited | error
    exit_code: int
    report_path: Path | None = None
    headline: str | None = None
    sleep_synced: bool = False
    attempt: int = 1
    stale: bool = False


class RunLog:
    """One line per event, dates and status only."""

    def __init__(self, directory: Path, today: date) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"morning-{today.isoformat()}.log"

    def write(self, event: str, **fields: object) -> None:
        stamp = datetime.now().isoformat(timespec="seconds")
        extra = " ".join(f"{k}={v}" for k, v in fields.items())
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(f"{stamp} {event} {extra}".rstrip() + "\n")


def extract_headline(text: str, limit: int = 100) -> str:
    for line in text.splitlines():
        clean = re.sub(r"[#*_`>]+", "", line).strip()
        if clean:
            return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"
    return ""


def ensure_disclaimer(text: str, language: str) -> str:
    if "not medical advice" in text.lower() or DISCLAIMER_HE in text:
        return text
    return f"{text.rstrip()}\n\n_{DISCLAIMER if language == 'en' else DISCLAIMER_HE}_\n"


def fallback_brief(digest: dict, language: str) -> str:
    """Plain brief built in code, used when Claude is unavailable."""
    he = language == "he"
    days = digest.get("days", [])
    today = days[-1] if days else {}
    yesterday = days[0] if len(days) > 1 else {}
    parts = [("תדריך בוקר (בלי סיכום Claude)" if he else "Morning brief (Claude summary unavailable)"), ""]
    line = (digest.get("freshness") or {}).get("line")
    if line:
        parts += [line, ""]
    sleep = today.get("sleep")
    if sleep:
        parts.append(("שינה: " if he else "Sleep: ") + f"{sleep.get('total_h')} h, score {sleep.get('score')}")
    else:
        parts.append("השינה עדיין לא סונכרנה" if he else "Sleep not synced yet")
    if yesterday:
        parts.append(("אתמול: " if he else "Yesterday: ") + f"{yesterday.get('steps')} steps")
    parts += ["", DISCLAIMER_HE if he else DISCLAIMER]
    return "\n".join(parts) + "\n"


STATE_PATH = DATA_DIR / "morning_state.json"
FINAL_TOLERANCE = timedelta(seconds=90)


def read_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


def attempt_number(cfg: Config, now: datetime) -> tuple[int, int]:
    """(this attempt, total attempts) from the trigger times, for logging."""
    times = cfg.trigger_times()
    minutes_now = now.hour * 60 + now.minute
    done = sum(1 for h, m in times if h * 60 + m <= minutes_now + 1)
    return max(1, min(done, len(times))), len(times)


def is_final_attempt(cfg: Config, now: datetime) -> bool:
    """True at (or after) the last scheduled trigger of the day."""
    h, m = cfg.trigger_times()[-1]
    last = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return now >= last - FINAL_TOLERANCE


def run_morning(
    cfg: Config,
    session_factory: Callable[[], object],
    *,
    scheduled: bool = False,
    now: datetime | None = None,
    notify: Callable[[Notification], str] | None = None,
    claude: Callable[[str], str] = run_claude,
    raw_dir: Path = RAW_DIR,
    reports_dir: Path = REPORTS_DIR,
    logs_dir: Path = LOGS_DIR,
    state_path: Path = STATE_PATH,
    skill_body: str | None = None,
) -> MorningResult:
    now = (now or cfg.now()).astimezone(cfg.tz)
    today = now.date()
    yesterday = today - timedelta(days=1)
    log = RunLog(logs_dir, today)
    lang = cfg.language
    attempt, total = attempt_number(cfg, now)
    final = (not scheduled) or is_final_attempt(cfg, now)
    state = read_state(state_path)
    if state.get("date") != today.isoformat():
        state = {"date": today.isoformat()}
    log.write("start", date=today.isoformat(), mode="scheduled" if scheduled else "manual", attempt=f"{attempt}/{total}", final=final)

    if scheduled and state.get("complete"):
        log.write("skip", reason="brief already sent today")
        return MorningResult("skipped", 0, attempt=attempt)

    def send(text: str, open_path: Path | None = None) -> None:
        if notify is None:
            return
        try:
            method = notify(Notification(TITLES[lang], text, open_path))
            log.write("notified", method=method)
        except Exception as exc:  # noqa: BLE001 - a failed popup must never fail the job
            log.write("notify_failed", error=type(exc).__name__)

    def transient(kind: str, exit_code: int, text: dict) -> MorningResult:
        """Garmin/network trouble: quiet until the last trigger, then tell the user."""
        log.write(kind, final=final)
        if final:
            send(text[lang])
        return MorningResult(kind if final else "pending", exit_code, attempt=attempt)

    try:
        session = session_factory()
        fetch_days(session, [yesterday, today], cfg, raw_dir=raw_dir, log=lambda m: None, now=now)
        raw = load_raw(today, raw_dir)
        synced = bool(raw and normalize_day(raw, cfg.tz).get("sleep"))
        log.write("sleep_check", synced=synced)
        if not synced and not final:
            log.write("waiting_for_sleep", next_try_min=cfg.sleep_retry_minutes)
            fresh_mod.save(fresh_mod.evaluate(session.last_sync(), cfg, now.astimezone(timezone.utc)))
            return MorningResult("pending", 0, sleep_synced=False, attempt=attempt)
        fresh = fresh_mod.evaluate(session.last_sync(), cfg, now.astimezone(timezone.utc))
        fresh_mod.save(fresh)
    except LoginRequired:
        log.write("login_expired")
        if state.get("login_notified") != today.isoformat():   # once a day, not at every trigger
            send(LOGIN_EXPIRED[lang])
            state["login_notified"] = today.isoformat()
            write_state(state_path, state)
        return MorningResult("login_expired", 3, attempt=attempt)
    except RateLimited:
        return transient("rate_limited", 4, RATE_LIMITED)
    except GarminError as exc:
        log.write("error_kind", kind=type(exc).__name__)
        return transient("error", 1, FAILED)

    digest = build_digest(parse_range(yesterday.isoformat(), today.isoformat()), cfg, fresh, raw_dir=raw_dir, now=now)
    if not synced:
        digest.setdefault("notes", []).append("last night's sleep has not synced yet (final attempt of the morning)")
    status = "ok"
    try:
        body = skill_body if skill_body is not None else load_skill_body()
        text = claude(build_prompt(digest, body))
    except (ClaudeError, OSError) as exc:
        log.write("claude_failed", kind=type(exc).__name__)
        text = fallback_brief(digest, lang)
        status = "ok_fallback"

    text = ensure_disclaimer(text.strip() + "\n", lang)
    reports_dir.mkdir(parents=True, exist_ok=True)
    report = reports_dir / f"{today.isoformat()}.md"
    report.write_text(text, encoding="utf-8", newline="\n")
    headline = extract_headline(text)
    log.write("report_saved", path=report.name, status=status)

    message = headline
    hint = fresh.notification_hint(lang)
    if hint:
        message += f"\n{hint}"
    send(message, report)
    # Complete = nothing more to wait for: sleep arrived, or the final scheduled attempt has passed.
    state["complete"] = bool(synced or (scheduled and final))
    write_state(state_path, state)
    log.write("done", status=status, complete=state["complete"])
    return MorningResult(status, 0, report, headline, synced, attempt, fresh.stale)

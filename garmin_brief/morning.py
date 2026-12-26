"""The morning job: fetch yesterday + today, wait for last night's sleep to sync,
build the digest, have Claude write the brief, save it and notify.

Logs contain dates and status only, never health values.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from garmin_brief import freshness as fresh_mod
from garmin_brief.claude_runner import ClaudeError, build_prompt, load_skill_body, run_claude
from garmin_brief.config import LOGS_DIR, RAW_DIR, REPORTS_DIR, Config
from garmin_brief.digest import DISCLAIMER, build_digest, load_raw
from garmin_brief.fetch import fetch_day, fetch_days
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
    status: str  # ok | ok_fallback | login_expired | rate_limited | error
    exit_code: int
    report_path: Path | None = None
    headline: str | None = None
    sleep_synced: bool = False
    retries: int = 0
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


def run_morning(
    cfg: Config,
    session,
    *,
    now: datetime | None = None,
    notify: Callable[[Notification], str] | None = None,
    claude: Callable[[str], str] = run_claude,
    sleep: Callable[[float], None] = time.sleep,
    raw_dir: Path = RAW_DIR,
    reports_dir: Path = REPORTS_DIR,
    logs_dir: Path = LOGS_DIR,
    skill_body: str | None = None,
    retries_allowed: int | None = None,
) -> MorningResult:
    now = (now or cfg.now()).astimezone(cfg.tz)
    today = now.date()
    yesterday = today - timedelta(days=1)
    log = RunLog(logs_dir, today)
    lang = cfg.language
    max_retries = cfg.sleep_retry_count if retries_allowed is None else retries_allowed
    log.write("start", date=today.isoformat())

    def send(text: str, open_path: Path | None = None) -> None:
        if notify is None:
            return
        try:
            method = notify(Notification(TITLES[lang], text, open_path))
            log.write("notified", method=method)
        except Exception as exc:  # noqa: BLE001 - a failed popup must never fail the job
            log.write("notify_failed", error=type(exc).__name__)

    try:
        fetch_days(session, [yesterday, today], cfg, raw_dir=raw_dir, log=lambda m: None)

        def sleep_synced() -> bool:
            raw = load_raw(today, raw_dir)
            return bool(raw and normalize_day(raw, cfg.tz).get("sleep"))

        retries = 0
        while not sleep_synced() and retries < max_retries:
            log.write("sleep_not_synced", retry=retries + 1, wait_min=cfg.sleep_retry_minutes)
            sleep(cfg.sleep_retry_minutes * 60)
            retries += 1
            fetch_day(session, today, cfg, raw_dir=raw_dir)
        synced = sleep_synced()
        log.write("sleep_check", synced=synced, retries=retries)

        fresh = fresh_mod.evaluate(session.last_sync(), cfg, now.astimezone(timezone.utc))
        fresh_mod.save(fresh)
    except LoginRequired:
        log.write("login_expired")
        send(LOGIN_EXPIRED[lang])
        return MorningResult("login_expired", 3, retries=0)
    except RateLimited:
        log.write("rate_limited")
        send(RATE_LIMITED[lang])
        return MorningResult("rate_limited", 4)
    except GarminError as exc:
        log.write("error", kind=type(exc).__name__)
        send(FAILED[lang])
        return MorningResult("error", 1)

    digest = build_digest(parse_range(yesterday.isoformat(), today.isoformat()), cfg, fresh, raw_dir=raw_dir, now=now)
    if not synced:
        digest.setdefault("notes", []).append(
            f"last night's sleep has not synced yet (checked {retries + 1} time(s))"
        )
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
    log.write("done", status=status)
    return MorningResult(status, 0, report, headline, synced, retries, fresh.stale)

"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from garmin_brief import freshness
from garmin_brief import garmin_client as gcl
from garmin_brief.config import ConfigError, load_config
from garmin_brief.backfill import DEFAULT_DAYS, backfill
from garmin_brief.digest import build_digest
from garmin_brief.fetch import date_range, fetch_days, period_days_to_fetch
from garmin_brief.platform.base import ScheduleError
from garmin_brief.periods import PeriodError, parse_day, parse_last, parse_month, parse_range, parse_week, resolve_keyword

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_LOGIN_NEEDED = 3
EXIT_RATE_LIMITED = 4
EXIT_CONFIG = 5

LOGIN_HINT = "Garmin login needed. Run this yourself in your terminal:\n  python -m garmin_brief login"


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date {value!r}, expected YYYY-MM-DD") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="garmin_brief", description="Garmin daily brief")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="Interactive Garmin login (MFA supported). Run it yourself.")

    fetch = sub.add_parser("fetch", help="Pull raw data into data/raw/")
    fetch.add_argument("--date", type=_parse_date, help="single day, YYYY-MM-DD")
    fetch.add_argument("--from", dest="start", type=_parse_date, help="range start")
    fetch.add_argument("--to", dest="end", type=_parse_date, help="range end")
    fetch.add_argument("--force", action="store_true", help="refetch cached days")

    digest = sub.add_parser("digest", help="Compact JSON digest for an LLM to read")
    group = digest.add_mutually_exclusive_group(required=True)
    group.add_argument("--day", metavar="YYYY-MM-DD|today|yesterday")
    group.add_argument("--week", metavar="YYYY-Www|this|last")
    group.add_argument("--month", metavar="YYYY-MM|this|last")
    group.add_argument("--last", type=int, metavar="N", help="the last N complete days, ending yesterday")
    group.add_argument("--from", dest="start", metavar="YYYY-MM-DD", help="range start (needs --to)")
    digest.add_argument("--to", dest="end", metavar="YYYY-MM-DD", help="range end")
    digest.add_argument("--no-fetch", action="store_true", help="use cached data only (no Garmin access)")
    digest.add_argument("--pretty", action="store_true", help="indented JSON")

    bf = sub.add_parser("backfill", help="Download recent history once, to form baselines")
    bf.add_argument("--days", type=int, default=DEFAULT_DAYS, help=f"days back from yesterday (default {DEFAULT_DAYS})")

    mo = sub.add_parser("morning", help="Fetch, summarize with headless Claude, save the report, notify")
    mo.add_argument("--no-notify", action="store_true", help="skip the desktop notification")
    mo.add_argument("--scheduled", action="store_true",
                    help="run as one scheduler trigger: wait quietly for sleep data until the last trigger of the morning")
    mo.add_argument("--date", type=_parse_date, help="pretend today is this date (testing)")
    mo.add_argument("--at", metavar="HH:MM", help="with --date: pretend the time of day is this (default 12:00)")

    sch = sub.add_parser("schedule", help="Manage the daily morning job")
    sch.add_argument("action", choices=["install", "remove", "status"])

    su = sub.add_parser("setup", help="Create config.toml, download history once, install the morning job")
    su.add_argument("--reconfigure", action="store_true", help="ask the questions again even if config.toml exists")
    su.add_argument("--name"); su.add_argument("--language"); su.add_argument("--timezone")
    su.add_argument("--time", help="morning brief time HH:MM"); su.add_argument("--sleep-goal")
    su.add_argument("--yes", action="store_true", help="accept the defaults for yes/no questions")
    su.add_argument("--no-schedule", action="store_true", help="do not install the scheduled job")
    su.add_argument("--no-backfill", action="store_true", help="do not download history")

    doc = sub.add_parser("doctor", help="Check that everything works and say what to fix")
    doc.add_argument("--no-notify", action="store_true", help="do not send a test notification")

    sub.add_parser("sync-status", help="Show when the band last synced to Garmin Connect")
    return parser


def cmd_login() -> int:
    gcl.interactive_login()
    print("Login OK. Tokens saved to ~/.garminconnect (your password was not stored).")
    from garmin_brief.backfill import has_history

    if sys.stdin.isatty() and not has_history() and _yes("Download the last 30 days of history now, for baselines? (takes a few minutes)", False):
        cfg = load_config()
        res = backfill(gcl.GarminSession.from_tokens(), cfg, log=lambda m: print(m, flush=True))
        print(f"History ready: {res.fetched} fetched, {res.from_cache} cached.")
    return EXIT_OK


def cmd_fetch(args: argparse.Namespace) -> int:
    if args.date and (args.start or args.end):
        print("Use either --date or --from/--to, not both.", file=sys.stderr)
        return EXIT_ERROR
    if args.date:
        days = [args.date]
    elif args.start and args.end:
        days = date_range(args.start, args.end)
    else:
        print("Give --date YYYY-MM-DD, or both --from and --to.", file=sys.stderr)
        return EXIT_ERROR

    cfg = load_config()
    session = gcl.GarminSession.from_tokens()
    fetched, skipped = fetch_days(session, days, cfg, force=args.force)
    print(f"done: {fetched} fetched, {skipped} already cached")
    _report_freshness(session, cfg)
    return EXIT_OK


def _report_freshness(session: gcl.GarminSession, cfg, out=None) -> freshness.Freshness:
    out = out or sys.stdout
    fresh = freshness.evaluate(session.last_sync(), cfg)
    freshness.save(fresh)
    print(fresh.line(cfg.language), file=out)
    hint = fresh.notification_hint(cfg.language)
    if hint:
        print(f"Data may be stale: {hint}.", file=out)
    return fresh


def cmd_digest(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.day:
        period = parse_day(resolve_keyword("day", args.day, cfg))
    elif args.week:
        period = parse_week(resolve_keyword("week", args.week, cfg))
    elif args.month:
        period = parse_month(resolve_keyword("month", args.month, cfg))
    elif args.last is not None:
        period = parse_last(args.last, cfg)
    else:
        if not args.end:
            print("--from needs --to.", file=sys.stderr)
            return EXIT_ERROR
        period = parse_range(args.start, args.end)

    today = cfg.today()
    fresh = None
    if not args.no_fetch:
        # Only the requested period. Baselines use whatever is cached; history is `backfill`'s job.
        missing = period_days_to_fetch(period.start, period.end, today, cfg)
        if missing:
            session = gcl.GarminSession.from_tokens()
            print(f"fetching {len(missing)} day(s) from Garmin...", file=sys.stderr)
            fetch_days(session, missing, cfg, log=lambda m: print(m, file=sys.stderr))
            fresh = _report_freshness(session, cfg, out=sys.stderr)
    if fresh is None:
        fresh = freshness.load(cfg)

    digest = build_digest(period, cfg, fresh)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(digest, ensure_ascii=False, indent=2 if args.pretty else None, separators=None if args.pretty else (",", ":")))
    return EXIT_OK


def cmd_backfill(args: argparse.Namespace) -> int:
    if args.days < 1:
        print("--days must be at least 1.", file=sys.stderr)
        return EXIT_ERROR
    cfg = load_config()
    session = gcl.GarminSession.from_tokens()
    res = backfill(session, cfg, days=args.days, log=lambda m: print(m, flush=True))
    print(f"done: {res.fetched} fetched, {res.from_cache} already cached, {res.empty_days} without device data")
    if res.oldest_with_data:
        print(f"history with data starts {res.oldest_with_data.isoformat()}")
    _report_freshness(session, cfg)
    return EXIT_OK


def cmd_morning(args: argparse.Namespace) -> int:
    from datetime import datetime, time as dtime

    from garmin_brief.morning import run_morning
    from garmin_brief.platform import notify

    cfg = load_config()
    now = None
    if args.date:
        hh, mm = (int(x) for x in (args.at or "12:00").split(":"))
        now = datetime.combine(args.date, dtime(hh, mm), cfg.tz)
    result = run_morning(
        cfg, gcl.GarminSession.from_tokens,
        scheduled=args.scheduled, now=now,
        notify=None if args.no_notify else (lambda n: notify(n, cfg.macos_notifier)),
    )
    if result.report_path:
        print(f"report: {result.report_path}")
        print(f"headline: {result.headline}")
    print(f"status: {result.status} (sleep synced: {result.sleep_synced}, attempt {result.attempt})")
    return result.exit_code


def cmd_schedule(args: argparse.Namespace) -> int:
    from garmin_brief.platform import install_schedule, remove_schedule, schedule_status
    from garmin_brief.schedule import make_job_spec

    if args.action == "install":
        cfg = load_config()
        spec = make_job_spec(cfg)
        where = install_schedule(spec)
        print(f"Installed: morning brief {spec.schedule_text} ({cfg.timezone}).\n  {where}")
        if len(spec.times) > 1:
            print("  (the later times only act if last night's sleep has not synced yet; the last one sends the brief regardless)")
        print(f"To change the time, edit [morning] time in config.toml and run: python -m garmin_brief schedule install")
        if spec.claude_path is None:
            print("Warning: the `claude` CLI was not found on PATH, so briefs will use the plain fallback summary.")
    elif args.action == "remove":
        print("Removed the morning job." if remove_schedule() else "No morning job was installed.")
    else:
        st = schedule_status()
        print(f"installed: {st.installed}" + (f"\nschedule: {st.schedule}" if st.schedule else "") + (f"\n{st.detail}" if st.detail else ""))
    return EXIT_OK


def _yes(prompt: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    try:
        return input(f"{prompt} [Y/n]: ").strip().lower() in ("", "y", "yes")
    except EOFError:
        return False


def cmd_setup(args: argparse.Namespace) -> int:
    from garmin_brief import setup_wizard as sw
    from garmin_brief.backfill import has_history
    from garmin_brief.config import CONFIG_PATH
    from garmin_brief.platform import install_schedule
    from garmin_brief.schedule import make_job_spec

    if CONFIG_PATH.exists() and not args.reconfigure:
        print(f"Keeping existing {CONFIG_PATH.name} (use --reconfigure to change it).")
    else:
        preset = {"name": args.name, "language": args.language, "timezone": args.timezone, "time": args.time, "sleep_goal": args.sleep_goal}
        try:
            answers = sw.collect_answers(lambda prompt, default: input(prompt), preset)
        except EOFError:
            print("Setup needs an interactive terminal (or pass --language/--timezone/--time/--sleep-goal).", file=sys.stderr)
            return EXIT_ERROR
        sw.write_config(answers)
        print(f"Wrote {CONFIG_PATH.name}.")
    cfg = load_config()

    tokens = (gcl.TOKEN_DIR / "garmin_tokens.json").exists()
    if not tokens:
        print("\nNot logged in to Garmin yet. Run this yourself in your terminal (it offers to download your history):\n  python -m garmin_brief login")
    elif not args.no_backfill and not has_history():
        if _yes("Download the last 30 days of history now, for baselines? (takes a few minutes)", args.yes):
            try:
                res = backfill(gcl.GarminSession.from_tokens(), cfg, log=lambda m: print(m, flush=True))
                print(f"History ready: {res.fetched} fetched, {res.from_cache} cached.")
            except gcl.LoginRequired:
                print(LOGIN_HINT)

    if not args.no_schedule and _yes(f"Install the daily morning brief at {cfg.morning_time}?", args.yes):
        spec = make_job_spec(cfg)
        print(f"Installed: {install_schedule(spec)}")
    print("\nNext: python -m garmin_brief doctor")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    from garmin_brief.doctor import exit_code, format_report, run_doctor

    checks = run_doctor(send_notification=not args.no_notify)
    print(format_report(checks))
    return exit_code(checks)


def cmd_sync_status() -> int:
    cfg = load_config()
    _report_freshness(gcl.GarminSession.from_tokens(), cfg)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "login":
            return cmd_login()
        if args.command == "fetch":
            return cmd_fetch(args)
        if args.command == "setup":
            return cmd_setup(args)
        if args.command == "doctor":
            return cmd_doctor(args)
        if args.command == "schedule":
            return cmd_schedule(args)
        if args.command == "morning":
            return cmd_morning(args)
        if args.command == "backfill":
            return cmd_backfill(args)
        if args.command == "digest":
            return cmd_digest(args)
        if args.command == "sync-status":
            return cmd_sync_status()
    except gcl.LoginRequired as exc:
        print(f"{exc}\n{LOGIN_HINT}", file=sys.stderr)
        return EXIT_LOGIN_NEEDED
    except gcl.RateLimited as exc:
        print(f"Garmin rate limit: {exc}\nWait a while and try again.", file=sys.stderr)
        return EXIT_RATE_LIMITED
    except ConfigError as exc:
        print(f"Config problem: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except (gcl.GarminError, PeriodError, ScheduleError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK

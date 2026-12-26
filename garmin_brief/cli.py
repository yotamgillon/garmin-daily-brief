"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta

from garmin_brief import freshness
from garmin_brief import garmin_client as gcl
from garmin_brief.config import ConfigError, load_config
from garmin_brief.digest import BASELINE_WINDOWS, build_digest
from garmin_brief.fetch import date_range, fetch_days, is_cached_final
from garmin_brief.periods import PeriodError, days_in, parse_day, parse_month, parse_range, parse_week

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
    group.add_argument("--day", metavar="YYYY-MM-DD")
    group.add_argument("--week", metavar="YYYY-Www")
    group.add_argument("--month", metavar="YYYY-MM")
    group.add_argument("--from", dest="start", metavar="YYYY-MM-DD", help="range start (needs --to)")
    digest.add_argument("--to", dest="end", metavar="YYYY-MM-DD", help="range end")
    digest.add_argument("--no-fetch", action="store_true", help="use cached data only (no Garmin access)")
    digest.add_argument("--pretty", action="store_true", help="indented JSON")

    sub.add_parser("sync-status", help="Show when the band last synced to Garmin Connect")
    return parser


def cmd_login() -> int:
    gcl.interactive_login()
    print("Login OK. Tokens saved to ~/.garminconnect (your password was not stored).")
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
    if args.day:
        period = parse_day(args.day)
    elif args.week:
        period = parse_week(args.week)
    elif args.month:
        period = parse_month(args.month)
    else:
        if not args.end:
            print("--from needs --to.", file=sys.stderr)
            return EXIT_ERROR
        period = parse_range(args.start, args.end)

    cfg = load_config()
    today = cfg.today()
    fresh = None
    if not args.no_fetch:
        # period days plus the longest baseline window, never beyond today
        wanted = [d for d in days_in(period.start - timedelta(days=max(BASELINE_WINDOWS)), min(period.end, today))]
        if any(not is_cached_final(d, cfg) for d in wanted):
            session = gcl.GarminSession.from_tokens()
            missing = [d for d in wanted if not is_cached_final(d, cfg)]
            print(f"fetching {len(missing)} day(s) from Garmin (first run can take a few minutes)...", file=sys.stderr)
            fetch_days(session, wanted, cfg, log=lambda m: print(m, file=sys.stderr))
            fresh = _report_freshness(session, cfg, out=sys.stderr)
    if fresh is None:
        fresh = freshness.load(cfg)

    digest = build_digest(period, cfg, fresh)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(digest, ensure_ascii=False, indent=2 if args.pretty else None, separators=None if args.pretty else (",", ":")))
    return EXIT_OK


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
    except (gcl.GarminError, PeriodError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK

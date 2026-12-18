"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from datetime import date

from garmin_brief import garmin_client as gcl
from garmin_brief.config import ConfigError, load_config
from garmin_brief.fetch import date_range, fetch_days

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
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "login":
            return cmd_login()
        if args.command == "fetch":
            return cmd_fetch(args)
    except gcl.LoginRequired as exc:
        print(f"{exc}\n{LOGIN_HINT}", file=sys.stderr)
        return EXIT_LOGIN_NEEDED
    except gcl.RateLimited as exc:
        print(f"Garmin rate limit: {exc}\nWait a while and try again.", file=sys.stderr)
        return EXIT_RATE_LIMITED
    except ConfigError as exc:
        print(f"Config problem: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except (gcl.GarminError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK

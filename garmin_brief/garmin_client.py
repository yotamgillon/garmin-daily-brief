"""Adapter around the unofficial `garminconnect` library.

This is the ONLY module that imports garminconnect. If the library changes or
breaks, a fix should only touch this file. Everything returned is plain
JSON-serializable data (dicts/lists).

Security: the password is only ever read interactively in `interactive_login`,
held in a local variable for the login call, and never written anywhere. Only
the token cache in ~/.garminconnect is persisted (by the library, mode 0600).
"""

from __future__ import annotations

import getpass
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import garminconnect as gc

TOKEN_DIR = Path.home() / ".garminconnect"

# The library logs request paths (which contain the account's profile id) on retries.
# Keep identifiers out of our logs; failures are reported through our own status lines.
logging.getLogger("garminconnect").setLevel(logging.ERROR)


class LoginRequired(Exception):
    """Tokens are missing, expired or rejected. The user must run `login`."""


class RateLimited(Exception):
    """Garmin asked us to slow down (HTTP 429)."""


class GarminError(Exception):
    """Any other Garmin/network failure."""


def _tokens_present() -> bool:
    return (TOKEN_DIR / "garmin_tokens.json").exists()


def interactive_login() -> None:
    """Prompt for credentials in the user's terminal and save tokens. Supports MFA."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise GarminError(
            "Login must be run interactively in your own terminal: python -m garmin_brief login"
        )
    email = input("Garmin email: ").strip()
    password = getpass.getpass("Garmin password (not stored): ")
    try:
        api = gc.Garmin(
            email=email,
            password=password,
            prompt_mfa=lambda: input("Garmin MFA code: ").strip(),
        )
        TOKEN_DIR.mkdir(mode=0o700, exist_ok=True)
        api.login(str(TOKEN_DIR))
    except gc.GarminConnectAuthenticationError as exc:
        raise GarminError(f"Login failed: {exc}") from exc
    except gc.GarminConnectTooManyRequestsError as exc:
        raise RateLimited("Garmin is rate limiting logins. Wait a while and try again.") from exc
    except gc.GarminConnectConnectionError as exc:
        raise GarminError(f"Could not reach Garmin: {exc}") from exc
    finally:
        password = ""  # noqa: F841 - drop the reference


class GarminSession:
    """Read-only access to Garmin Connect using cached tokens."""

    def __init__(self, api: Any) -> None:
        self._api = api

    @classmethod
    def from_tokens(cls) -> "GarminSession":
        if not _tokens_present():
            raise LoginRequired("No Garmin tokens found.")
        try:
            api = gc.Garmin()
            api.login(str(TOKEN_DIR))
        except gc.GarminConnectAuthenticationError as exc:
            raise LoginRequired(f"Garmin tokens expired or rejected: {exc}") from exc
        except gc.GarminConnectTooManyRequestsError as exc:
            raise RateLimited(str(exc)) from exc
        except gc.GarminConnectConnectionError as exc:
            raise GarminError(f"Could not reach Garmin: {exc}") from exc
        return cls(api)

    # Each entry: section name -> callable(api, "YYYY-MM-DD"). One place to
    # adjust when the library or the device changes what is available.
    SECTIONS: dict[str, Callable[[Any, str], Any]] = {
        "stats": lambda a, d: a.get_stats(d),
        "sleep": lambda a, d: a.get_sleep_data(d),
        "hrv": lambda a, d: a.get_hrv_data(d),
        "resting_hr": lambda a, d: a.get_rhr_day(d),
        "body_battery": lambda a, d: a.get_body_battery(d),
        "stress": lambda a, d: a.get_all_day_stress(d),
        "heart_rate": lambda a, d: a.get_heart_rates(d),
        "respiration": lambda a, d: a.get_respiration_data(d),
        "spo2": lambda a, d: a.get_spo2_data(d),
        "intensity_minutes": lambda a, d: a.get_intensity_minutes_data(d),
        "training_readiness": lambda a, d: a.get_training_readiness(d),
        "activities": lambda a, d: a.get_activities_by_date(d, d),
    }

    def fetch_section(self, name: str, day: str) -> Any:
        """Fetch one section for one day. Auth/rate-limit errors propagate as
        our own exceptions; everything else is raised as GarminError so the
        caller can record the section as unavailable."""
        fn = self.SECTIONS[name]
        try:
            return fn(self._api, day)
        except gc.GarminConnectAuthenticationError as exc:
            raise LoginRequired(f"Garmin tokens expired or rejected: {exc}") from exc
        except gc.GarminConnectTooManyRequestsError as exc:
            raise RateLimited(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - library raises varied types
            raise GarminError(f"{type(exc).__name__}: {exc}") from exc

    def last_sync(self) -> datetime | None:
        """UTC time of the last device upload to Garmin Connect, or None if
        Garmin does not report it. It is the last upload of ANY of the user's
        devices (Garmin's "last used device"), which is the right signal for
        "is my data fresh". We cannot trigger a sync from code."""
        try:
            info = self._api.get_device_last_used()
            millis = info.get("lastUsedDeviceUploadTime")
            if not millis:
                return None
            return datetime.fromtimestamp(int(millis) / 1000, timezone.utc)
        except gc.GarminConnectAuthenticationError as exc:
            raise LoginRequired(f"Garmin tokens expired or rejected: {exc}") from exc
        except gc.GarminConnectTooManyRequestsError as exc:
            raise RateLimited(str(exc)) from exc
        except Exception:  # noqa: BLE001 - freshness is best effort, never fatal
            return None

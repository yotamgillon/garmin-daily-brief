"""Load and validate config.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.toml"
DATA_DIR = PROJECT_ROOT / "data"
SYNC_STATUS_PATH = DATA_DIR / "sync_status.json"
RAW_DIR = DATA_DIR / "raw"
REPORTS_DIR = PROJECT_ROOT / "reports"
LOGS_DIR = PROJECT_ROOT / "logs"


class ConfigError(Exception):
    """config.toml is missing or invalid."""


@dataclass(frozen=True)
class Config:
    name: str = ""
    language: str = "en"
    timezone: str = "UTC"
    sleep_goal_hours: float = 8.0
    morning_time: str = "07:30"
    sleep_retry_count: int = 3
    sleep_retry_minutes: int = 20
    fetch_delay_seconds: float = 1.0
    fetch_max_retries: int = 3
    stale_after_hours: float = 3.0
    macos_notifier: str = "osascript"
    extra: dict = field(default_factory=dict)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def trigger_times(self) -> list[tuple[int, int]]:
        """Clock times (hour, minute) at which the scheduler runs the morning job:
        the morning time, then `sleep_retry_count` more every `sleep_retry_minutes`."""
        hour, minute = (int(part) for part in self.morning_time.split(":"))
        base = hour * 60 + minute
        step = self.sleep_retry_minutes if self.sleep_retry_minutes > 0 else 0
        count = self.sleep_retry_count if step else 0
        return [divmod(base + i * step, 60) for i in range(count + 1)]

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def today(self) -> date:
        return self.now().date()


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Read config.toml. Raises ConfigError with a fix hint if unusable."""
    if not path.exists():
        raise ConfigError(
            f"No config found at {path}. Run: python -m garmin_brief setup "
            "(or copy config.example.toml to config.toml)."
        )
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"config.toml is not valid TOML: {exc}") from exc

    morning = raw.get("morning", {})
    fetch = raw.get("fetch", {})
    cfg = Config(
        name=str(raw.get("name", "")),
        language=str(raw.get("language", "en")),
        timezone=str(raw.get("timezone", "UTC")),
        sleep_goal_hours=float(raw.get("sleep_goal_hours", 8.0)),
        morning_time=str(morning.get("time", "07:30")),
        sleep_retry_count=int(morning.get("sleep_retry_count", 3)),
        sleep_retry_minutes=int(morning.get("sleep_retry_minutes", 20)),
        fetch_delay_seconds=float(fetch.get("delay_seconds", 1.0)),
        fetch_max_retries=int(fetch.get("max_retries", 3)),
        stale_after_hours=float(raw.get("freshness", {}).get("stale_after_hours", 3.0)),
        macos_notifier=str(raw.get("notifications", {}).get("macos_notifier", "osascript")),
    )
    _validate(cfg)
    return cfg


def _validate(cfg: Config) -> None:
    if cfg.language not in ("en", "he"):
        raise ConfigError(f'language must be "en" or "he", got {cfg.language!r}')
    try:
        ZoneInfo(cfg.timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigError(f"Unknown timezone {cfg.timezone!r} (use an IANA name like Asia/Jerusalem)") from exc
    try:
        datetime.strptime(cfg.morning_time, "%H:%M")
    except ValueError as exc:
        raise ConfigError(f"morning.time must be HH:MM, got {cfg.morning_time!r}") from exc
    if cfg.macos_notifier not in ("osascript", "terminal-notifier"):
        raise ConfigError('notifications.macos_notifier must be "osascript" or "terminal-notifier"')
    if cfg.stale_after_hours <= 0:
        raise ConfigError("freshness.stale_after_hours must be > 0")
    if cfg.sleep_retry_count < 0 or cfg.sleep_retry_minutes < 0:
        raise ConfigError("sleep_retry_count and sleep_retry_minutes must be >= 0")
    h, m = (int(part) for part in cfg.morning_time.split(":"))
    last = h * 60 + m + (cfg.sleep_retry_count * cfg.sleep_retry_minutes if cfg.sleep_retry_minutes else 0)
    if last >= 24 * 60:
        raise ConfigError("the morning time plus all sleep retries must end before midnight "
                          "(lower sleep_retry_count / sleep_retry_minutes or use an earlier time)")

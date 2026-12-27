"""`setup`: create config.toml from config.example.toml, optionally download history
once, and install the scheduled job. Safe to re-run: an existing config is kept unless
the user asks to reconfigure."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from garmin_brief.config import CONFIG_PATH, PROJECT_ROOT

EXAMPLE_PATH = PROJECT_ROOT / "config.example.toml"
Ask = Callable[[str, str], str]


@dataclass
class Answers:
    name: str = ""
    language: str = "en"
    timezone: str = "UTC"
    sleep_goal_hours: float = 8.0
    morning_time: str = "07:30"


def detect_timezone() -> str | None:
    """Best-effort IANA name of the system timezone (macOS/Linux symlink; None elsewhere)."""
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return None
    match = re.search(r"zoneinfo/(.+)$", target)
    if not match:
        return None
    try:
        ZoneInfo(match.group(1))
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return match.group(1)


def _valid_language(v: str) -> bool:
    return v in ("en", "he")


def _valid_time(v: str) -> bool:
    try:
        datetime.strptime(v, "%H:%M")
        return True
    except ValueError:
        return False


def _valid_tz(v: str) -> bool:
    try:
        ZoneInfo(v)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def _valid_goal(v: str) -> bool:
    try:
        return 3 <= float(v) <= 14
    except ValueError:
        return False


def collect_answers(ask: Ask, preset: dict[str, str | None], say: Callable[[str], None] = print) -> Answers:
    """Ask for each value not already given (flags). Re-asks until valid."""
    tz_default = detect_timezone() or "UTC"
    fields = [
        ("name", "Your name (optional, used in greetings)", "", lambda v: True, "name"),
        ("language", "Language for summaries: en or he", "en", _valid_language, "language"),
        ("timezone", "Timezone (IANA name, e.g. Asia/Jerusalem)", tz_default, _valid_tz, "timezone"),
        ("morning_time", "Morning brief time, 24h HH:MM", "07:30", _valid_time, "time"),
        ("sleep_goal_hours", "Sleep goal in hours", "8", _valid_goal, "sleep_goal"),
    ]
    values: dict[str, str] = {}
    for key, prompt, default, valid, flag in fields:
        given = preset.get(flag)
        if given is not None:
            if not valid(given):
                raise ValueError(f"invalid value for --{flag.replace('_', '-')}: {given!r}")
            values[key] = given
            continue
        while True:
            answer = ask(f"{prompt} [{default}]: " if default else f"{prompt}: ", default).strip() or default
            if valid(answer):
                values[key] = answer
                break
            say(f"  Not valid: {answer!r}. Try again.")
    return Answers(values["name"], values["language"], values["timezone"], float(values["sleep_goal_hours"]), values["morning_time"])


def render_config(template: str, a: Answers) -> str:
    """Fill the example template, keeping its comments and layout."""
    replacements = {
        ("", "name"): json.dumps(a.name, ensure_ascii=False),
        ("", "language"): json.dumps(a.language),
        ("", "timezone"): json.dumps(a.timezone),
        ("", "sleep_goal_hours"): repr(a.sleep_goal_hours),
        ("morning", "time"): json.dumps(a.morning_time),
    }
    out, section = [], ""
    for line in template.splitlines():
        header = re.match(r"\s*\[(\w+)\]", line)
        if header:
            section = header.group(1)
        m = re.match(r"^(\s*)(\w+)(\s*=\s*)(\"[^\"]*\"|[^#\s]+)(.*)$", line)
        if m and (section, m.group(2)) in replacements:
            line = f"{m.group(1)}{m.group(2)}{m.group(3)}{replacements[(section, m.group(2))]}{m.group(5)}"
        out.append(line)
    return "\n".join(out) + "\n"


def write_config(a: Answers, path: Path = CONFIG_PATH, example: Path = EXAMPLE_PATH) -> None:
    path.write_text(render_config(example.read_text(encoding="utf-8"), a), encoding="utf-8", newline="\n")

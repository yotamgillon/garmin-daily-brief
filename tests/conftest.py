import copy
import json
from datetime import date, datetime
from pathlib import Path

import pytest

from garmin_brief.config import Config

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_day(day: date, **stats) -> dict:
    """Copy of the full fake day re-dated, with stats overrides (e.g. steps=...)."""
    raw = copy.deepcopy(load_fixture("raw_full.json"))
    raw["date"] = day.isoformat()
    st = raw["sections"]["stats"]
    st["calendarDate"] = day.isoformat()
    for key, value in stats.items():
        st[key] = value
    return raw


def write_days(raw_dir: Path, raws: list[dict]) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    for raw in raws:
        (raw_dir / f"{raw['date']}.json").write_text(json.dumps(raw), encoding="utf-8")


@pytest.fixture
def cfg() -> Config:
    return Config(timezone="Asia/Jerusalem", language="en", sleep_goal_hours=8.0)


@pytest.fixture
def now() -> datetime:
    # 2026-03-20 09:00 Jerusalem: everything before the 20th is a finished day
    return datetime.fromisoformat("2026-03-20T09:00:00+02:00")

"""Build the JobSpec from config and expose install/remove/status for the CLI."""

from __future__ import annotations

import shutil

from garmin_brief.config import LOGS_DIR, PROJECT_ROOT, Config
from garmin_brief.platform.base import JobSpec, ScheduleError


def make_job_spec(cfg: Config) -> JobSpec:
    uv = shutil.which("uv")
    if not uv:
        raise ScheduleError("`uv` was not found on PATH. Install it first: https://docs.astral.sh/uv/")
    hour, minute = (int(part) for part in cfg.morning_time.split(":"))
    return JobSpec(PROJECT_ROOT, uv, hour, minute, claude_path=shutil.which("claude"), logs_dir=LOGS_DIR)

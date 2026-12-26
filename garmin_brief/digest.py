"""Build the compact JSON digest an LLM reads: per-day metrics, period
statistics and comparison to the user's 7-day and 30-day baselines.

Pure function of cached raw files, config and `now`: no network here.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from garmin_brief.config import RAW_DIR, Config
from garmin_brief.freshness import Freshness
from garmin_brief.normalize import flat_metrics, has_device_data, normalize_day
from garmin_brief.periods import Period, days_in

DISCLAIMER = "Informational only, not medical advice."
BASELINE_WINDOWS = (7, 30)
MIN_BASELINE_DAYS = 7  # below this a baseline is "still forming" and is labelled
# Metrics that are incomplete while the day is still in progress.
PARTIAL_SENSITIVE = {
    "steps", "active_kcal", "intensity_min_total", "stress_avg", "stress_high_min",
    "body_battery_charged", "body_battery_drained", "activity_count", "activity_min",
    # a "so far today" reading, often taken before sleep, so not comparable to full days
    "resting_hr", "training_readiness",
}
ADDITIVE = {"steps", "active_kcal", "intensity_min_total", "activity_count", "activity_min"}


def _baseline_label(n: int) -> str:
    return f"baseline: {n} day" if n == 1 else f"baseline: {n} days"


def load_raw(day: date, raw_dir: Path = RAW_DIR) -> dict | None:
    try:
        return json.loads((raw_dir / f"{day.isoformat()}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _prune(obj: Any) -> Any:
    """Drop None values so the digest stays compact; `missing` lists what is absent."""
    if isinstance(obj, dict):
        return {k: _prune(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_prune(v) for v in obj]
    return obj


def _series(days: list[dict], today: date) -> dict[str, list[tuple[str, float]]]:
    out: dict[str, list[tuple[str, float]]] = {}
    for day in days:
        if not day.get("available", True) or not has_device_data(day):
            continue  # nothing cached, or the device reported nothing (e.g. before the band existed)
        partial = date.fromisoformat(day["date"]) >= today
        for name, value in flat_metrics(day).items():
            if value is None or (partial and name in PARTIAL_SENSITIVE):
                continue
            out.setdefault(name, []).append((day["date"], value))
    return out


def _stats(points: list[tuple[str, float]], name: str) -> dict:
    values = [v for _, v in points]
    lo = min(points, key=lambda p: p[1])
    hi = max(points, key=lambda p: p[1])
    stat = {
        "n": len(values),
        "avg": round(sum(values) / len(values), 2),
        "min": lo[1], "min_date": lo[0],
        "max": hi[1], "max_date": hi[0],
    }
    if name in ADDITIVE:
        stat["sum"] = round(sum(values), 1)
    return stat


def _baseline(start: date, window: int, cfg: Config, raw_dir: Path, today: date) -> dict:
    """Average of each metric over the `window` days BEFORE the period starts."""
    b_start, b_end = start - timedelta(days=window), start - timedelta(days=1)
    days = []
    for d in days_in(b_start, b_end):
        raw = load_raw(d, raw_dir)
        if raw:
            day = normalize_day(raw, cfg.tz)
            if has_device_data(day):
                days.append(day)
    series = _series(days, today)
    result = {
        "window": [b_start.isoformat(), b_end.isoformat()],
        "days_with_data": len(days),
        "data_from": days[0]["date"] if days else None,
        "data_to": days[-1]["date"] if days else None,
        "metrics": {
            name: {"avg": round(sum(v for _, v in pts) / len(pts), 2), "n": len(pts)}
            for name, pts in series.items()
        },
    }
    if len(days) < MIN_BASELINE_DAYS:
        result["note"] = _baseline_label(len(days))
    return result


def build_digest(
    period: Period,
    cfg: Config,
    freshness: Freshness | None = None,
    *,
    raw_dir: Path = RAW_DIR,
    now: datetime | None = None,
) -> dict:
    now = (now or datetime.now(cfg.tz)).astimezone(cfg.tz)
    today = now.date()
    notes: list[str] = []

    last_day = min(period.end, today)
    if period.end > today:
        notes.append(f"period extends past today; only data up to {today.isoformat()} is included")
    requested = days_in(period.start, last_day) if last_day >= period.start else []

    days: list[dict] = []
    for d in requested:
        raw = load_raw(d, raw_dir)
        if raw is None:
            days.append({"date": d.isoformat(), "available": False})
            continue
        day = normalize_day(raw, cfg.tz)
        if d >= today:
            day["partial"] = True
        days.append(day)
    if today in requested:
        notes.append("today is in progress: daytime totals for today are excluded from averages")

    series = _series(days, today)
    summary = {name: _stats(pts, name) for name, pts in series.items()}
    baselines = {f"{w}d": _baseline(period.start, w, cfg, raw_dir, today) for w in BASELINE_WINDOWS}

    comparison: dict[str, dict] = {}
    for name, stat in summary.items():
        entry: dict[str, Any] = {"period_avg": stat["avg"]}
        for key, base in baselines.items():
            b = base["metrics"].get(name)
            if b:
                entry[f"baseline_{key}"] = b["avg"]
                entry[f"delta_vs_{key}"] = round(stat["avg"] - b["avg"], 2)
                if b["n"] < MIN_BASELINE_DAYS:
                    entry[f"baseline_{key}_note"] = _baseline_label(b["n"])
            elif base.get("note"):
                entry[f"baseline_{key}_note"] = base["note"]
        comparison[name] = entry

    unavailable = [d["date"] for d in days if not d.get("available", True)]
    if unavailable:
        notes.append(f"no cached data for: {', '.join(unavailable)}")
    no_device = [d["date"] for d in days if d.get("available", True) and not has_device_data(d)]
    if no_device:
        notes.append(f"device reported no data on: {', '.join(no_device)} (before the band had data, or not worn)")

    return _prune({
        "schema": 1,
        "disclaimer": DISCLAIMER,
        "period": {
            "kind": period.kind, "label": period.label,
            "start": period.start.isoformat(), "end": last_day.isoformat() if requested else period.end.isoformat(),
            "days": len(requested), "days_with_data": sum(1 for d in days if d.get("available", True) and has_device_data(d)),
        },
        "timezone": cfg.timezone,
        "language": cfg.language,
        "generated_at": now.isoformat(timespec="minutes"),
        "freshness": freshness.to_dict() | {"line": freshness.line(cfg.language)} if freshness else None,
        "sleep_goal_h": cfg.sleep_goal_hours,
        "notes": notes,
        "days": days,
        "summary": summary,
        "baselines": baselines,
        "comparison": comparison,
    })

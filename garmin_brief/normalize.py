"""Turn one raw cached day (data/raw/*.json) into compact, flat metrics.

Every metric is None when Garmin did not report it; nothing here raises on a
missing field. Sleep belongs to the day you WAKE UP on (Garmin's calendarDate),
so a day's `sleep` block is the night that ended that morning.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo


def _g(obj: Any, *path: str) -> Any:
    """Safe nested get through dicts; None if anything is missing."""
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _num(value: Any, ndigits: int = 1, *, allow_negative: bool = True) -> float | int | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not allow_negative and value < 0:  # Garmin uses -1 for "no data"
        return None
    return round(value, ndigits) if isinstance(value, float) or ndigits == 0 else value


def _minutes(seconds: Any) -> float | None:
    n = _num(seconds, 1, allow_negative=False)
    return None if n is None else round(n / 60, 1)


def _hhmm(millis: Any, tz: ZoneInfo) -> str | None:
    if not isinstance(millis, (int, float)):
        return None
    return datetime.fromtimestamp(millis / 1000, timezone.utc).astimezone(tz).strftime("%H:%M")


def normalize_sleep(raw: dict, tz: ZoneInfo) -> dict | None:
    sleep = _g(raw, "sections", "sleep") or {}
    dto = sleep.get("dailySleepDTO") if isinstance(sleep, dict) else None
    total = _g(dto, "sleepTimeSeconds")
    if not isinstance(total, (int, float)) or total <= 0:
        return None  # not synced / no sleep recorded
    awake = _num(_g(dto, "awakeSleepSeconds"), 0, allow_negative=False)
    efficiency = round(100 * total / (total + awake), 1) if awake is not None else None
    return {
        "total_h": round(total / 3600, 2),
        "deep_min": _minutes(_g(dto, "deepSleepSeconds")),
        "light_min": _minutes(_g(dto, "lightSleepSeconds")),
        "rem_min": _minutes(_g(dto, "remSleepSeconds")),
        "awake_min": _minutes(_g(dto, "awakeSleepSeconds")),
        "score": _num(_g(dto, "sleepScores", "overall", "value"), 0),
        "score_label": _g(dto, "sleepScores", "overall", "qualifierKey"),
        "efficiency_pct": efficiency,  # derived: asleep / (asleep + awake)
        "bedtime": _hhmm(_g(dto, "sleepStartTimestampGMT"), tz),
        "wake_time": _hhmm(_g(dto, "sleepEndTimestampGMT"), tz),
        "avg_hr": _num(_g(dto, "avgHeartRate")),
        "avg_stress": _num(_g(dto, "avgSleepStress"), allow_negative=False),
        "spo2_avg": _num(_g(dto, "averageSpO2Value")),
        "respiration_avg": _num(_g(dto, "averageRespirationValue")),
    }


def normalize_hrv(raw: dict) -> dict | None:
    s = _g(raw, "sections", "hrv", "hrvSummary")
    if not isinstance(s, dict):
        return None
    last = _num(s.get("lastNightAvg"), 0)
    if last is None:
        return None
    status = s.get("status")
    return {
        "last_night_ms": last,
        "weekly_avg_ms": _num(s.get("weeklyAvg"), 0),
        "status": None if status in (None, "NONE") else status,  # NONE = still onboarding
    }


def _resting_hr(raw: dict) -> int | float | None:
    value = _num(_g(raw, "sections", "stats", "restingHeartRate"), 0)
    if value is not None:
        return value
    series = _g(raw, "sections", "resting_hr", "allMetrics", "metricsMap", "WELLNESS_RESTING_HEART_RATE")
    if isinstance(series, list) and series and isinstance(series[0], dict):
        return _num(series[0].get("value"), 0)
    return None


def _body_battery(raw: dict, sleep_end_ms: Any) -> dict | None:
    stats = _g(raw, "sections", "stats") or {}
    bb_list = _g(raw, "sections", "body_battery")
    bb = bb_list[0] if isinstance(bb_list, list) and bb_list and isinstance(bb_list[0], dict) else {}
    morning = _num(stats.get("bodyBatteryAtWakeTime"), 0)
    if morning is None and isinstance(sleep_end_ms, (int, float)):
        # fall back: first reading at or after wake-up
        for point in bb.get("bodyBatteryValuesArray") or []:
            if isinstance(point, list) and len(point) >= 2 and point[0] >= sleep_end_ms and point[1] is not None:
                morning = point[1]
                break
    result = {
        "morning": morning,
        "charged": _num(stats.get("bodyBatteryChargedValue"), 0) if stats.get("bodyBatteryChargedValue") is not None else _num(bb.get("charged"), 0),
        "drained": _num(stats.get("bodyBatteryDrainedValue"), 0) if stats.get("bodyBatteryDrainedValue") is not None else _num(bb.get("drained"), 0),
        "highest": _num(stats.get("bodyBatteryHighestValue"), 0),
        "lowest": _num(stats.get("bodyBatteryLowestValue"), 0),
    }
    return result if any(v is not None for v in result.values()) else None


def _stress(raw: dict) -> dict | None:
    stats = _g(raw, "sections", "stats") or {}
    avg = _num(stats.get("averageStressLevel"), 0, allow_negative=False)
    if avg is None:
        avg = _num(_g(raw, "sections", "stress", "avgStressLevel"), 0, allow_negative=False)
    result = {
        "avg": avg,
        "max": _num(stats.get("maxStressLevel"), 0, allow_negative=False),
        "rest_min": _minutes(stats.get("restStressDuration")),
        "low_min": _minutes(stats.get("lowStressDuration")),
        "medium_min": _minutes(stats.get("mediumStressDuration")),
        "high_min": _minutes(stats.get("highStressDuration")),
    }
    return result if any(v is not None for v in result.values()) else None


def _activity(a: dict, tz: ZoneInfo) -> dict:
    return {
        "type": _g(a, "activityType", "typeKey"),
        "start": (a.get("startTimeLocal") or "")[11:16] or None,
        "duration_min": _minutes(a.get("duration")),
        "avg_hr": _num(a.get("averageHR"), 0),
        "max_hr": _num(a.get("maxHR"), 0),
        "aerobic_te": _num(a.get("aerobicTrainingEffect")),
        "anaerobic_te": _num(a.get("anaerobicTrainingEffect")),
        "calories": _num(a.get("calories"), 0),
    }


def _readiness(raw: dict, wake_ms: Any = None) -> dict | None:
    """Morning readiness = first reading at/after wake-up. None when wake-up time is unknown."""
    items = _g(raw, "sections", "training_readiness")
    if not isinstance(items, list):
        return None
    items = sorted((i for i in items if isinstance(i, dict) and i.get("score") is not None), key=lambda i: str(i.get("timestamp")))
    if not items:
        return None
    if not isinstance(wake_ms, (int, float)):
        # No sleep recorded, so no wake-up time: a "morning" reading cannot be identified
        # (the day's first reading may predate sleep). Report it as unavailable.
        return None
    wake = datetime.fromtimestamp(wake_ms / 1000, timezone.utc).replace(tzinfo=None)
    pick = items[0]
    for item in items:
        try:
            if datetime.fromisoformat(str(item["timestamp"])) >= wake:
                pick = item
                break
        except (ValueError, KeyError):
            continue
    return {
        "score": _num(pick.get("score"), 0),
        "level": pick.get("level"),
        "latest_score": _num(items[-1].get("score"), 0),
    }


def normalize_day(raw: dict, tz: ZoneInfo) -> dict:
    """Compact metrics for one day. Unavailable groups are None and listed in `missing`."""
    stats = _g(raw, "sections", "stats") or {}
    sleep = normalize_sleep(raw, tz)
    sleep_end_ms = _g(raw, "sections", "sleep", "dailySleepDTO", "sleepEndTimestampGMT")
    mod = _num(stats.get("moderateIntensityMinutes"), 0, allow_negative=False)
    vig = _num(stats.get("vigorousIntensityMinutes"), 0, allow_negative=False)
    activities_raw = _g(raw, "sections", "activities")
    activities = [_activity(a, tz) for a in activities_raw if isinstance(a, dict)] if isinstance(activities_raw, list) else None

    day = {
        "date": raw.get("date"),
        "sleep": sleep,
        "hrv": normalize_hrv(raw),
        "resting_hr": _resting_hr(raw),
        "body_battery": _body_battery(raw, sleep_end_ms),
        "stress": _stress(raw),
        "steps": _num(stats.get("totalSteps"), 0, allow_negative=False),
        "active_kcal": _num(stats.get("activeKilocalories"), 0, allow_negative=False),
        "intensity_min": {"moderate": mod, "vigorous": vig} if mod is not None or vig is not None else None,
        "spo2": {
            "avg": _num(_g(raw, "sections", "spo2", "averageSpO2")),
            "lowest": _num(_g(raw, "sections", "spo2", "lowestSpO2"), 0),
        },
        "respiration": {
            "waking_avg": _num(_g(raw, "sections", "respiration", "avgWakingRespirationValue")),
            "sleep_avg": _num(_g(raw, "sections", "respiration", "avgSleepRespirationValue")),
        },
        "training_readiness": _readiness(raw, sleep_end_ms),
        "activities": activities,
    }
    for key in ("spo2", "respiration"):
        if all(v is None for v in day[key].values()):
            day[key] = None
    day["missing"] = sorted(k for k, v in day.items() if v is None and k != "date")
    if raw.get("errors"):
        day["fetch_errors"] = sorted(raw["errors"])
    return day


def flat_metrics(day: dict) -> dict[str, float | int | None]:
    """The scalar series used for averages, min/max and baselines."""
    sleep = day.get("sleep") or {}
    hrv = day.get("hrv") or {}
    bb = day.get("body_battery") or {}
    st = day.get("stress") or {}
    im = day.get("intensity_min") or {}
    acts = day.get("activities") or []
    spo2 = day.get("spo2") or {}
    resp = day.get("respiration") or {}
    tr = day.get("training_readiness") or {}
    return {
        "sleep_h": sleep.get("total_h"),
        "deep_min": sleep.get("deep_min"),
        "light_min": sleep.get("light_min"),
        "rem_min": sleep.get("rem_min"),
        "awake_min": sleep.get("awake_min"),
        "sleep_score": sleep.get("score"),
        "sleep_efficiency_pct": sleep.get("efficiency_pct"),
        "hrv_ms": hrv.get("last_night_ms"),
        "resting_hr": day.get("resting_hr"),
        "body_battery_morning": bb.get("morning"),
        "body_battery_charged": bb.get("charged"),
        "body_battery_drained": bb.get("drained"),
        "stress_avg": st.get("avg"),
        "stress_high_min": st.get("high_min"),
        "steps": day.get("steps"),
        "active_kcal": day.get("active_kcal"),
        "intensity_min_total": (im.get("moderate") or 0) + (im.get("vigorous") or 0) if im else None,
        "spo2_avg": spo2.get("avg"),
        "respiration_sleep_avg": resp.get("sleep_avg"),
        "training_readiness": tr.get("score"),
        "activity_count": len(acts) if day.get("activities") is not None else None,
        "activity_min": round(sum(a.get("duration_min") or 0 for a in acts), 1) if day.get("activities") is not None else None,
    }


def has_device_data(day: dict) -> bool:
    """True if the device reported anything for this normalized day.
    Used to detect where a user's history begins (before the device existed
    or was worn). Steps of 0 alone do not count."""
    return bool(
        day.get("sleep") or day.get("resting_hr") or day.get("stress") or day.get("body_battery")
        or (day.get("steps") or 0) > 0
    )

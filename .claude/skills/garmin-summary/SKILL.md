---
name: garmin-summary
description: Summarize the user's Garmin data (day, night's sleep, week, month, date range, or a comparison of two periods) from natural-language requests like "summary for yesterday", "how did I sleep this week", "summary of November", "compare this month to last month". Always builds numbers from the digest command, never from memory.
allowed-tools: Bash(uv run python -m garmin_brief digest:*), Bash(uv run python -m garmin_brief sync-status), Read
---

# Garmin summary

Answer summary requests for this project's owner using ONLY the output of `digest`.

## Hard rules

- **Never run `login`. Never ask for or accept a Garmin password.** If a command exits with code 3 (or says login is needed), tell the user to run `python -m garmin_brief login` in their own terminal, then stop.
- Every number must come from the digest JSON. Never invent, estimate or recall numbers. If a value is absent, say it is unavailable (the digest omits missing values and lists them in each day's `missing`).
- Do not read `data/`, `reports/` or `logs/` files directly, and do not send data anywhere.

## 1. Pick the digest call

Run from the repo root. Prefer keywords, so you never do date math yourself:

| Request | Command |
|---|---|
| yesterday / today | `uv run python -m garmin_brief digest --day yesterday` (or `today`) |
| how I slept last night | `digest --day today` and use only the `sleep`, `hrv`, `resting_hr`, `body_battery.morning` of that day (sleep belongs to the day you wake up) |
| this week / last week | `digest --week this` / `--week last` |
| last 7 (or N) days | `digest --last 7` (complete days, ending yesterday) |
| a month | `digest --month 2026-11`, or `--month last` / `this` |
| a specific day or range | `digest --day 2026-11-03`, `digest --from 2026-11-01 --to 2026-11-14` |
| compare A to B | run two digests (A then B) and compare their `summary` averages |

`digest` fetches only missing days of the requested period. It never downloads long history. If baselines look thin, suggest `python -m garmin_brief backfill` (the user runs it).

Add `--no-fetch` only if the user is offline or asks for cached data.

## 2. Read the digest

- `freshness.line` is the "Last sync" line. `freshness.stale: true` means the band has not synced recently.
- `days[]`: per-day metrics. A day with `partial: true` is still in progress: show it but exclude it from averages and conclusions (the digest already excludes its daytime totals, resting HR and readiness from `summary`). `available: false` means no cached data.
- `summary`: per-metric `avg`, `min`/`max` with dates, `n` (days that had the metric), `sum` for additive metrics.
- `comparison`: `period_avg` vs `baseline_7d` / `baseline_30d` with `delta_vs_*`. Positive delta = above baseline. Judge direction yourself (lower resting HR is generally good, lower HRV is not).
- `baselines.*.note` / `comparison.*_note` = `baseline: N days` means the baseline has under 7 days of history.
- `notes[]`: caveats (period clamped to today, missing days). Mention anything material.

## 3. Write the summary

Language: use the digest's `language` field (`en` or `he`).

Hebrew rules:
- Natural Hebrew, short enough for one screen. Numbers and units stay as digits. Always write `Body Battery`, `HRV` and similar product terms in Latin script, never translated. The device is a band: say "המכשיר", not "השעון". `freshness.line` is already Hebrew, copy it as is.
- **Never use gendered second person** (no "ישנת", "צעדת", "אתה/את"). Use impersonal forms: "נרשמה השינה הקצרה ביותר", "כדאי לשלב", "שווה לבדוק".
- Translate the baseline label: `baseline: N days` becomes `בסיס השוואה: N ימים` (`baseline: 1 day` becomes `בסיס השוואה: יום אחד`).
- Keep numbers exactly as in the digest. When rounding, round every figure of a comparison the same way so that differences still add up.
- Describe relative changes by computing them from the digest (delta divided by baseline), not by impression. Say "the biggest drop" only for the metric with the largest relative change.

Structure, plain and direct, no fluff:

1. `freshness.line` on the first line. If stale, add: "Open Garmin Connect on your phone to sync" (Hebrew: "פתח את Garmin Connect בטלפון כדי לסנכרן") and warn that numbers may be incomplete.
2. **Headline**: one sentence on how the day / sleep / period went.
3. **Key numbers** with comparison to baseline, e.g. "resting HR 52, 3 below your 30-day average". Use only metrics that exist. Typical set: sleep (total, score, deep/REM), HRV, resting HR, Body Battery morning, stress avg, steps, active calories, intensity minutes, activities, training readiness.
4. **What stood out**: the 1-3 biggest deviations or best/worst days (use `min_date` / `max_date`).
5. **Takeaways**: one or two practical, specific suggestions.
6. Describe baseline length ONLY from `baselines.*.days_with_data` and `data_from` / `data_to` (days before the period that have device data). Never state the account's total history length in the same answer, it only creates conflicting numbers. If `baseline_7d` and `baseline_30d` are identical (same few days), say so once instead of repeating. If any baseline has a `baseline: N days` note, show that label next to the affected comparison and say it is still forming. Do not present such comparisons as established norms.
7. Last line: "Informational only, not medical advice." (Hebrew: "מידע בלבד, לא ייעוץ רפואי.")

For comparisons (A vs B): table or short list of metrics with A, B and the difference (computed only from the two digests' `summary` values), then what changed and why it might matter. Check each digest's `period.days_with_data` and `notes`: when one side has fewer days of device data (for example the period before the band had data), say how many days each side has, label the comparison `baseline: N days` and present differences as indicative only. A day with no device data is not a zero.

## 4. Errors

- Exit code 3: login needed, relay the message, stop.
- Exit code 4: Garmin rate limit, ask the user to wait and retry later.
- Exit code 5: config problem, show the message (usually: run `python -m garmin_brief setup`).

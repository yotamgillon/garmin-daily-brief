---
name: morning-brief
description: The format for the automatic morning brief: yesterday's day summary plus last night's sleep, built from a pre-computed digest. Used by the scheduled `morning` job (headless, no tools) and when the user asks to see or redo this morning's brief.
---

# Morning brief

Used by `python -m garmin_brief morning`, which runs Claude headless with NO tools and passes the digest in the prompt. Output goes to stdout and is saved by the program. Do not call tools, do not ask questions, do not add preamble or code fences.

If the user asks in a normal session to "show me this morning's brief", read the newest file in `reports/` (it is already the finished brief). To regenerate, follow the format below using `digest --from yesterday-date --to today-date`.

## Input

A digest JSON covering two days:
- `days[0]` = **yesterday** (complete). Use it for the day summary: steps, active calories, intensity minutes, stress, activities, Body Battery charged/drained. Ignore `days[0].sleep` for the "last night" section.
- `days[1]` = **today** (`partial: true`). Use ONLY its overnight data for "last night": `sleep`, `hrv`, `resting_hr`, `body_battery.morning`, `training_readiness`. Ignore today's steps, stress, calories.
- `freshness`, `comparison` / `baselines` for comparisons, `language`, `notes`.
- If `days[1].sleep` is missing, sleep has not synced. Say so clearly instead of guessing, and in that case OMIT every other overnight metric for today (HRV, resting HR, Body Battery on waking, training readiness): today's values then predate sleep and would mislead. The headline must lead with the sleep status (for example `Sleep not synced yet; yesterday was a quiet day`), never with a readiness or resting HR number. Suggest syncing the device (the CIRQA is a band, not a watch: say "your device" / "המכשיר") through Garmin Connect on the phone.

## Rules

- Every number comes from the digest. Never invent or estimate. Say "unavailable" for absent metrics.
- Write in the digest's `language` (`en` or `he`). Hebrew must be natural Hebrew with numbers and units as digits, impersonal phrasing only (never gendered second person such as "ישנת"), and the baseline label translated: `baseline: N days` becomes `בסיס השוואה: N ימים`. `freshness.line` is already in the right language, copy it as is. Always write the product name `Body Battery` in Latin script (do not translate it).
- Readable in under a minute: about 120-160 words total.
- Compare to baseline where the digest provides it ("resting HR 52, 3 below your 30-day average"). If a baseline note says `baseline: N days`, show that label next to the comparison and treat it as still forming.

## Output format (exact)

Line 1: the headline, plain text, at most 90 characters, no markdown, no emoji. It becomes the notification text, so make it informative (e.g. `Slept 7h10, score 82; steady day yesterday`).

Then a blank line, then the body in markdown:

```
**Last sync:** <freshness.line without the "Last sync:" prefix>   (if stale, add a line: Open Garmin Connect on your phone to sync)

**Last night**
- Sleep: total, score, deep / REM, bedtime to wake time
- HRV, resting HR, Body Battery on waking (each vs baseline when available)
- Training readiness (when available)

**Yesterday**
- Steps, active calories, intensity minutes, stress average, activities (type, minutes, avg HR)

**Worth knowing**
- 1-2 specific takeaways for today

_Informational only, not medical advice._
```

Omit any bullet whose data is unavailable, except sleep: if sleep is missing write "Sleep not synced yet" there. In Hebrew, translate the headings and the not-medical-advice line ("מידע בלבד, לא ייעוץ רפואי.").

# Build: garmin-daily-brief

Build a shareable Claude Code project that pulls my Garmin data (I wear a Garmin CIRQA band, data lives in Garmin Connect), gives me summaries on demand inside Claude Code, and sends me an automatic morning brief at a time I choose. Friends will clone this repo from GitHub and run it with their own Garmin account and their own Claude subscription, so everything must be generic, configurable and safe to share.

Start in plan mode. Read this whole spec, ask me any questions you have, then show me the plan before writing code.

## Goals

1. On demand: inside a Claude Code session in this repo I can say things like "summary for yesterday", "how did I sleep this week", "summary of November", "compare this month to last month", and get a clear written summary.
2. Every morning at a configured time: an automatic brief with (a) yesterday's day summary and (b) last night's sleep summary. Delivered as a native desktop notification plus a saved markdown report.
3. Shareable: a friend clones the repo, runs one setup command, logs in to Garmin once, and it works on macOS or Windows.

## Stack and constraints

- Python 3.11+, packaged as `garmin_brief` with a CLI entry point (`python -m garmin_brief ...`). Use `uv` or plain `venv` + `pyproject.toml`, your call, explain why.
- Data source: the unofficial `garminconnect` Python library (v0.3.x does its own auth and token cache, `garth` is no longer used). It is unofficial and can break, so wrap it in one adapter module so a fix only touches one file.
- Must run on macOS and Windows. No bash-only logic in core code. Platform-specific bits (scheduler, notifications) live in a `platform/` module with one implementation per OS.
- Timezone aware. Use the user's local timezone from config. "Yesterday" and "last night" mean local time.

## Security and privacy (non-negotiable)

- Never store the Garmin password anywhere, not in config, env files, logs or code. Login is interactive, run by the user in their own terminal, with MFA support. Only the token cache is kept, in `~/.garminconnect` (outside the repo).
- Claude (you) must never run the login command or ask for the password. If tokens are missing or expired, the CLI prints a clear message telling the user to run `python -m garmin_brief login` themselves, and exits with a distinct exit code.
- `.gitignore` must cover: `data/`, `reports/`, `config.toml`, `.env`, any token or cache files, venv folders.
- Health data never leaves the machine except through the Claude session the user runs.
- Add a short note in summaries and README: this is not medical advice.

## CLI commands

- `login` - interactive Garmin login with MFA, saves tokens.
- `sync-status` - show when the band last synced to Garmin Connect and whether that is stale (see Data freshness).
- `fetch --date YYYY-MM-DD` and `fetch --from YYYY-MM-DD --to YYYY-MM-DD` - pull raw data and cache it as `data/raw/YYYY-MM-DD.json`. Skip days already cached unless `--force`. Today is never treated as final. Be gentle with Garmin (small delay between calls, retries with backoff).
- `digest --day YYYY-MM-DD | --week YYYY-Www | --month YYYY-MM | --from ... --to ...` - outputs a compact JSON digest built for an LLM to read: per-day key metrics, period averages, min/max, and comparison to the user's 7-day and 30-day baselines. Auto-fetches only the missing days of the requested period (never a big history download); baselines are computed from whatever is already cached. When a baseline covers fewer than 7 days, the digest labels it `baseline: N days` (window level and per metric) so it is clear it is still forming; summaries must repeat that label next to any comparison that uses it.
- `backfill [--days N]` - one-off history download to form baselines. Default 30 days back from yesterday, newest first, prints progress (`[3/30] 2026-03-08 fetched`), reuses cached final days, and stops early after 3 consecutive days with no device data (history starts there). `setup` runs it once; `digest` never does.
- `morning [--scheduled] [--no-notify] [--date YYYY-MM-DD [--at HH:MM]]` - (`--scheduled` is what the OS job passes; `--date`/`--at` pretend it is that moment, for testing) fetches yesterday + last night, builds the digest, runs the headless Claude summary, saves the report, sends the notification.
- `setup` - interactive wizard: creates `config.toml` from `config.example.toml`, asks language, morning time, timezone, name, sleep goal, runs `backfill` once (so baselines exist from day one), then installs the scheduled job for the current OS.
- `schedule install | remove | status` - manage the morning job separately.
- `doctor` - checks Python version, tokens valid, config present, scheduler installed, `claude` CLI on PATH, notification works. Prints what to fix.

## Metrics to collect

Collect whatever Garmin returns for the device, and handle missing fields gracefully (the CIRQA has no screen and may not report everything a watch does). Never crash on a missing metric, mark it as unavailable.

- Sleep: total, deep, light, REM, awake, sleep score, bedtime, wake time, sleep efficiency if available.
- Overnight HRV and HRV status.
- Resting heart rate.
- Body Battery: morning value, charged, drained.
- Stress: average, time in rest / low / medium / high.
- Steps, active calories, intensity minutes.
- Activities: type, duration, average HR, training effect if available.
- Respiration and SpO2 if available.
- Training readiness / recovery if available.

## Claude Code integration

- `CLAUDE.md` at the root: explains the project, the CLI, the security rules above (especially: never run login, never ask for passwords, never commit data), and how to answer summary requests: always call `digest` first and base every number on its output, never invent numbers.
- Project skills in `.claude/skills/` (shared with the repo):
  - `garmin-summary` - handles "day / week / month / range / compare" requests. Picks the right `digest` call from natural language, writes the summary in the language from config.
  - `morning-brief` - the format used by the morning job.
- Summary format (both skills): a `Last sync: ...` line taken from the digest's freshness block (always shown, never invented), short headline of how the day / sleep went, key numbers with comparison to baseline (for example "resting HR 52, 3 below your 30-day average"), what stood out, one or two practical takeaways. Plain and direct, no fluff. Keep the morning brief readable in under a minute.
- Language: from `config.toml` (`language = "he"` or `"en"`). Hebrew must render correctly in the markdown report and in the notification.

## Morning automation

- The scheduled job runs `python -m garmin_brief morning`.
- That command calls Claude headless: `claude -p` with the `morning-brief` skill, passing the digest, with NO tools at all (`--tools ""`, no MCP servers, no skills or slash commands, no saved session, run from an empty temp directory). The digest and the `morning-brief` skill text are passed in the prompt, Claude prints the brief to stdout, and the program itself saves the report and sends the notification. (`--bare` is not used: it ignores subscription login.) If Claude fails or is missing, a plain brief generated in code is saved instead and the notification still goes out.
- Output: `reports/YYYY-MM-DD.md` (including the last sync line) plus a native notification with the headline and a way to open the full report. If the last sync is stale (see Data freshness), the notification also says "Open Garmin Connect on your phone to sync" (Hebrew when `language = "he"`).
  - macOS: launchd LaunchAgent (`StartCalendarInterval`, so a missed run fires on wake). Notification via `osascript` or `terminal-notifier` if installed.
  - Windows: Task Scheduler via `schtasks` (with "run as soon as possible after a missed start"). Notification via a PowerShell toast, no paid dependencies.
- If Garmin has not synced last night's sleep yet, the scheduler triggers `morning --scheduled` at the morning time and then `sleep_retry_count` more times (default 3) every `sleep_retry_minutes` (default 20), both set in `config.toml` (default 09:45, 10:05, 10:25, 10:45). Each trigger makes ONE pass and exits, so nothing depends on the computer staying awake (a laptop on battery with the lid closed only wakes for seconds at a time, and `caffeinate` cannot prevent that). Before the last trigger a run that finds no sleep exits quietly: no notification, no report. The last trigger, or any run after it (macOS coalesces triggers missed during sleep into one run on wake), sends the brief with what exists, says sleep was not synced and omits the overnight metrics that depend on it (HRV, resting HR, Body Battery on waking, training readiness). A small state file (`data/morning_state.json`) stops later triggers from resending and stops the login-expired notification repeating more than once a day. A manual `morning` run always sends immediately. macOS: one `StartCalendarInterval` entry per trigger. Windows: one daily trigger with repetition (interval = `sleep_retry_minutes`) and run-after-missed-start. If every Garmin call fails (outage or rate limit), the job exits non-zero and notifies instead of sending an empty brief.
- If tokens expired, the notification says "Garmin login expired, run: python -m garmin_brief login".
- Log every run to `logs/` (gitignored), with no health data in logs beyond dates and status.
- In a normal Claude Code session, "show me this morning's brief" reads the latest report.

## Data freshness

Code cannot force the band or the Garmin Connect phone app to sync, so we measure freshness and tell the user when to act.

- The adapter reads the device's last upload time from Garmin (`get_device_last_used` -> `lastUsedDeviceUploadTime`, epoch ms). It is the last upload of any of the user's devices. If Garmin does not report it, freshness is "unknown" (shown as such, never treated as stale, never a crash).
- `fetch` and `sync-status` evaluate it and store the result in `data/sync_status.json`; `digest` includes a `freshness` block (`last_sync_local`, `age_hours`, `stale`, `known`) so every summary can show it.
- Every on-demand summary and every morning brief shows a line such as `Last sync: 2026-03-20 08:15 (4 min ago)` in the configured language and timezone.
- Stale means older than `[freshness] stale_after_hours` in `config.toml` (default 3). When stale, the morning notification adds: "Open Garmin Connect on your phone to sync". The morning job's sleep retry loop (see above) remains the way to wait for a sync that is in progress.
- Tests cover: exactly at threshold (not stale), just over (stale), unknown sync, local-timezone display, future timestamps.

## Quality

- pytest tests using fixture JSON files with fake data (no network, no real data in the repo). Cover: digest math, baselines, missing metrics, timezone edge cases around midnight, week and month boundaries.
- Type hints, small modules, clear errors.
- `README.md` in English with a short Hebrew quick-start section at the top: requirements (Python, Claude Code, a Claude subscription, a Garmin device synced to Garmin Connect), install, `setup`, `login`, first `doctor` run, how to ask for summaries, how to change the morning time, how to uninstall the scheduled job, the unofficial-API warning and the not-medical-advice note.
- A `CONTRIBUTING`-style short section on how friends report breakage.

## Order of work

1. Plan and questions.
2. Project skeleton, config, `.gitignore`, `CLAUDE.md`.
3. Garmin adapter + `login` + `fetch` (I will run `login` myself, then you test `fetch` for yesterday).
4. `digest` + tests.
5. Skills and on-demand summaries, test them on my real data.
6. Headless morning flow + notification, test by running `morning` manually.
7. Scheduler for macOS (my machine), then Windows implementation.
8. `setup`, `doctor`, README.
9. Final check: fresh clone into a temp folder, follow the README as a new user would, fix anything that breaks.

Commit after each step with clear messages. Do not push to GitHub until I say so.

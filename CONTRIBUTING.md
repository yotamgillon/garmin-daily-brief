# Reporting problems and contributing

Garmin's unofficial API changes without notice, so breakage will happen. Good reports make it fixable in minutes.

## Before you report

1. Run `uv run python -m garmin_brief doctor` and read the `->` lines. Most problems (expired login, missing `claude`, job not installed) tell you the fix.
2. If the login expired or Garmin asked for MFA again, that is not a bug: run `uv run python -m garmin_brief login`.
3. If you see a rate-limit message (exit code 4), wait an hour.

## What to include in an issue

- The output of `doctor` (it contains no health data).
- Your OS and the command that failed, with its exit code and the error text.
- The relevant lines of `logs/morning-YYYY-MM-DD.log` (dates and statuses only) if it is about the morning job.
- Your `garminconnect` version (`doctor` prints it) and your device model.
- If a metric is wrong or missing: the **name** of the metric and the date, not the value.

## Never share

`data/`, `reports/`, `config.toml`, anything in `~/.garminconnect`, screenshots showing your numbers, or your Garmin password. If a report needs raw Garmin JSON to debug, replace every value with fake ones first or describe the shape of the data instead.

## Fixing a breakage

- Anything about talking to Garmin lives in `garmin_brief/garmin_client.py`. A library change should only touch that file.
- Add a test with a fake fixture in `tests/fixtures/` that reproduces it. Never commit real data.
- Run `uv run pytest` before opening a pull request. Tests use no network.
- Keep core code OS-neutral. OS-specific code (scheduler, notifications) goes in `garmin_brief/platform/`, one implementation per OS.
- Never add code that stores a password, runs `login` non-interactively, or logs health values.

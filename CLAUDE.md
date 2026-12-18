# garmin-daily-brief

Pulls Garmin Connect data (Garmin CIRQA band) with the unofficial `garminconnect` library, builds compact JSON digests, and produces summaries on demand and an automatic morning brief. Python 3.11+, managed with `uv`. Runs on macOS and Windows.

## CLI

Run everything as `uv run python -m garmin_brief <command>`:

- `login` interactive Garmin login (MFA). **The user runs this, never you.**
- `fetch --date D` / `fetch --from D --to D [--force]` cache raw data in `data/raw/`.
- `digest --day D | --week YYYY-Www | --month YYYY-MM | --from D --to D` compact JSON for you to read. Auto-fetches missing days.
- `morning` fetch, digest, headless Claude summary, report, notification.
- `setup`, `schedule install|remove|status`, `doctor`.

## Security rules (non-negotiable)

- **Never run `login`. Never ask for or accept a Garmin password.** If tokens are missing or expired the CLI exits with code 3 and tells the user to run `python -m garmin_brief login` themselves. Relay that and stop.
- Never commit or print-to-share anything in `data/`, `reports/`, `logs/`, `config.toml`, `.env` or token files. All are gitignored; keep it that way.
- Health data stays on this machine. Do not send it to any external service.
- Never push to a remote unless the user asks.

## Answering summary requests

1. Always call `digest` first, choosing the period from the request (day, week, month, range; for comparisons run two digests).
2. Base every number on the digest output. Never invent or estimate numbers. If a metric is marked unavailable, say so.
3. Write in the language from `config.toml` (`language`). Use the `garmin-summary` skill.
4. "Show me this morning's brief" means read the newest file in `reports/`.
5. Include a one-line note that this is not medical advice.

## Code conventions

- `garmin_client.py` is the only module that imports `garminconnect`/`garth`. A library breakage fix touches only that file.
- Platform-specific code (scheduler, notifications) lives in `garmin_brief/platform/`, one implementation per OS.
- Use explicit UTF-8 for all file and subprocess I/O (Hebrew support, Windows defaults differ).
- Missing metrics are `None`/"unavailable", never a crash.
- Tests use fake fixtures in `tests/fixtures/`, no network, no real data. Run `uv run pytest`.

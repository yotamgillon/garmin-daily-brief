# garmin-daily-brief

Your Garmin data, summarized by Claude: on-demand summaries inside Claude Code ("how did I sleep this week?") and an automatic morning brief as a desktop notification plus a saved report. Works on macOS and Windows. Your health data stays on your machine; it only reaches Claude through your own Claude subscription.

> **Not medical advice.** Everything here is informational only. Talk to a professional about health decisions.

---

## התחלה מהירה (עברית)

**מה צריך:** Python (‏`uv` מתקין אותו), ‏[Claude Code](https://docs.claude.com/en/docs/claude-code) עם מנוי Claude, ושעון או צמיד של Garmin שמסונכרן ל-Garmin Connect.

1. מתקינים את [uv](https://docs.astral.sh/uv/), משכפלים את המאגר ומריצים בתיקייה שלו: `uv sync`
2. `uv run python -m garmin_brief setup` — שאלות על שפה (`he` לעברית), אזור זמן, שעת הדוח היומי והיעד לשינה. יוצר `config.toml`, ומתקין את המשימה היומית.
3. `uv run python -m garmin_brief login` — ההתחברות ל-Garmin מתבצעת **במסוף שלכם בלבד** (כולל קוד אימות דו-שלבי). הסיסמה לא נשמרת בשום מקום; נשמרים רק טוקנים בתיקייה `~/.garminconnect`. בסיום יוצע להוריד 30 ימי היסטוריה לצורך השוואות.
4. `uv run python -m garmin_brief doctor` — בודק שהכול תקין ואומר מה לתקן.
5. פותחים את `claude` בתיקיית הפרויקט ושואלים בחופשיות: "סיכום של אתמול", "איך ישנתי השבוע", "השוואה בין החודש לחודש שעבר". הסיכומים נכתבים בשפה שהוגדרה ב-`config.toml`.

**שינוי שעת הדוח:** עורכים את `time` תחת `[morning]` ב-`config.toml` ומריצים `uv run python -m garmin_brief schedule install`. **הסרה:** `uv run python -m garmin_brief schedule remove`.

הדוח היומי מגיע כהתראה ונשמר בתיקייה `reports/`. אם הנתונים לא עדכניים (סנכרון אחרון לפני יותר מ-3 שעות), ההתראה תבקש לפתוח את Garmin Connect בטלפון כדי לסנכרן. מידע בלבד, לא ייעוץ רפואי.

---

## Requirements

- macOS or Windows (Linux can run the on-demand part but has no scheduler or notifications).
- [`uv`](https://docs.astral.sh/uv/) (installs the right Python for you; Python 3.11+ is required).
- [Claude Code](https://docs.claude.com/en/docs/claude-code), signed in with a Claude subscription. The `claude` command must work in your terminal.
- A Garmin device that syncs to Garmin Connect, and your own Garmin account.

## Install

```bash
git clone https://github.com/yotamgillon/garmin-daily-brief.git
cd garmin-daily-brief
uv sync
```

Every command below is run from this folder as `uv run python -m garmin_brief <command>`.

### 1. Setup

```bash
uv run python -m garmin_brief setup
```

Asks for your name (optional), language (`en` or `he`), timezone, morning time and sleep goal, writes `config.toml` (private, git-ignored), downloads your history once if you are already logged in, and installs the daily job. Safe to re-run; add `--reconfigure` to change your answers.

### 2. Log in to Garmin (once)

```bash
uv run python -m garmin_brief login
```

Run this yourself, in your own terminal. You type your Garmin email, password and MFA code at the prompts. **The password is never stored** (not in config, env files, logs or code); only the login tokens are cached in `~/.garminconnect`, outside this repo. After logging in it offers to download 30 days of history so comparisons ("3 below your 30-day average") work from day one.

### 3. Check everything

```bash
uv run python -m garmin_brief doctor
```

Checks Python, `uv`, config, the Garmin library, your login, how fresh your device sync is, cached history, the scheduled job, the `claude` CLI and whether a notification appears. Every problem comes with the command that fixes it.

## Using it

### Ask for summaries

Open Claude Code in this folder (`claude`) and ask in plain language:

- "summary for yesterday"
- "how did I sleep this week?"
- "summary of November"
- "compare the last 7 days to the 7 before"
- "show me this morning's brief"

Claude runs the `digest` command, reads its numbers and writes the summary in your configured language. It never invents numbers: a metric your device does not report is shown as unavailable. If a comparison baseline covers fewer than 7 days, the summary says so (`baseline: N days`).

You can also run the digest yourself: `digest --day yesterday`, `--week last`, `--month 2026-11`, `--last 7`, `--from 2026-11-01 --to 2026-11-14` (add `--pretty` for readable JSON).

### The morning brief

Every day at your chosen time the job fetches yesterday and last night, asks Claude for a short brief, saves it as `reports/YYYY-MM-DD.md` and shows a notification with the headline. If last night's sleep has not synced yet it stays quiet and tries again 20 minutes later, up to 3 more times (so by default 09:45, 10:05, 10:25, 10:45; change `sleep_retry_count` and `sleep_retry_minutes` under `[morning]`). The last attempt sends the brief with what exists and says sleep is not synced. Run it by hand any time with `uv run python -m garmin_brief morning`, which always sends immediately.

- **Data freshness:** code cannot force your device to sync. Every summary and brief shows the `Last sync` time, and when it is older than 3 hours (`[freshness] stale_after_hours`) the notification says "Open Garmin Connect on your phone to sync".
- **If your login expired** the notification says `Garmin login expired, run: python -m garmin_brief login`.
- **If Claude is unavailable** a plain brief is saved instead, so you still get one.

### Change the morning time

Edit `time` under `[morning]` in `config.toml`, then run `uv run python -m garmin_brief schedule install`. `schedule status` shows what is installed.

### Uninstall

```bash
uv run python -m garmin_brief schedule remove      # removes the daily job
rm -rf ~/.garminconnect                            # forget your Garmin login (Windows: delete the .garminconnect folder in your user directory)
```

Then delete the project folder. `data/`, `reports/`, `logs/` and `config.toml` live inside it.

## Commands

| Command | What it does |
|---|---|
| `setup` | Create `config.toml`, download history once, install the daily job |
| `login` | Interactive Garmin login with MFA (run it yourself) |
| `doctor` | Check everything and say what to fix |
| `fetch --date D` / `--from D --to D [--force]` | Cache raw Garmin data in `data/raw/` |
| `backfill [--days N]` | One-off history download for baselines (default 30 days, stops where your device has no data) |
| `digest --day/--week/--month/--last/--from` | Compact JSON for Claude (fetches only the requested days) |
| `morning [--no-notify]` | Fetch, summarize, save the report, notify (the scheduled job runs it as `morning --scheduled`) |
| `schedule install\|remove\|status` | Manage the daily job |
| `sync-status` | When your device last synced |

Exit codes: `3` login needed (run `login`), `4` Garmin rate limit (wait and retry), `5` config problem (run `setup`).

## Privacy and security

- The Garmin password is never stored anywhere. Only the token cache in `~/.garminconnect` is kept.
- `data/`, `reports/`, `logs/`, `config.toml`, `.env`, tokens and virtualenvs are git-ignored. `doctor` verifies it.
- Logs contain dates and statuses only, never health values.
- Health data leaves your machine only through Claude: the digest you ask about in a Claude Code session, and the morning job's digest sent to headless `claude -p`, which is started with no tools, no MCP servers, no skills and no saved session.
- Claude Code is instructed never to run `login` or ask for your password.

## Known limitations

- **Unofficial API.** This uses the unofficial [`garminconnect`](https://github.com/cyberjunky/python-garminconnect) library, which Garmin can break at any time. It is isolated in one file (`garmin_brief/garmin_client.py`) so a fix touches only that. See [CONTRIBUTING.md](CONTRIBUTING.md) if something breaks.
- **Sync freshness is account-level.** The `Last sync` time is the last upload from *any* device on your Garmin account. If you own more than one Garmin device (for example a watch plus a band), a recent sync from one can hide that another is out of date. If a summary looks incomplete, open Garmin Connect on your phone and let each device sync.
- **Your device decides what exists.** A screenless band may not report everything a watch does. Missing metrics are marked unavailable, never guessed.
- **macOS notifications** are shown with `osascript`: they show the headline and the report path, but a click cannot open the report. Optional: `brew install terminal-notifier` and set `macos_notifier = "terminal-notifier"` under `[notifications]` makes a click open the report, but macOS must grant it notification permission, which it does not always do. `osascript` is used automatically when it fails.
- **A sleeping computer delays the brief.** The macOS job runs only while you are logged in. Each attempt is a separate scheduled run that does one quick pass, so nothing waits while the Mac sleeps; triggers missed during sleep fire once on wake and, being after the last attempt, send the brief with whatever data exists. A laptop on battery with the lid closed wakes only for seconds at a time, so the brief then appears when you next open it. Keeping the Mac plugged in, or the lid open, makes the schedule on time.
- **Windows** support (Task Scheduler with run-after-missed-start, PowerShell toast) is built and unit tested for the commands it generates, but has had less real-world testing than macOS. Please report problems.
- **Baselines** need history. A new device has little, so comparisons are labeled `baseline: N days` until it has 7.

## Reporting problems

See [CONTRIBUTING.md](CONTRIBUTING.md). Short version: run `doctor`, and share its output plus the relevant line of `logs/` (dates and statuses only). Never share `data/`, `reports/`, `config.toml` or anything in `~/.garminconnect`.

## Development

```bash
uv run pytest        # fake fixtures only, no network, no real data
```

Python 3.11+, type hints, small modules. `garmin_brief/platform/` holds the per-OS code (notifications, scheduler); everything else is OS-neutral.

## License

[MIT](LICENSE). Not affiliated with Garmin or Anthropic.

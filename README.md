# garmin-daily-brief

Work in progress. Not medical advice.

## Known limitations

- **Unofficial API.** This uses the unofficial `garminconnect` library. Garmin can change things without notice and break it.
- **Sync freshness is account-level.** Code cannot force your band or the Garmin Connect phone app to sync. The "Last sync" time shown in summaries and the morning brief is the last upload from *any* device on your Garmin account (Garmin's "last used device"). If you own more than one Garmin device (for example a watch plus a band), a recent sync from one device can hide that another device is out of date. If a summary looks incomplete, open Garmin Connect on your phone and let each device sync.

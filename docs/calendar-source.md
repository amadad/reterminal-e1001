# Calendar acquisition

`reterminal calendar-export` reads the Google calendar through the installed `gws`
CLI and atomically writes a JSON source for calendar providers. It never changes
Google Calendar. Select the account with `--config-dir` and the exact calendar
name or ID with `--calendar`; ambiguous names fail without replacing the source.

```bash
env -u VIRTUAL_ENV uv --directory python run reterminal calendar-export \
  --config-dir "$HOME/.config/gws-amadad" \
  --calendar Family \
  --destination "$PWD/artifacts/local/family-calendar.json"
```

The default window contains all of today and the next 20 calendar days in
America/New_York. Raw `calendar events list` requests start at local midnight,
expand recurring instances, and follow every page. This retains today's ended
events, which the upcoming-only `+agenda` helper can omit. Event IDs, actual start
and end times, tentative status, and location are preserved. Times in titles are
never interpreted as appointment times. All-day end dates remain exclusive.

The source includes its timezone, inclusive window dates, successful `checked_at`,
and calendar/account provenance. `checked_at` advances only after a successful,
validated response; render time and file modification time are not source checks.
Failed requests, invalid payloads, and incomplete pagination leave both the last
good file and its modification time unchanged. Cancellation tombstones disappear
from this complete replacement source. The source is private local data and must
remain untracked.

## Recurring operation

`scripts/reterminal-calendar-export.sh` runs the command and defaults to the
repository's ignored `artifacts/local/family-calendar.json`. Its settings can be
overridden with `RETERMINAL_CALENDAR_OUTPUT`, `RETERMINAL_CALENDAR_CONFIG_DIR`,
`RETERMINAL_CALENDAR_NAME`, `RETERMINAL_TIMEZONE`, `GWS_BIN`, and `UV_BIN`.

Machine-specific settings belong in the ignored
`artifacts/local/calendar-export.env`, like the other `*.local` configuration.
The script sources that file on each run, so a change needs no `sudo` and no
job reload. Its values override the job environment.
`RETERMINAL_EXPORT_ENV` names a different file.

```bash
# artifacts/local/calendar-export.env
RETERMINAL_CALENDAR_CONFIG_DIR="$HOME/.config/gws-YOUR_PROFILE"
# Optional weather strip, two decimals:
# RETERMINAL_WEATHER_LAT=00.00
# RETERMINAL_WEATHER_LON=00.00
```

Always set `RETERMINAL_CALENDAR_CONFIG_DIR`. The script default is the generic
`~/.config/gws`, which can be a different Google account from the one that
holds the family calendar. When the name does not select exactly one calendar,
the log names the calendar, the account folder, and the match count; other
failures log only the error type, because their text can hold calendar content.

Use `scripts/sh.reterminal.family-calendar.example.plist` as the system
LaunchDaemon template. It runs at load and every 1,200 seconds under the user's
account, with the existing gws file keyring backend. Replace placeholder paths
and username in a local copy. Create the log directory before loading the job.

### Optional weather strip

When `RETERMINAL_WEATHER_LAT` and `RETERMINAL_WEATHER_LON` are set (in the
local settings file above), the same script first runs `reterminal weather-export`, which reads the keyless
Open-Meteo forecast and atomically writes `artifacts/local/weather.json`
(`RETERMINAL_WEATHER_OUTPUT` overrides the path). It runs before the calendar
export and never stops the script, so neither source blocks the other.

```bash
env -u VIRTUAL_ENV uv --directory python run reterminal weather-export \
  --latitude 40.76 --longitude -73.99 \
  --destination "$PWD/artifacts/local/weather.json"
```

Name the file in the calendar provider to show it in the Now header:
`{"type": "calendar", "view": "now", "path": "...", "weather": "<weather.json>", "slot": 0}`.
The publisher watches that file like any other source.

- The strip shows the day's high and low and the next hour with a rain or snow
  chance of 40% or more, for example `H 48°/L 34° · RAIN 2 PM`. A window in
  progress reads `RAIN NOW`. From 18:00 the export describes tomorrow and the
  strip says so.
- Current temperature and sky condition are deliberately absent. They change
  at most device polls, and each header change is a full panel refresh.
- The request sends coordinates rounded to two decimals (about 1 km), the scale
  of the forecast grid. Do not add precision; it would send a house-level
  position to a public service.
- A file older than three hours, a forecast for a past day, or an invalid file
  removes the strip. The card is otherwise unchanged.

To migrate an existing installation, first run the exporter successfully once,
preview a manifest using the JSON destination, and save the existing plist and
manifest. Replace the existing `sh.reterminal.family-calendar` job; do not install
a second calendar refresh job. Installing a changed ProgramArguments list needs
`launchctl bootout` followed by `bootstrap`, rather than only `kickstart`:

```bash
sudo launchctl bootout system/sh.reterminal.family-calendar
sudo install -o root -g wheel -m 644 artifacts/local/family-calendar-next.plist \
  /Library/LaunchDaemons/sh.reterminal.family-calendar.plist
sudo launchctl bootstrap system /Library/LaunchDaemons/sh.reterminal.family-calendar.plist
```

Check the job's exit status, the source's `checked_at`, and a rendered preview
before switching the active manifest. Restore the saved plist and bootstrap it
if the replacement cannot start. Restart the publisher when Python modules have
changed; source-file hot reload alone does not load new code.

The exporter must be able to use gws's existing credential cache. A sandbox that
prevents gws from updating its account directory may block otherwise read-only
Google requests; the scheduled job must run in its normal user environment.

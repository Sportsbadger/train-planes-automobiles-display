# Configuration

Sign up for the [National Rail Enquiries OpenLDBWS API](http://realtime.nationalrail.co.uk/OpenLDBWSRegistration), which will generate a token for you to use as the API key.

Only the API key is required to make the project run, everything else is optional but of course it may make sense for you to at least choose your preferred your station.

These environment variables are specified using the [balenaCloud dashboard](https://www.balena.io/docs/learn/manage/serv-vars/), allowing you to set up multiple signs in one fleet for different stations.


## Variable names

| Prefix | Applies to |
|---|---|
| `system` | Display hardware, animation, clock and mode rotation |
| `train` | Train feed and departure board |
| `adsb` | Live ADS-B and ADS-B statistics |
| `planeAlert` | Watchlist |

Existing Balena names continue to work. A new name takes precedence when both names reach the app, even when the old name was set on an individual device. Copy device overrides to the new names before adding the corresponding fleet defaults. For example, copy a device's `targetFPS=30` to `systemTargetFPS=30` before setting fleet-wide `systemTargetFPS=70`.

<details>
<summary>Previous names and their replacements</summary>

| Set this name | Previous names |
|---|---|
| `systemTimeZone` | `TZ` |
| `systemTargetFPS` | `targetFPS` |
| `systemScrollSpeed` | `scrollSpeed` |
| `systemSmoothHorizontalScroll` | `smoothHorizontalScroll` |
| `systemFPSTime` | `fpsTime` |
| `systemPerformanceTiming` | `performanceTiming` |
| `systemFastOledPacking` | `fastOledPacking` |
| `systemScreenRotation` | `screenRotation` |
| `systemScreenBlankHours` | `screenBlankHours` |
| `systemHeadless` | `headless` |
| `systemDebug` | `debug` |
| `systemDualScreen` | `dualScreen` |
| `systemFirstEntryBold` | `firstDepartureBold` |
| `systemLowerRowInterval` | `loopDepartureInterval` |
| `systemLastLineText` | `lastLineText` |
| `systemModes` | `transportModes` |
| `systemModeDurationSeconds` | `transportModeDurationSeconds`, `modeSwitchInterval` |
| `systemModeCycleCount` | `transportModeCycleCount`, `modeRunCount` |
| `systemTransitionDurationSeconds` | `transportTransitionDurationSeconds`, `intermissionDuration` |
| `systemFallbackMode` | `transportFallbackMode` |
| `trainApiKey` | `apiKey` |
| `trainDepartureStation` | `departureStation` |
| `trainDestinationStation` | `destinationStation` |
| `trainTimeOffset` | `timeOffset` |
| `trainRefreshTime` | `refreshTime` |
| `trainOperatingHours` | `operatingHours` |
| `trainOutOfHoursName` | `outOfHoursName` |
| `trainScreen1Platform` | `screen1Platform` |
| `trainScreen2Platform` | `screen2Platform` |
| `trainIndividualStationDepartureTime` | `individualStationDepartureTime` |
| `trainShowDepartureNumbers` | `showDepartureNumbers` |
| `trainLoopDepartureCount` | `loopDepartureCount` |

</details>

## System settings

| Variable | Example value |
|---|---|
|`systemTimeZone`  | `Europe/London`, uses the host's local time if unset ([timezones](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones))
|`systemScreenRotation` | `2` (rotates the output of the OLED, 0 for when using the desk stand, 2 for the monitor mount ([docs](https://luma-oled.readthedocs.io/en/latest/api-documentation.html#luma.oled.device.ssd1322)))
|`systemScreenBlankHours` | `1-6` (hours during which the screen will be blank and data will not refresh - leave blank to never blank)
| `systemDualScreen` | `True` (if you are using two displays)
| `systemFPSTime` | `10` (seconds between recent active render-loop FPS reports; the measurement resets when the screen blanks)
| `systemPerformanceTiming` | `False` (set `True` on an individual device to log refresh and view-build timings, render-loop stalls and OLED gaps during horizontal motion on the primary display)
| `systemFastOledPacking` | `False` (set `True` on an individual device to convert monochrome pixels in batches before sending them to the SSD1322. Frame regions, SPI settings and scroll speed are the same.)
| `systemHeadless` | `True` (outputs to noop serial device rather than serial port; useful for running on a development machine)
| `systemFirstEntryBold` | `False` (makes the first departure use either the bold or normal font)
| `systemLowerRowInterval` | `10` (base interval in seconds between pairs of train departures. The display adds 25% to the interval as extra reading time. ADS-B, Watchlist and Statistics can use a shorter base interval to fit their lower rows alongside the detail scroll.)
| `systemLastLineText` | `****Last Line****` (end-of-list marker shown centered in ADS-B and Plane-Alert lower rows)
| `systemTargetFPS` | `70` (Frame rate regulator FPS target; 0 disables the regulator, which will increase FPS on constrained CPU, but will run the CPU hot at 100%.)
| `systemScrollSpeed` | `50` (Pixels per second for text scrolling and train-row transitions; independent of `systemTargetFPS` and board model. Try `30` for a slower, readable display. Values are clamped to 1–200; blank, invalid or non-finite values use 50.) |
| `systemSmoothHorizontalScroll` | `False` (Set `True` on an individual device to cap horizontal text at one pixel per rendered update. The text slows down when the device cannot maintain the configured speed.) |
| `systemDebug` | `False` (Display debugging information; `True` shows the debug info permanently, any integer `>1` will show instead of the splash screen for that number of seconds)
| `systemModes` | `train,adsb,adsb-records` (ordered comma-separated modes to display; use `adsb` for live ADS-B only or `adsb-records` for records only; when unset or left as `train`, enabled optional boards are appended after `train`)
| `systemModeDurationSeconds` | `300` (seconds before switching to the next configured mode; ignored when `systemModeCycleCount` is set; legacy name: `modeSwitchInterval`)
| `systemModeCycleCount` | `1` (optional; switch modes after each mode has cycled every entry this many times. Train mode doubles this count, so `1` runs train entries twice. ADS-B and Plane-Alert detail lines scroll twice before advancing to the next entry; ADS-B statistics detail lines scroll once before advancing. Legacy name: `modeRunCount`.)
| `systemTransitionDurationSeconds` | `2` (minimum seconds the static transition image is actually visible between modes; values below the two-second floor are clamped, and waits for a missing snapshot at most 30 seconds; recent prefetched data is reused. Legacy name: `intermissionDuration`.)
| `systemFallbackMode` | `train` (fallback shown if ADS-B fetch/parsing fails; set to anything else to show an ADS-B unavailable screen instead)

## Train settings

| Variable | Example value |
|---|---|
|`trainApiKey` **(REQUIRED)** | `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx` (OpenLDBWS API key)
|`trainDepartureStation`  | `PAD` ([station code](https://www.nationalrail.co.uk/stations_destinations/48541.aspx))
|`trainDestinationStation`  | `HWV` ([station code](https://www.nationalrail.co.uk/stations_destinations/48541.aspx)) [optional] Filters trains shown to only those that call at this station
|`trainTimeOffset`  | `5` [optional] (Time offset, in minutes, for the departure board. Can be used to see into the future (positive value) or past (negative value). Set 5 if you live 5 min from the station and want to hide departures that are too soon to catch)
|`trainRefreshTime` | `120` (seconds between data refresh)
|`trainOperatingHours` | `8-22` (hours during which the data will refresh at the interval above - leave blank to run all day)
| `trainOutOfHoursName` | `London Paddington` (name shown when current time is outside the `trainOperatingHours`)
| `trainScreen1Platform` | `1` (sets the platform you want to have displayed on the first or single-screen display)
| `trainScreen2Platform` | `2` (sets the platform you want to have displayed on the second display)
| `trainIndividualStationDepartureTime` | `False` (Displays the estimated or scheduled time of the service at each leg of a journey)
| `trainShowDepartureNumbers` | `True` (adds 1st / 2nd / 3rd as per UK train departures)
| `trainLoopDepartureCount` | `10` (number of upcoming departures, after the first, to loop through on the lower two rows)

## Scroll speed on different Raspberry Pi models

`systemScrollSpeed` controls the horizontal text and vertical slide in the lower two rows. The default is 50 pixels per second. Try `30` for a slower scroll. The lower rows pause between slides so each pair remains readable. ADS-B and Watchlist rotate the lower rows through the entries after the featured aircraft, up to their configured lower-row counts. Statistics rotates through the selected metrics for the current period. Before advancing, these modes show every lower pair and complete their existing horizontal passes (two for aircraft and Watchlist, one per Statistics period).

The hardware can remain unchanged in application configuration: Balena manages the target board type. No Pi model selector is needed for animation speed.

For a scroll trial, compare `[timing]` lines at the same `systemTargetFPS` and `systemScrollSpeed` on the same device. `t=` is elapsed system time in seconds on a shared monotonic clock. For refreshes and view builds it marks the start; for a gap it marks the end. Use `duration_ms` to find work that overlaps a gap. Overlap identifies a candidate for further testing because waits for HTTP or storage can occur alongside normal rendering. The OLED output timing includes driver processing and SPI calls. Gap messages for each event type are limited to one per second.

## ADS-B aircraft mode (optional)

ADS-B support is disabled by default. When enabled, the display can alternate between the existing train board and a nearby-aircraft board using readsb/tar1090 `aircraft.json` output.

| Key | Example Value
|-----|----------
| `adsbEnabled` | `True` (enables ADS-B mode as an available transport mode; including `adsb`, `adsb-records`, `adsb-stats`, or `records` in `systemModes` also enables it)
| `adsbSourceUrl` | `http://192.168.1.74/readsb/data/aircraft.json` (readsb/tar1090 JSON endpoint)
| `adsbHomeLat` | `51.501` (receiver/display latitude; required for ADS-B sorting)
| `adsbHomeLon` | `-0.142` (receiver/display longitude; required for ADS-B sorting)
| `adsbFetchTimeout` | `2` (HTTP timeout in seconds)
| `adsbUserAgent` | `Mozilla/5.0 TrainDepartureDisplay/ADS-B` (HTTP User-Agent sent to the ADS-B web proxy)
| `adsbRefreshTime` | `10` (minimum seconds between ADS-B JSON refresh attempts; cyclic mode refreshes are prefetched before ADS-B is displayed instead of repeatedly running during the animation)
| `adsbDisplayCount` | `5` (nearest aircraft to feature in the top-line rotation)
| `adsbLowerRowCount` | Blank (keeps the following aircraft within the featured list). Set to `10` to show up to ten aircraft after the featured one, including aircraft outside the top-line rotation. `0` hides the lower rows. |
| `adsbMaxAgeSeconds` | `30` (ignore aircraft not seen within this many seconds)
| `adsbMaxDistanceNm` | `100` (optional maximum distance in nautical miles; blank means no distance cap)
| `adsbMinAltitudeFt` | `1000` (optional minimum altitude in feet; blank means no altitude floor)
| `adsbRouteLookupEnabled` | `False` (enables a second-stage tar1090-compatible route lookup for origin/destination)
| `adsbRouteApiUrl` | `https://api.adsb.lol/api/0/routeset` (route lookup endpoint accepting a `planes` JSON POST body)
| `adsbRouteFetchTimeout` | `4` (HTTP timeout in seconds for the route lookup request)
| `adsbRouteDisplay` | `iata` (route label format: `iata`, `icao`, or `city`)
| `adsbTopLeftTemplate` | `{position_ordinal}  {display_name}` (highlight row left block)
| `adsbTopRightTemplate` | `{aircraft_type}  {summary_speed}  {distance}  {altitude}` (highlight row right block)
| `adsbScrollTemplate` | `{detail}` (scrolling aircraft details, including the route when available)
| `adsbNextLeftTemplate` | `{loop_aircraft}` (next-aircraft detail left block)
| `adsbNextRightTemplate` | `{loop_info}` (next-aircraft detail right block)
| `adsbRecordsStorePath` | `/data/adsb-records.json` (existing setting retained; v0.7.0 uses the sibling `adsb-records.sqlite3` database and imports legacy JSON once, without overwriting it)
| `adsbRecordsWindows` | `24hr,7 day,All Time` (comma-separated record boards to show; accepts `24hr`, `7 day`, and `All Time` plus aliases such as `day`, `week`, and `all-time`)
| `adsbRecordsLowerRowCount` | Blank (shows all available metrics in each period). Set a number to limit the metrics in the lower rows, or `0` to hide those rows. |

The `adsb-records` mode reuses the same filtered ADS-B aircraft as the live ADS-B board and stores observations locally after each successful ADS-B refresh. By default the store lives under `/data`, so collected statistics survive device reboots and balena application updates. It can rotate through Last 24 Hours, Last 7 Days, and All Time boards, controlled by `adsbRecordsWindows`. Each board tracks highest/lowest altitude, fastest/slowest speed, furthest/nearest distance, and strongest climb/descent where those fields exist in the ADS-B feed. The scrolling summary includes all metrics for the period. The lower rows show up to `adsbRecordsLowerRowCount` metrics before moving to the next period. The All Time board keeps best values even after old observations are pruned from the rolling week window. The mode uses the same OLED layout style as the aircraft board: a split top row, a scrolling summary row, two compact record rows, and a clock row labelled `Statistics`.

The ADS-B board skips aircraft without positions or a usable position/message age. `seen_pos` is preferred over `seen` when available, so a recent message cannot make an old position look fresh. When `adsbRouteLookupEnabled` is true, the app keeps the existing readsb/tar1090 aircraft JSON as the live aircraft source, then asynchronously POSTs the displayed aircraft callsigns and positions to the configured `adsbRouteApiUrl` and caches results for five minutes. If the primary service has no match, the same background worker checks [Virtual Radar Server standing data](https://github.com/adsblol/vrs-standing-data) by callsign within a separate lookup budget. Standing data lists published routes, which may differ from the route actually flown. Aircraft details display while the lookup runs. Cached routes can appear when the display moves to the next aircraft. The default scrolling detail includes the route when available. Add `{route}` to a custom `adsbScrollTemplate` to show it there. The highlighted full-detail aircraft advances only after two completed scrolls; the lower rows rotate through the following aircraft up to `adsbLowerRowCount`. For example, with `adsbDisplayCount=5` and `adsbLowerRowCount=10`, the fifth featured aircraft can show ranks 6–15 below it. When the lower rows reach the end of the displayed aircraft list they show the configured `systemLastLineText` centered before the highlighted aircraft cycles back to the first entry. The ADS-B board also labels the clock row with `ADSB`. The default highlighted top line shows rank and callsign on the left, with aircraft type, preferred speed, distance, and altitude on the right. Long custom text is shortened to fit the row. The highlighted scrolling detail line pauses briefly before moving, then shows description, bearing, track, ground speed, true airspeed, Mach, climb/descent rate, squawk, and hex when those fields are available. Secondary aircraft rows default to rank, flight, and type on the left, with speed, distance, and altitude grouped on the right. ADS-B JSON is refreshed in the background and cached before the next ADS-B display cycle where possible, then reused during that visible cycle so network reads, route lookup, and record-store writes do not compete with OLED scrolling. Network failures and malformed ADS-B JSON are handled separately from train loading so the train board can continue to run. Empty `201` route responses are treated as no-route results rather than route parse failures. The default `adsbUserAgent` avoids reverse proxy bot blocks that reject the default Python requests User-Agent.

### Trimming ADS-B statistics

From v0.7.0 records are stored in SQLite. Existing JSON is imported transactionally on first use and kept unchanged for rollback. Before deployment, make a copy of any existing JSON data and verify that the current installation's `/data` directory is persistent. Do not change the volume mount during migration. To remove bad rows, run the trim helper with a dry run first:

```bash
python src/trim_adsb_records.py --store /data/adsb-records.json --hex BAD123 --dry-run
python src/trim_adsb_records.py --store /data/adsb-records.json --hex BAD123
```

Use `--label CALLSIGN` when the bad row is easiest to identify by display label/callsign. If the bad value has already become an All Time record, also clear the affected metric explicitly, for example `--forever-metric highest` or `--forever-metric furthest`. Multiple `--hex`, `--label`, and `--forever-metric` options can be supplied in one command.

The trim helper takes a consistent pre-trim backup at `adsb-records.pretrim.sqlite3`. New all-time records retain aircraft hex; historical records imported from JSON may need label/metric matching. To create a portable backup while the app is running:

```bash
python src/trim_adsb_records.py --store /data/adsb-records.json --backup /data/adsb-records-backup.sqlite3
```

Copy the backup off the Pi for protection against SD-card failure. For recovery, stop the service, keep a separate copy of the current database, replace it with a verified backup at the configured live SQLite path, and restart the service. A rollback to v0.6.2 reads the original JSON and does not see observations added to SQLite.

ADS-B display templates use `{variable}` placeholders. Available variables are: `{summary_left}`, `{summary_right}`, `{summary}`, `{detail}`, `{loop_aircraft}`, `{loop_info}`, `{position}`, `{position_ordinal}`, `{display_name}`, `{flight}`, `{registration}`, `{hex}`, `{route}`, `{origin}`, `{destination}`, `{aircraft_type}`, `{description}`, `{latitude}`, `{longitude}`, `{distance_nm}`, `{distance}`, `{bearing_deg}`, `{bearing}`, `{altitude_ft}`, `{altitude}`, `{ground_speed_kt}`, `{speed}`, `{ground_speed}`, `{true_air_speed_kt}`, `{true_air_speed}`, `{summary_speed}`, `{mach_value}`, `{mach}`, `{track_deg}`, `{heading}`, `{vertical_rate_fpm}`, `{vertical_rate}`, `{squawk}`, `{squawk_label}`, `{seen_seconds}`, and `{seen}`.

Set `adsbTopLeftTemplate` and `adsbTopRightTemplate` in Balena to select fields for each side of the top line. Include fields in the order you want them shown. This example puts the callsign and route on the left and distance and altitude on the right. A route appears when lookup supplies one.

Example custom ADS-B layout:

```env
adsbTopLeftTemplate={display_name} {route}
adsbTopRightTemplate={distance} {altitude}
adsbScrollTemplate={description}  {bearing}  {heading}  {ground_speed}  {squawk_label}  {hex}
adsbNextLeftTemplate={position_ordinal} {display_name} {aircraft_type}
adsbNextRightTemplate={speed} {distance} {altitude}
```

## Plane-Alert mode (optional)

Plane-Alert support is disabled by default. When enabled, the display can alternate to a docker-planefence Plane-Alert board using the same live history stream as the web UI: `/cgi/stream.sh?mode=plane-alert&date=all`. Legacy `pa_query.php` URLs are accepted for compatibility, but the app upgrades them to the live stream because `pa_query.php` can be stale. The stream is newline-delimited JSON (one JSON object per line); JSON arrays/objects and CSV exports remain supported as fallbacks.

| Key | Example Value
|-----|----------
| `planeAlertEnabled` | `True` (enables Plane-Alert mode as an available transport mode; including `plane-alert` in `systemModes` also enables it)
| `planeAlertSourceUrl` | `http://192.168.1.74:8083/cgi/stream.sh?mode=plane-alert&date=all` (live Plane-Alert stream used by the web UI; legacy `pa_query.php` URLs are upgraded automatically)
| `planeAlertFetchTimeout` | `90` (HTTP timeout in seconds; the full live history stream can be slower than ADS-B JSON)
| `planeAlertUserAgent` | Browser-like Chrome User-Agent (HTTP User-Agent sent to the Plane-Alert web proxy; override only if your proxy requires something specific)
| `planeAlertRefreshTime` | `30` (seconds between Plane-Alert background JSON refresh attempts)
| `planeAlertDisplayCount` | `30` (most recent Watchlist alerts to feature in the top-line rotation, capped at 30)
| `planeAlertLowerRowCount` | Blank (keeps the following alerts within the featured list). Set to `10` to show up to ten alerts after the featured one, including alerts outside the top-line rotation. `0` hides the lower rows. |
| `planeAlertMaxAgeHours` | `24` (optional maximum alert age in hours; blank means no age cap)
| `planeAlertTimeOffset` | `0` (additional manual correction for unusual sources; keep zero for a UTC source with `systemTimeZone=Europe/London`, which now adjusts GMT/BST automatically)
| `planeAlertTopLeftTemplate` | `{summary_left}` (highlight row left block)
| `planeAlertTopRightTemplate` | `{summary_right}` (highlight row right block)
| `planeAlertScrollTemplate` | `{detail}` (single scrolling row block)
| `planeAlertNextLeftTemplate` | `{loop_alert}` (lower-row aircraft detail left block)
| `planeAlertNextRightTemplate` | `{db_category}  {loop_info}` (lower-row category and aircraft detail right block)

If a legacy or copied URL omits the `:8083` port, the app adds it when targeting the Plane-Alert live stream to avoid fetching `/cgi/stream.sh` from the train web server on port 80. The Plane-Alert board interprets source timestamps as UTC (or their explicit ISO offset), filters by absolute age, converts to the configured `systemTimeZone`, then applies any optional manual `planeAlertTimeOffset` correction, sorts alerts newest first using the live stream `index` when present, falling back to `timestamp` for legacy JSON/CSV data, then displays callsign, tail/hex, equipment, owner/name, distance, altitude, database category/tags, and route when present. The default highlighted scroll line omits hex, position/bearing-style data, and observed time. Like ADS-B mode, the highlighted full-detail Plane-Alert record advances only after two completed scrolls; the lower rows show the following records up to `planeAlertLowerRowCount`. The display centers `systemLastLineText` when the end marker fits within the lower rows. The Plane-Alert board uses the same top-row layout as ADS-B and labels the clock row with `PLANE`. Plane-Alert data is refreshed in the background and cached before/while the mode is displayed, so slow history queries do not block OLED animation or mode transitions. The latest live-stream rows are selected by highest numeric `index`; the web UI row number is `index + 1`.

Plane-Alert display templates use `{variable}` placeholders. Available variables are: `{summary_left}`, `{summary_right}`, `{summary}`, `{detail}`, `{loop_alert}`, `{loop_info}`, `{loop_time}`, `{position}`, `{position_ordinal}`, `{display_name}`, `{call}`, `{tail}`, `{tail_or_hex}`, `{hex}`, `{index}`, `{raw_index}`, `{name}`, `{owner}`, `{equipment}`, `{aircraft_type}`, `{distance}`, `{altitude}`, `{db category}`, `{db_category}`, `{db tag1}`, `{db_tag1}`, `{db tag2}`, `{db_tag2}`, `{db tag3}`, `{db_tag3}`, `{route}`, `{timestamp}`, `{time}`, `{date_time}`, `{latitude}`, and `{longitude}`.

Example custom Plane-Alert mode layout:

```bash
planeAlertTopLeftTemplate={display_name} {tail_or_hex}
planeAlertTopRightTemplate={time}
planeAlertScrollTemplate={equipment}  {name}  {db_category}  {route}
planeAlertNextLeftTemplate={position_ordinal} {display_name} {tail}
planeAlertNextRightTemplate={db_category} {equipment}
```

If using two screens the following line needs to be added into /boot/config.txt which is achieved by using the 'Define DT overlays' option within the Device configuration screen on balenaCloud: `spi1-3cs`

![](images/overlays.png)


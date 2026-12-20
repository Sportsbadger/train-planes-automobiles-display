# Project handover — Train, Planes and Automobiles Display

- **Updated** 2026-12-20
- **Repository** https://github.com/Sportsbadger/train-planes-automobiles-display
- **Default branch** `Main4`
- **GitHub baseline** v0.7.11, merged PR #47 on `Main4`
- **Current development and device trial** v0.7.12, draft PR #48

This is the starting point for a future developer or AI session. Read this file, the [configuration guide](docs/04-configuration.md), and [CODE_REVIEW.md](CODE_REVIEW.md) before making changes. Treat the source and current Balena release as authoritative; do not assume the deployed code always matches GitHub HEAD.

## Progress through v0.7.12

| Versions | Changes |
|---|---|
| v0.7.0–v0.7.5 | Source reliability, cached rendering, SQLite ADS-B records, background observation writes and optional one-pixel horizontal pacing. |
| v0.7.6–v0.7.8 | Lower rows slide through pairs in the aircraft, Watchlist and Stats modes. Separate limits control featured and lower-row entries. Pair changes are 20% less frequent, with the extra time spent reading the rows. |
| v0.7.9–v0.7.10 | A standing-data callsign lookup fills missing routes. The route appears in the scrolling details, and long headline text is shortened to keep both sides readable. |
| v0.7.11 | Consistent Balena variable prefixes with legacy aliases, two ADS-B headline templates listed in the app definition, and a README reference for all 41 ADS-B placeholders. |
| v0.7.12 | Report FPS over the latest active interval and reset the measurement on screen blanking. Frame pacing is unchanged. |

See the [release notes](RELEASE_NOTES.md) for the change and verification log. The existing JSON records setting resolves to a sibling SQLite file with a one-time import. Keep the legacy JSON and back up the database off-device before changing the persistent `/data` mount.

## What the application does

A Raspberry Pi drives a 256×64 SSD1322 SPI OLED miniature departure board (one or two screens). The application rotates through the following ordered modes:

| Mode | Data source | Behavior |
|---|---|---|
| `train` | National Rail OpenLDBWS SOAP | Next departure, destination, calling points, time, status, platform and rotating subsequent departures. |
| `adsb` | Local readsb/tar1090 `aircraft.json` | Nearest filtered aircraft, configurable headline and scroll, rotating lower rows and optional route enrichment. |
| `adsb-records` | Local persistent SQLite | 24-hour, 7-day and all-time extreme metrics in rotating pairs. Samples the aircraft selected for the main display. |
| `plane-alert` | docker-planefence Plane-Alert NDJSON stream | Featured Watchlist alert and rotating lower rows. Legacy query URLs are translated. |

The screen shows a transition image between modes. It uses a background refresh executor, cached results, bitmap-cached text, and scroll completion synchronization. A missing aircraft/alert source can fall back to train mode. Data and credentials must be supplied by the operator.

## Hardware / deployment context

- Balena lists `rough-tea` and `slim-forest` (Pi Zero 2 W devices) and `spring-shadow` (original Pi). On 20 December, both Zero 2 W devices were updated to the v0.7.12 draft; `spring-shadow` was last seen offline and pinned to v0.7.11. The receiver running readsb and Plane-Alert is separate.
- Balena handles the board type. The hardware guide documents the OLED wiring and mounts. A past intermittent blanking issue was resolved by re-soldering a poor ground joint.
- The v0.7.11 migration moved 27 fleet settings to prefixed names and renamed five overrides on the original trial device. Matching temporary legacy overrides were later removed from `slim-forest`. Check actual device overrides before changing fleet settings or rolling back.
- Balena applies device overrides to the same variable name. The app then prefers the new name when both a canonical name and an alias reach it. Copy device overrides before adding new fleet defaults. When upgrading the older Pi, compare its legacy values with the new fleet settings and migrate any intended device differences before removing those aliases.
- Keep deployment secrets, device identifiers and installation-specific endpoints in Balena.

## Key settings to remember

Names are case-sensitive. Example values (not a complete copy of any private configuration):

```ini
systemTimeZone=Europe/London
systemModes=train,adsb,adsb-records,plane-alert
systemFallbackMode=train
systemModeCycleCount=1
systemTargetFPS=30
systemScrollSpeed=30
systemSmoothHorizontalScroll=True
systemLowerRowInterval=10
trainLoopDepartureCount=10
adsbDisplayCount=5
adsbLowerRowCount=10
adsbRouteLookupEnabled=True
adsbRouteDisplay=iata
adsbRecordsWindows=24hr,7 day,All Time
adsbRecordsStorePath=/data/adsb-records.json
planeAlertDisplayCount=5
planeAlertLowerRowCount=10
planeAlertTimeOffset=0
```

- `systemScrollSpeed` sets horizontal and vertical slide speed in pixels per second. Smooth horizontal mode caps each rendered update at one pixel. `systemLowerRowInterval` is the base interval before the app adds reading time.
- `systemModeCycleCount` takes precedence over `systemModeDurationSeconds`. Aircraft and Watchlist details scroll twice per entry, while Stats scrolls once per window. The display waits for the lower rows to finish their first pass. Train uses twice the configured cycle count.
- `systemTimeZone=Europe/London` with `planeAlertTimeOffset=0` handles GMT and BST for UTC alerts. A nonzero offset applies an additional correction.
- Configure `trainApiKey`, `trainDepartureStation`, `adsbSourceUrl`, `adsbHomeLat`, `adsbHomeLon` and `planeAlertSourceUrl` for the installation. The full [configuration guide](docs/04-configuration.md) includes the old-to-new mapping.

## Source map

| File | Purpose |
|---|---|
| `src/main.py` | Main OLED render loop, mode coordination, data loaders, fallback, view builders, scroll timing and prefetch. |
| `src/config.py`, `balena.yml` | Runtime environment parsing and deployment defaults. Keep both, documentation and tests aligned. Runtime parser is authoritative. |
| `src/scroll_sync.py` | Pure time-based scroll geometry, motion, completion counts, and train-loop frame calculation. |
| `src/departure_loop.py`, `src/trains.py`, `src/open.py` | Secondary train entries, NRE SOAP parsing and operating hours. |
| `src/adsb.py` | Aircraft fetch/parse, filters, route enrichment, formatters and templates. |
| `src/adsb_records.py`, `src/trim_adsb_records.py` | Migrates legacy JSON to transactional SQLite, rolling/all-time records, paging, trim and backup commands. |
| `src/data_sources.py`, `src/route_cache.py`, `src/display_runtime.py` | Background source adapters, asynchronous route cache, cycle/metadata/frame helpers. |
| `src/plane_alert.py` | Source URL normalization, JSON/NDJSON/CSV decoding, latest alert selection and templates. |
| `src/refresh_cache.py`, `src/transport_modes.py`, `src/bitmap_cache.py` | Background caches, mode transitions, bitmap LRU. |
| `src/images/transitions/`, `src/fonts/` | Packaged images and fonts. Must remain present in the container. |
| `tests/`, `Dockerfile`, `.github/workflows/` | Tests, Python 3.12 Alpine image and CI/deployment workflow. |

## Testing and deployment

Obtain the current source, create a feature branch from the latest `Main4`, and submit a PR. Keep configuration changes backward-compatible. The unit tests can be run without GPIO or an internet connection once the dependencies are installed:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install pytest -r requirements-common.txt
PYTHONPATH=src python -m pytest -q
```

The application image uses Python 3.12. The Python tests and ARMv6/ARM64 container build checks run on PRs without deploying. For a device trial, build a Balena draft, pin the intended Pi, and verify the running release and startup logs before testing the OLED. GitHub merge and Balena deployment are separate steps.

### Scroll-speed acceptance checklist

1. Confirm the main service starts and each of the four modes appears.
2. Check steady horizontal motion and readable pauses between lower-row slides. Use the same FPS and scroll settings for any comparison.
3. Check the headline with long templates and verify a known route appears in the scrolling details when available.
4. Verify that the secondary rows finish rotating, mode transitions work, and empty or unavailable feeds recover.
5. Check blanking hours, persisted statistics and effective FPS after an app restart. Record any differences by Pi model.

## Current development status

- The operator reported that `rough-tea` showed about 38 FPS after three days, although its display looked smooth. Luma 2.6.0's previous calculation averaged over the whole app runtime, including scheduled blanking. This is a plausible explanation; it does not rule out a real slowdown at other times.
- [PR #48](https://github.com/Sportsbadger/train-planes-automobiles-display/pull/48) is open as a draft against `Main4`. Python 3.12 CI passed 174 tests; container builds passed for both Pi Zero and Pi Zero 2 W.
- On 20 December, Balena draft release **4596933** (`0.7.12-1797777641206`) was pinned to `rough-tea`. Balena showed update complete, matching current and target releases, and the main service running. Startup reported a 60 FPS target, 30 px/s scroll speed and fast OLED packing enabled. Initial active-interval readings were 58.58, 59.34 and 59.28 FPS. These are immediate post-update readings, not a long-running test.
- Later on 20 December, `slim-forest` was pinned to the same draft release. Balena showed update complete, current and target releases matching, and the main service running; its first recent active reading was 58.46 FPS against a 60 FPS target.
- Next: check the devices resume normally after overnight blanking and report recent active FPS without the blanking period depressing it; observe display smoothness and mode rotation. Then consider merging PR #48 or updating `spring-shadow`.
- v0.7.11 is Balena release **4577445** and remains the rollback target. Before rolling back to a release older than v0.7.11, copy effective values to legacy variable names at device scope. The [improvement backlog](CODE_REVIEW.md) retains earlier review findings.

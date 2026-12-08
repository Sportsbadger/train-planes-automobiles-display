# Project handover — Train, Planes and Automobiles Display

**Updated:** 2026-12-07
**Repository:** https://github.com/Sportsbadger/train-planes-automobiles-display  
**Working branch:** `Main4` (default; note the capital M)  
**Baseline before this change:** `0712cff71c644f94a7a9fcf2f622c018d394b2d8`, merged PR #38.

This is the starting point for a future developer or AI session. Read this file, the [configuration guide](docs/04-configuration.md), and [CODE_REVIEW.md](CODE_REVIEW.md) before making changes. Treat the source and current Balena release as authoritative; do not assume the deployed code always matches GitHub HEAD.

## Latest upgrade: v0.7.0

See [RELEASE_NOTES.md](RELEASE_NOTES.md) for the reliability/performance upgrade and verification checklist. The user approved priorities 1–6, 8–14, 16, 18–24 from the backlog, and explicitly deferred 7, 15 and 17. The original Zero-to-Zero-2-W intermittent screen blanking was traced to a poor ground solder joint and resolved by re-soldering; it was not a software crash.

Important migration: the existing JSON records setting now resolves to a sibling SQLite file, with one-time import. Keep the legacy JSON and back up the new database off-device. Do not change the existing /data volume mount without checking persistence. Set `planeAlertTimeOffset=0` with `TZ=Europe/London` for automatic UK daylight-saving handling. The new CI performs Python tests and ARMv6/ARM64 container builds without deploying. The merged release and actual Balena deployment must be verified separately.

## What the application does

A Raspberry Pi drives a 256×64 SSD1322 SPI OLED miniature departure board (one or two screens). The application rotates through the following ordered modes:

| Mode | Data source | Behavior |
|---|---|---|
| `train` | National Rail OpenLDBWS SOAP | Next departure, destination, calling points, time, status, platform and rotating subsequent departures. |
| `adsb` | Local readsb/tar1090 `aircraft.json` | Nearest filtered aircraft, detail scrolling, optional route enrichment via adsb.lol, followed by subsequent aircraft. |
| `adsb-records` | Local persistent JSON | 24-hour, 7-day and/or all-time extreme metrics, paginated into pairs. Currently samples display-selected aircraft, not the whole receiver feed. |
| `plane-alert` | docker-planefence Plane-Alert NDJSON stream | Latest alert rows, summary, details, category and time. Legacy query URLs are translated. |

The screen shows a transition image between modes. It uses a background refresh executor, cached results, bitmap-cached text, and scroll completion synchronization. A missing aircraft/alert source can fall back to train mode. Data and credentials must be supplied by the operator.

## Hardware / deployment context

- The primary display Pi has been upgraded from Raspberry Pi Zero v1 to Zero 2 W (64-bit BalenaOS). Both were registered in the same fleet; the original was offline during the December 2026 configuration update. The receiver running readsb/planefence is a separate device on the local network.
- Balena handles board/device type; application values should not depend on the Pi CPU model. The OLED wiring and mounts are in the hardware documentation.
- Balena fleet variables were cleaned up: current `transportModeCycleCount`, `transportModeDurationSeconds`, `transportTransitionDurationSeconds`, corrected `adsbRouteApiUrl`, stricter ADS-B age, shorter route timeout, direct live Plane-Alert URL and winter time offset. Obsolete `alerts*` variables were removed. The update was verified in Balena; deployment of this new scroll code is a separate step.
- Keep fleet and device overrides distinct: a device override takes precedence. Do not put API keys, exact receiver/home locations, private network URLs, device IDs or credentials in the public repository.

## Key settings to remember

Names are case-sensitive. Example values (not a complete copy of any private configuration):

```ini
TZ=Europe/London
transportModes=train,adsb,adsb-records,plane-alert
transportFallbackMode=train
transportModeCycleCount=1
transportModeDurationSeconds=60
transportTransitionDurationSeconds=5
targetFPS=70
scrollSpeed=30
loopDepartureInterval=10
loopDepartureCount=5
adsbDisplayCount=5
adsbMaxAgeSeconds=30
adsbRefreshTime=10
adsbRouteLookupEnabled=True
adsbRouteApiUrl=https://api.adsb.lol/api/0/routeset
adsbRouteFetchTimeout=4
adsbRouteDisplay=iata
adsbRecordsWindows=24hrs
adsbRecordsStorePath=/data/adsb-records.json
planeAlertDisplayCount=5
planeAlertRefreshTime=30
planeAlertTimeOffset=0
```

- `scrollSpeed` is new in this change: pixels per second, default 50, recommended trial 30. It is independent of `targetFPS`. Clamped to 1–200; malformed or non-finite values default to 50. The original nominal scroll rate is preserved at 50. The value applies to both horizontal text and vertical train transitions. Lower FPS can mean visually less smooth movement, not slower intended motion.
- `transportModeCycleCount=1` takes precedence over the duration setting. Aircraft and Plane-Alert details scroll twice, statistics once. Train runs use twice the configured cycle count. v0.7.0 counts completed entries/pages rather than estimating cycle duration.
- `planeAlertTimeOffset=0` is the recommended setting year-round if the source emits UTC. Timezone conversion is automatic; a nonzero value is an additional manual correction.
- `apiKey`, `departureStation`, `adsbSourceUrl`, `adsbHomeLat`, `adsbHomeLon` and `planeAlertSourceUrl` must be configured privately for the installation. Direct Plane-Alert URL: `http://<receiver>:8083/cgi/stream.sh?mode=plane-alert&date=all`; ADS-B URL: `http://<receiver>/readsb/data/aircraft.json`.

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

The application image uses Python 3.12. The independent Python tests workflow and ARMv6/ARM64 container build checks run on PRs without deploying. For actual deployment, use the operator's existing Balena CLI/dashboard workflow, verify the intended fleet and device release, and do not expose the API key. Do not deploy directly from an unreviewed PR.

### Scroll-speed acceptance checklist

1. Deploy the reviewed revision to the Zero 2 W and confirm the main service starts and each of the four modes appears.
2. Set `scrollSpeed=30` in Balena and leave `targetFPS=70`. Verify steady readable horizontal movement and vertical train transitions. Compare with 50 and adjust by preference.
3. Set the same scroll value on the slower Pi (if available); observe comparable pixel travel per second, accepting lower frame smoothness on constrained hardware.
4. Ensure each aircraft/alert gets two scrolls, each stats page one, train lower rows retain their 10-second period and columns remain aligned. Test empty list and unavailable source.
5. Confirm blanking and mode transition images, refresh and persisted records survive normal app restart. Check logs, effective FPS, CPU, memory and visual readability. Capture outcomes in a follow-up change to this file.

## Current development status

- PRs #41 and #42 are merged into the baseline of v0.7.0. No separate Pi model selector is needed.
- v0.7.0 implements the user-selected reliability, performance, freshness, backup and maintainability items. The original review and updated status are in `CODE_REVIEW.md`.
- The Python 3.12 local suite covers both single and dual headless displays, data failures and full mode rotation. ARM container builds and physical OLED acceptance are separate gates.
- No production deployment is included. Review the PR, back up existing records and verify the release in Balena rather than assuming a merge deploys.

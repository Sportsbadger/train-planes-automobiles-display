![Train departure display logo](assets/full-logo.png)

**A miniature UK railway departure board for a Raspberry Pi Zero and one or two 256 × 64 SPI OLEDs.** View live National Rail departures, nearby aircraft, ADS-B statistics and a Plane-Alert watchlist on the same display. Train data comes from the National Rail Enquiries OpenLDBWS API. [National Rail Enquiries](https://www.nationalrail.co.uk/)

## Display modes

| Mode in `systemModes` | What the display shows |
|---|---|
| `train` | The next departure and its calling points, followed by pairs of upcoming trains. The board supports destination and platform filters. |
| `adsb` | Nearby aircraft ranked by distance from your receiver. The top line shows the featured aircraft, the detail line scrolls horizontally, and the lower rows slide through following aircraft. |
| `adsb-records` | Highest and lowest altitude, fastest and slowest speed, nearest and furthest distance, and strongest climb and descent. Statistics are stored locally, with boards for the last 24 hours, last 7 days and all time. |
| `plane-alert` | Watchlist alerts from the docker-planefence Plane-Alert history feed. The top lines feature one alert while the lower rows rotate through following alerts. |

Two OLEDs can show different train platforms from the same Raspberry Pi. The repository includes 3D-printable desktop and hanging cases. [Build guide](docs/01-getting-started.md)

![Miniature departure board project](assets/blog-header.jpg)
![Assembled miniature departure display](docs/images/completed-unit.jpg)

## How to build

**Check out [the documentation](/docs/01-getting-started.md) for full hardware/software requirements and complete build guide.**

- [Getting Started](/docs/01-getting-started.md)
- [Connecting the display to the Pi](/docs/02-connecting-the-display-to-the-pi.md)
- [Assembling the Case](/docs/03-assembling-the-case.md)
- [Configuration](/docs/04-configuration.md)

## Quick start (balenaCloud)

The recommended deployment path uses balenaCloud for fleet management and OTA updates.

[![balena deploy button](https://balena.io/deploy.svg)](https://dashboard.balena-cloud.com/deploy?repoUrl=https://github.com/Sportsbadger/train-planes-automobiles-display&defaultDeviceType=raspberry-pi)

1. Create a balenaCloud account.
2. Deploy using the button above.
3. For train mode, set `trainApiKey` to your OpenLDBWS key and `trainDepartureStation` to your station code. Add any station, platform or hours settings you need. [Configuration](docs/04-configuration.md#train-settings)
4. Set `systemModes` to the boards you want, in display order. For all four, use `train,adsb,adsb-records,plane-alert`. For ADS-B and Stats, set `adsbSourceUrl` to your readsb/tar1090 `aircraft.json` feed and set `adsbHomeLat` and `adsbHomeLon` for ranking by distance. For Watchlist, set `planeAlertSourceUrl` to your Plane-Alert history feed. [ADS-B setup](docs/04-configuration.md#ads-b-aircraft-mode-optional) · [Watchlist setup](docs/04-configuration.md#plane-alert-mode-optional)

## Configuration overview

| Prefix | Applies to | Examples |
|---|---|---|
| `system` | Display, clock, animation and mode rotation | `systemTimeZone`, `systemModes`, `systemScrollSpeed` |
| `train` | Train feed and departure board | `trainApiKey`, `trainDepartureStation`, `trainLoopDepartureCount` |
| `adsb` | Live aircraft and ADS-B statistics | `adsbDisplayCount`, `adsbTopLeftTemplate`, `adsbRecordsWindows` |
| `planeAlert` | Watchlist | `planeAlertSourceUrl`, `planeAlertDisplayCount`, `planeAlertLowerRowCount` |

Existing names such as `scrollSpeed`, `loopDepartureCount` and `transportModes` still work. The new name takes precedence if both are set. When migrating a fleet, copy any device overrides to their new names before setting the corresponding fleet variables. [Full list of names and legacy aliases](docs/04-configuration.md#variable-names)

Use `systemModeDurationSeconds` for timed rotation, or set `systemModeCycleCount` to rotate after completed display cycles. `systemTransitionDurationSeconds` controls the pause between modes. [Mode rotation settings](docs/04-configuration.md#system-settings)

### Row counts and animation

| Mode | Main display | Lower two rows |
|---|---|---|
| Train | Next departure | `trainLoopDepartureCount` limits upcoming departures, two at a time. Default `10`, range `2–10`. |
| ADS-B | `adsbDisplayCount` sets the number of featured aircraft | `adsbLowerRowCount` sets how many aircraft after the featured one can appear below it. |
| Watchlist | `planeAlertDisplayCount` sets the number of featured alerts | `planeAlertLowerRowCount` sets how many alerts after the featured one can appear below it. |
| Stats | `adsbRecordsWindows` selects the periods | `adsbRecordsLowerRowCount` limits the metrics in the lower rows for each period. |

For example, `adsbDisplayCount=5` with `adsbLowerRowCount=10` can show aircraft ranked 6–15 beneath the fifth featured aircraft when the feed has enough entries. For ADS-B and Watchlist, a blank lower-row limit keeps the rotation within the featured list. A blank Stats limit shows all available metrics. Set any of these three limits to `0` to hide those rows.

`systemScrollSpeed` controls horizontal text and the vertical slide in pixels per second, independently of `systemTargetFPS`. The default is `50`. Set `systemSmoothHorizontalScroll=True` to limit horizontal movement to one pixel per rendered update. `systemLowerRowInterval` sets the base time between row changes. The display adds 25% to that interval as reading time while keeping the same vertical slide speed. ADS-B, Watchlist and Stats can choose a shorter base interval to fit their detail scrolls. [Scroll settings](docs/04-configuration.md#scroll-speed-on-different-raspberry-pi-models)

Data refreshes and statistics writes run in the background. The app reuses cached views where possible and skips redundant OLED transfers. Set `systemFastOledPacking=True` to try faster SSD1322 pixel packing, or `systemPerformanceTiming=True` to log refresh and scroll timings. [Performance settings](docs/04-configuration.md#system-settings)

### Route lookup and statistics

- Set `adsbRouteLookupEnabled=True` to add origin and destination when available. Lookup runs in the background. If the primary service has no match, the app checks Virtual Radar Server standing data by callsign. These published routes can differ from the actual flight path. Select `iata`, `icao` or `city` with `adsbRouteDisplay`. [Route settings](docs/04-configuration.md#ads-b-aircraft-mode-optional)
- ADS-B Stats records observations from the aircraft selected for the display. It stores records in SQLite under `/data` and imports the older JSON format on first use when applicable. Choose the periods with `adsbRecordsWindows`. [Statistics backup and maintenance](docs/04-configuration.md#trimming-ads-b-statistics)

## Customise the ADS-B display

The default top line shows rank and callsign on the left, with aircraft type, speed, distance and altitude on the right. The default detail line includes the route. Long custom headlines are shortened so the left and right text stay separate.

Set these variables in Balena. Use placeholders in the order you want, separated by spaces or your own text.

| Variable | Where it appears | Example |
|---|---|---|
| `adsbTopLeftTemplate` | Top line, left | `{position_ordinal}  {display_name}` |
| `adsbTopRightTemplate` | Top line, right | `{distance}  {altitude}` |
| `adsbScrollTemplate` | Scrolling detail line | `{route}  {description}  {bearing}  {heading}  {ground_speed}  {mach}  {squawk_label}` |
| `adsbNextLeftTemplate` | Lower rows, left | `{position_ordinal}  {display_name}  {aircraft_type}` |
| `adsbNextRightTemplate` | Lower rows, right | `{speed}  {distance}  {altitude}` |

You can use the same placeholders in all five ADS-B templates. Fields such as route, Mach and true airspeed depend on the data available for each aircraft. [Watchlist template settings](docs/04-configuration.md#plane-alert-mode-optional)

### ADS-B placeholders

#### Aircraft and route

| Field | Displays |
|---|---|
| `{display_name}` | Callsign, falling back to registration or ICAO hex ID |
| `{flight}` | Broadcast callsign, e.g. `BAW117` |
| `{registration}` | Tail registration, e.g. `G-STBA` |
| `{hex}` | Uppercase ICAO aircraft ID |
| `{aircraft_type}` | Aircraft type code, e.g. `B77W` |
| `{description}` | Aircraft description, e.g. Boeing 777-300ER |
| `{route}` | Origin and destination, e.g. `LHR-JFK` |
| `{origin}` · `{destination}` | Origin or destination on its own, e.g. `LHR` or `JFK` |
| `{position}` · `{position_ordinal}` | Rank on the display, e.g. `1` or `1st` |

#### Position and movement

| Field | Displays |
|---|---|
| `{distance}` · `{distance_nm}` | Receiver distance, e.g. `12nm`, or the raw number in nautical miles |
| `{bearing}` · `{bearing_deg}` | Direction from the receiver to the aircraft, e.g. `brg 090deg`, or the raw degrees |
| `{heading}` · `{track_deg}` | Direction the aircraft is moving, e.g. `E 090`, or the raw degrees |
| `{latitude}` · `{longitude}` | Aircraft coordinates in decimal degrees |
| `{altitude}` · `{altitude_ft}` | Altitude, e.g. `38000ft` or `Ground`, or raw feet |
| `{speed}` · `{ground_speed}` · `{ground_speed_kt}` | Ground speed as `460kt`, `gs 460kt` or `460` |
| `{true_air_speed}` · `{true_air_speed_kt}` | True airspeed as `tas 488kt` or `488` |
| `{summary_speed}` | True airspeed when available, otherwise ground speed, e.g. `488kt` |
| `{mach}` · `{mach_value}` | Mach as `mach 0.85` or `0.85` |
| `{vertical_rate}` · `{vertical_rate_fpm}` | `climb 128fpm`, `desc 128fpm` or `level`, or signed feet per minute |
| `{squawk}` · `{squawk_label}` | Transponder code as `1234` or `sq 1234` |
| `{seen}` · `{seen_seconds}` | Last observation age as `seen 3s` or raw seconds |

#### Ready-made groups

| Field | Displays |
|---|---|
| `{detail}` | Default scroll line with route, description, bearing, track, speeds, Mach, vertical rate, squawk and hex ID |
| `{summary_left}` | Display name and route |
| `{summary_right}` | Registration, type, preferred speed, distance and altitude |
| `{summary}` | Both summary groups together |
| `{loop_aircraft}` | Rank, display name and type |
| `{loop_info}` | Ground speed, distance and altitude |

## Local development (headless)

You can run the display loop on a development machine without a connected OLED by using `systemHeadless=True`.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-common.txt
export trainApiKey="your-openldbws-api-key"
export trainDepartureStation="PAD"
export systemHeadless="True"
python src/main.py
```

If you are running on a Raspberry Pi with the OLED attached, omit `systemHeadless` to render to the display.

For Raspberry Pi installations use `requirements.txt` (includes native GPIO and SPI drivers).
See the [release notes](RELEASE_NOTES.md) for recent changes, reliability improvements and the statistics migration procedure. For development context, see the [project handover](PROJECT_HANDOVER.md) and [improvement backlog](CODE_REVIEW.md).

## Credits

This is a fork of [this repo](https://github.com/chrisys/train-departure-display)

"These are the credits from the originator of this work - [Chris Crocker-White ](https://github.com/chrisys) - full credit goes to them. 

A big thanks to [Chris Hutchinson](https://github.com/chrishutchinson/) who originally started this project and inspired me to develop it further. [Blake](https://github.com/ghostseven) made some further improvements and this project was forked from [there](https://github.com/ghostseven/UK-Train-Departure-Display).

The fonts used were painstakingly put together by `DanielHartUK` and can be found on GitHub at https://github.com/DanielHartUK/Dot-Matrix-Typeface - A huge thanks for making that resource available!

Thanks to [@jajasilver](https://github.com/jajsilver/UK-Train-Departure-Display-NRE) and [@MatthewAscough](https://github.com/MatthewAscough/UK-Train-Departure-Display-NRE) for forming the basis of the OpenLDBWS implementation.

Thanks to [@cr3ative](https://github.com/cr3ative) and [@CalamityJames](https://github.com/CalamityJames) for the huge performance improvements and clean up in v0.5.0."


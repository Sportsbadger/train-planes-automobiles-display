# Release 0.7.12 — recent FPS reporting

- The FPS log now measures the latest active render interval and resets when the screen blanks. Overnight blanking no longer depresses the reported active frame rate. This changes reporting only, not frame pacing.
- Python 3.12 CI passed 174 tests. Raspberry Pi Zero and Zero 2 W container builds passed.
- On 20 December 2026, draft Balena release 4596933 was pinned to `rough-tea`. The update completed and the main service ran with a 60 FPS target; initial recent readings were 58.58, 59.34 and 59.28 FPS.
- Later the same day, `slim-forest` was updated to the same draft; the main service started and reported an initial 58.46 FPS against its 60 FPS target.
- The overnight blanking/wake-up check and longer-running observation are pending. PR #48 remains a draft; `spring-shadow` was not updated in this trial.

# Release 0.7.11 — clearer display settings

- Settings use the `system`, `train`, `adsb` and `planeAlert` prefixes. Existing names still work. Keep matching device overrides when migrating fleet variables.
- The Balena app definition lists `adsbTopLeftTemplate` and `adsbTopRightTemplate` for customising the top line.
- The README lists the four display modes, the settings by prefix, and all 41 ADS-B template placeholders.
- The Python 3.12 suite passed 173 tests, including legacy settings, precedence, local-time handling, and headless ADS-B headline rendering.
- The Balena trial migrated 27 fleet settings and five device overrides. The older release retains its legacy settings as device overrides. During the fleet cleanup the trial service restarted several times and the OLED went blank. Logs then showed v0.7.11 rendering at about 26 FPS, and the operator confirmed the OLED recovered.

# Release 0.7.10 — readable ADS-B headlines

- The ADS-B headline shows the callsign on the left and aircraft figures on the right. The route appears in the scrolling details. Long headline templates are shortened to fit.

# Release 0.7.9 — ADS-B route lookup fallback

- When the configured route service has no match, enabled ADS-B route lookups can use published Virtual Radar Server routes by callsign. The default scrolling detail includes the route when available, and cached results can appear when the next aircraft is displayed in the same cycle.

# Release 0.7.8 — slower lower-row rotation

- Lower-row pairs change 20% less often. The extra time goes into the pause between pairs. The vertical slide and horizontal text use the configured scroll speed.

# Release 0.7.7 — lower-row display limits

- ADS-B, Watchlist and Statistics have separate limits for the lower two rows. ADS-B and Watchlist can show entries beyond the featured top-line rotation.

# Release 0.7.6 — scrolling summary rows

- The lower two rows slide through upcoming aircraft in ADS-B and Watchlist, and through each period's records in Statistics. The display shows at least one full pass through the lower rows before advancing the featured entry or statistics period.

# Release 0.7.5 — horizontal scroll pacing trial

- Set `smoothHorizontalScroll=True` per device to limit horizontal text to one pixel per rendered update. The configured `scrollSpeed` remains the speed ceiling. Slow frames extend the scroll instead of making the text jump to catch up.

# Release 0.7.4 — display efficiency trial

- ADS-B observation writes use a bounded background queue. The writer prefers a scroll pause or static transition and stops waiting for a pause after two seconds. Normal shutdown drains submitted batches and observations retain their capture times.
- Rail prepares its view while the startup or transition image is still displayed, then reuses it if the same data is current.
- ADS-B Stats query only the configured windows. Saving observations, retaining history and updating all-time records continue independently of that selection.

# Release 0.7.0 — reliability and performance

Release candidate following the scroll-speed and stalled-transition fixes (PRs #41 and #42).

## User-visible changes

- National Rail requests now check HTTP status, handle SOAP faults and tolerate missing optional fields, empty boards, bus services and split-train calling points.
- Failed refreshes retain the last good result for up to three refresh intervals, with bounded retry backoff and unavailable/fallback states. A successful empty board is not treated as a failed fetch.
- Mode cycle counts use completed entries rather than an estimated duration. Train runs still cover two passes per configured cycle. Fresh prefetched snapshots are reused at transitions.
- Plane-Alert timestamps are converted from UTC or their explicit offset to `TZ`; `planeAlertTimeOffset=0` is recommended for automatic GMT/BST. Nonzero offsets are additional corrections, not seasonal settings.
- ADS-B uses `seen_pos` when available, falls back to `seen` for older feeds, and skips rows without usable age information. Statistics still sample display-selected aircraft, not the entire receiver stream.
- Optional route requests run separately, using a bounded route cache and persistent HTTP session. Flights can display before route enrichment is available.
- Train lower rows are pre-rendered in synchronized pairs, scroll duration metadata is reused, redundant display transfers are skipped (with a periodic full resend), and text/clock bitmap caches have byte limits.
- Unchanged Plane-Alert history responses of reasonable size are reused; changed histories use bounded top-N selection rather than sorting every record. The source may still return its complete history.

## Historical ADS-B statistics migration and rollback

`adsbRecordsStorePath=/data/adsb-records.json` remains valid. Version 0.7.0 automatically and transactionally imports the JSON into `/data/adsb-records.sqlite3` on first access. The existing JSON is not overwritten. If a SQLite path is configured directly, that file is used instead.

The new database appends observations, prunes the rolling week via a timestamp index, updates only changed all-time records and calculates rolling boards on demand. It serializes writes and supports backups while the app is running. See [configuration](docs/04-configuration.md#trimming-ads-b-statistics) for backup and trim commands.

**Before deploying:** back up the old JSON off-device and confirm that the existing `/data` mount persists across Balena application updates. This release deliberately does not change the mount, because doing so could hide the existing data. After the migration, take a SQLite backup and verify the displayed historic extrema and hit counts. Rolling back the application to 0.6.2 reads the original JSON, not new observations collected in SQLite.

## Verification

- **134 Python 3.12 host tests passed**, covering the existing suite and new cache, SOAP, time zone, mode progression, route, SQLite migration/backup, concurrency and headless dual-display scenarios.
- Synthetic local comparison: 250 refreshes of five aircraft (1,250 observations) took **1.02 s** with the former JSON implementation versus **0.08 s** with SQLite and deferred board construction on the development Mac (about 13× faster). Final store sizes were approximately 201 KB and 86 KB respectively, excluding transient SQLite journals. These are development-host results, not a measurement of actual Pi CPU, SD-card writes or OLED performance.
- The Raspberry Pi container workflow builds both ARMv6 (Zero/Zero W) and ARM64 (Zero 2 W) images without deploying to Balena. Physical validation remains necessary for the real OLED, SPI wiring, persistent data and frame rate.
- Common dependencies are pinned separately from hardware dependencies. Headless tests do not import GPIO or initialize real SPI. The previous upstream automatic Balena deployment workflow has been replaced with non-deploying build checks.

## Deployment acceptance checklist

1. Confirm both architecture build checks and Python tests pass on the PR.
2. Back up existing records, confirm `TZ=Europe/London` and `planeAlertTimeOffset=0`, and note current frame rate/CPU/memory in Balena.
3. Deploy the reviewed version, check startup reports v0.7.0, and verify historical records were migrated.
4. Observe all four board modes and an entire cycle, including train columns, empty data, temporarily unavailable feeds and resumed connectivity.
5. Compare CPU, memory, FPS, and records-store growth under the same settings as the previous release. Validate both Pi models if available.

Not included by request: general numeric/coordinate validation of incoming aircraft or alert payloads; receiver-wide statistics; changes to the scheduled blanking/operating-hours semantics. There is no production deployment in this change.

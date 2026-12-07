# Code review and improvement backlog

**Review date:** 2026-12-06  
**Baseline:** `Main4`, commit `0712cff71c644f94a7a9fcf2f622c018d394b2d8` (PR #38).  
**Scope:** application Python modules, unit tests, Docker/Balena manifests, documentation and CI. Findings are from static inspection, not production benchmarks. Except for the scroll-related items marked implemented, they are proposals; tackle them in separate tested changes.

## Status after the 0.7.0 upgrade

The original findings below are retained as review evidence. PR #41 supplied National Rail timeouts and a transition wait ceiling; PR #42 supplied scroll improvements. Release 0.7.0 addresses the following selected backlog:

| Finding | Status in 0.7.0 |
|---|---|
| BUG-01–BUG-06 | Implemented: HTTP/SOAP handling, train parsing, cache recovery, completed-entry cycle counts, reuse of prefetched data, and automatic timezone conversion. |
| BUG-07 | Deferred by user (general input numeric validation). |
| BUG-08 | Position freshness implemented; receiver-wide statistics deliberately deferred. |
| BUG-09 | Implemented: importable main, guarded runtime, both screens headless, integration tests. |
| BUG-10 | Render elapsed timing uses monotonic time; operating-hours/blanking schedule semantics not changed by request. |
| BUG-11 | Implemented: transactional SQLite migration, serialized record writes, pre-trim and manual backups; legacy JSON preserved. |
| PERF-01–PERF-06 | Implemented: cached duration metadata, incremental persistent store, async route cache, unchanged history reuse/top-N selection, pre-rendered train pairs, frame deduplication, bounded bitmap caches. The source may still return all alerts. |
| MAINT-01–MAINT-05 | Implemented code refactoring, safe typed config/defaults, version and release process, pinned dependencies, non-deploying ARM CI and headless regression tests. Real Pi build and physical acceptance results are separate verification gates. |

See [Release 0.7.0](RELEASE_NOTES.md) for migration, benchmarks and deployment acceptance. The old recommendations below describe the original review, not an outstanding list of already-completed items.

## Implemented in the scroll-speed change

| ID | Finding | Resolution |
|---|---|---|
| SC-01 | Text animation advanced one pixel per snapshot, so hardware and FPS affected speed. | `scrollSpeed` sets elapsed-time pixels/second; pauses use seconds, not frames. |
| SC-02 | The three lower train columns independently advanced shared global counters, making their vertical scroll phase differ. | Sample one monotonic frame timestamp for each column and both displays. Use non-overlapping pairs, including an odd final departure. |
| SC-03 | Duration estimates were tied to FPS and included a viewport-width distance that the bitmap did not travel. | Use the same geometry and speed as rendering, plus a small snapshot-boundary allowance. |
| SC-04 | Empty aircraft/alert lists created a completion tracker without a scrolling renderer, indefinitely blocking mode changes. | Create a completion tracker only when data exists. Empty boards remain eligible to rotate. |
| SC-05 | Statistics paging converted an exact scroll entry index into floating-point elapsed time and back, which can select the preceding page when the new scroll duration is fractional. | Pass the page index directly when available, retaining the elapsed-time API for other callers. |

## Priority 1 — correctness / reliability

| ID | Finding and evidence | Proposed fix and acceptance test |
|---|---|---|
| BUG-01 | `trains.py:loadDeparturesForStation` makes a POST without a timeout or status check. Slow NRE requests can occupy an executor worker indefinitely and keep the next-mode transition visible. | Set a bounded configurable connect/read timeout; check the response and translate SOAP faults, HTTP errors and malformed XML into explicit source errors. Test timeout, HTTP 500, SOAP fault and recovered response without touching the OLED. |
| BUG-02 | `trains.py:ProcessDepartures` assumes XML namespace prefixes and optional values exist; some split-train calling-point branches append a list to `CallListJoined` and then attempt string `join`. `loadData` also indexes `departures[0]` without guarding an empty list. | Normalize namespaces, optional/empty nodes, missing operator, absent times and single/multiple calling points. Use fixtures for split services with a single calling point in one portion, zero trains, bus-only, cancellation, and missing platform. |
| BUG-03 | `refresh_cache.py` retains previous results on thrown exceptions, but source loaders return `False` for many failures; that sentinel is recorded as a successful fetch and replaces the last good snapshot. Exceptions are retained without being surfaced consistently. | Separate success (including valid empty list), failure and stale states; retain last good result with age and error metadata, retry with bounded backoff. Test success → failure → recovery; verify fallback does not display stale data indefinitely. |
| BUG-04 | `main.py:update_mode_state` uses elapsed time and the longest possible entry duration to approximate `transportModeCycleCount`. Actual scroll completion advances entries independently; short entries can repeat and a cycle may cut off after a refresh or blank period. | Count completed entries/pages and cycles explicitly; reserve elapsed-time switching for duration mode. Test mixed-length detail lines, 5 planes, odd train counts, multiple stats pages, dual displays and blank/unblank. |
| BUG-05 | `main.py` starts a forced refresh on a mode switch even if prefetch for that mode has just completed. The transition waits for the redundant request. A 90-second Plane-Alert read can noticeably stall the rotation. | Reuse fresh prefetched snapshots and await only in-flight/missing data, with an upper transition deadline and an explicit stale/unavailable state. Test a completed prefetch, in-flight prefetch, timeout and failed refresh. |
| BUG-06 | `plane_alert.py` strips timezone info and adds a fixed hour offset. DST changes in the UK or ISO timestamps with explicit offsets can cause inaccurate display/filtering. | Keep timezone-aware timestamps and compare in UTC; convert for presentation using `ZoneInfo(TZ)`. Define backward compatibility for the manual offset; test winter, summer, DST boundaries and non-UTC offset strings. |
| BUG-07 | `adsb.py`, `plane_alert.py`, `adsb_records.py` optional number converters accept NaN/Infinity for floats, and `int(round(inf))` can raise `OverflowError`. Invalid coordinates or metrics can poison records or abort an entire refresh. | Validate finite numbers and coordinate/metric ranges, skip a bad row rather than the whole payload, clamp rounding at the haversine boundary. Test bad data, invalid geodetic positions and recovery. |
| BUG-08 | `main.py:loadAdsbData` stores only the display-limited aircraft returned by `parse_aircraft`. `seen` tracks last message, not necessarily last position, and missing `seen` becomes zero. Record observations are timestamped at fetch time. | Decide whether stats should be display-sample or receiver-wide; document the contract. Validate positional freshness (`seen_pos` where available) and observation timestamps. If receiver-wide is chosen, separate collection from display selection. Test non-selected candidates and stale positions. |
| BUG-09 | `main.py` imports GPIO at module load even in headless mode; `dualScreen` still initializes real SPI in headless mode. The runtime starts at import, so test code cannot import render functions safely. | Move runtime into `main()` and guard it; defer GPIO/SPI imports/initialization; use noop for both displays headless. Add an integration harness using fake devices and a bounded render loop. |
| BUG-10 | `main.py` mixes wall-clock `time.time()` for redraw/FPS with monotonic for mode/cache timing. `open.py` uses inclusive endpoints and equal start/end means all day; blanking pauses the loop without resetting its phase. | Use monotonic for elapsed timers; wall time only for clock/operating-hours. Define end-exclusive hours and wake behavior; test midnight, time changes, identical endpoints, blank/wake. |
| BUG-11 | `adsb_records.py` uses a fixed `.tmp` path for write/replace and trims via a separate CLI. Concurrent trim and app writes could overwrite a newer update; stored all-time entries cannot be matched by aircraft hex (they don't store it). | Serialize writes or use transactional storage. Keep explicit backups, unique temp files/locking and update schema with aircraft identifier if wanted. Test interrupted writes, corrupted store, dry-run and concurrent trim. |

## Priority 2 — performance and efficiency

| ID | Finding | Suggested change / measurement |
|---|---|---|
| PERF-01 | `main.py` calls `mode_entry_interval_s` several times per frame, which builds every configured scroll template and looks up all text bitmaps just to estimate durations. | Precompute duration/count metadata only when cache value, configuration, or mode changes. Profile CPU and calls per second before/after; test switching with fresh snapshots. |
| PERF-02 | `adsb_records.py:update_adsb_record_store` loads, prunes, serializes and rewrites a week's JSON for each successful sample, scans all retained observations for all-time metrics, and computes display boards which the caller discards. | Measure file size, refresh latency and write bytes. Retain rolling aggregates (or SQLite), update all-time extrema from new observations only, and reuse computed boards or skip work when not needed. Preserve exact rolling-window/trim behavior and migrate atomically. |
| PERF-03 | Aircraft and alert requests run in background threads, but requests use separate calls; route enrichment can delay local data availability. Plane-Alert requests the complete `date=all` stream, parses every row, and sorts the full collection despite only showing a few. | Keep local data rendering independent of optional lookups, use session reuse and bounded route caching if API semantics allow; investigate a bounded supported history query or incremental parsing with a bounded heap. Measure request time, allocated memory and refresh success. |
| PERF-04 | `main.py:drawSignage` builds three separate lower-row snapshots and calls `get_loop_render_state` for each. It also rebuilds a complete viewport on a timer even if data did not change. | Compose one synchronized lower-row hotspot with proper clipping; pre-render static text and reuse viewport until source content changes. Measure SPI transfers and CPU; visually inspect all widths/platforms. |
| PERF-05 | The render loop calls `virtual.refresh()` every frame (including static transitions and seconds between clock updates). Actual OLED transfer of unchanged frames needs measurement; blank hours call `clear()` every 10 seconds. | Profile display updates before optimizing, render/transmit when pixels change, lower idle update rates, and clear once at start of a blank period. Validate no animation stutter, accurate clock, orientation and wake. |
| PERF-06 | `bitmap_cache.py` limits entries rather than total bytes; long calling-at/description rows can accumulate large images, while clock strings continually evict text. | Measure cache hit rate and bytes; enforce an approximate byte budget as well as count, consider separate clock/static cache, and use full font bbox offsets to avoid clipped glyphs. |

## Priority 3 — maintainability and deployment

| ID | Finding | Suggested change |
|---|---|---|
| MAINT-01 | `main.py` is a large mixed-responsibility module with repeated fallback, drawing and template code plus old global animation counters; many behavior paths have no integration tests. | Extract mode controller, view builders, loaders/config and presentation helpers in small regression-tested PRs. Remove unused legacy globals after verifying render behavior. |
| MAINT-02 | `config.py` accepts some contradictory settings, invalid numeric environment variables can abort startup, and `balena.yml` duplicates `loopDepartureCount` (8 and 10) while code defaults to 2. `refreshTime`, `fpsTime`, hours and other manifest/code defaults also differ. | Establish one configuration schema with types, bounds, redacted startup summary and consistent defaults. Retain legacy names until migration is complete. Add manifest-vs-code contract tests. |
| MAINT-03 | `README.md` deploy URL, `balena.yml` metadata and legacy GitHub deployment workflow still reference upstream repo/fleet or `main`, while active branch is `Main4`. Version still reports inherited `0.6.2`. | Confirm intended Balena deployment owner/fleet and workflow before changing automation. Update links and establish an explicit release/version process; avoid accidental deployment from a PR. The separate read-only unit test workflow in this change does not deploy. |
| MAINT-04 | Docker uses hardware dependencies (`RPi.GPIO`, `spidev`) and unpinned application packages. `adsbRecordsStorePath` defaults to `/data`, but repository has no explicit compose volume declaration. | Test image build on the Zero 2 W 64-bit and original Zero 32-bit; document supported Python/library versions. Verify records survive restart, app update and SD-card replacement (the last requires backup/restore); add explicit durable volume if needed. |
| MAINT-05 | No train SOAP fixture tests or simulated complete-mode integration tests. Most existing tests are pure parser/state logic. | Run unit tests on Python 3.12 in CI, then add fake-clock/fake-device integration scenarios for train/ADS-B/records/alerts, failures, dual screen and refresh timing. Keep network and hardware off by default. |

## Recommended order

1. Validate scrollSpeed on the physical display. Confirm readability, empty boards and a complete mode cycle, and compare FPS/CPU with the old configuration.
2. Fix BUG-01 through BUG-05; these can prevent a board from updating or rotating reliably.
3. Profile PERF-01 and PERF-02 before optimizing. These are the most likely CPU/SD-card overheads during sustained operation.
4. Harden parsing and time handling (BUG-06–BUG-10) with fixtures, then make the record-store/trim improvements.
5. Clean up defaults, release process and rendering architecture in small increments. Avoid combining unrelated behavioral and infrastructure changes.

## Good existing design worth preserving

- Background refresh cache and short display hot path; no HTTP in OLED render callbacks.
- Pure, testable transport, aircraft/alert parsing, departure-loop and statistics functions.
- Bounded bitmap text cache, atomic record-file replacement, trim dry-run and persistent records path.
- Explicit transport modes, optional route enrichment, fallback behavior, legacy environment aliases and transition images.

## Verification status

Scroll motion is tested with a deterministic fake clock at 10 and 60 FPS, including pause, completion, stalls and train pair rotation. Static Python compilation and 13 dependency-free scroll/Balena checks passed locally. Full pytest passed on the [Python 3.12 GitHub Actions runner](https://github.com/Sportsbadger/train-planes-automobiles-display/actions/runs/47711671456): **108 passed**. Actual OLED/SPI behavior still requires a device test. Record performance estimates above are not measured; collect metrics before claiming improvements.

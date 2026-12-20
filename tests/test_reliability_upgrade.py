from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import sys

import pytest
import requests
from PIL import Image, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adsb import AdsbRoute, parse_aircraft
from adsb_records import (
    AdsbMetricRecord, AdsbRecordBoard, backup_adsb_record_store, load_adsb_record_boards,
    trim_adsb_record_store, update_adsb_record_store,
)
from bitmap_cache import BitmapTextCache
from config import loadConfig
from display_runtime import ActiveFrameRate, DisplayTiming, ModeMetadataCache, TrainPageClock, cycle_finished, deduplicate_display
from plane_alert import PlaneAlertHistoryCache, parse_plane_alerts
from route_cache import RouteCache
from refresh_cache import AsyncRefreshCache
from trains import ProcessDepartures, TrainDataError, loadDeparturesForStation


class ImmediateExecutor:
    def __init__(self, *args, **kwargs):
        pass

    def submit(self, fn, *args):
        future = Future()
        try:
            future.set_result(fn(*args))
        except Exception as err:
            future.set_exception(err)
        return future

    def shutdown(self, *args, **kwargs):
        pass


def test_recent_frame_rate_uses_each_interval_and_resets_for_blanking():
    rate = ActiveFrameRate(interval=2)
    assert rate.sample(0) is None
    assert rate.sample(1) is None
    assert rate.sample(2) == 1
    assert rate.sample(2.5) is None
    assert rate.sample(3) is None
    assert rate.sample(3.5) is None
    assert rate.sample(4) == 2
    rate.reset()
    assert rate.sample(36000) is None
    assert rate.sample(36001) is None
    assert rate.sample(36002) == 1


def soap_board(services):
    return f"""<s:Envelope xmlns:s="urn:soap" xmlns:x="urn:nre">
      <s:Body><x:GetDepBoardWithDetailsResponse><x:GetStationBoardResult>
      <x:locationName>Test</x:locationName>{services}
      </x:GetStationBoardResult></x:GetDepBoardWithDetailsResponse></s:Body></s:Envelope>"""


def test_split_train_and_sparse_bus_xml():
    xml = soap_board("""
      <x:trainServices><x:service><x:std>23:50</x:std><x:etd>Cancelled</x:etd>
        <x:destination><x:location><x:locationName>A (City)</x:locationName></x:location>
          <x:location><x:locationName>B</x:locationName></x:location></x:destination>
        <x:subsequentCallingPoints>
          <x:callingPointList><x:callingPoint><x:locationName>A</x:locationName><x:st>00:05</x:st></x:callingPoint></x:callingPointList>
          <x:callingPointList><x:callingPoint><x:locationName>B</x:locationName></x:callingPoint></x:callingPointList>
        </x:subsequentCallingPoints>
      </x:service></x:trainServices>
      <x:busServices><x:service><x:std>00:10</x:std><x:platform>bus</x:platform></x:service></x:busServices>
    """)
    departures, station = ProcessDepartures({"individualStationDepartureTime": True}, xml)
    assert station == "Test"
    assert departures[0]["destination_name"] == "A & B"
    assert departures[0]["expected_departure_time"] == "Cancelled"
    assert "A (00:05) with a portion going to B" in departures[0]["calling_at_list"]
    assert departures[1]["platform"] == "bus"
    assert departures[1]["operator"] == ""


def test_no_departures_and_faults():
    assert ProcessDepartures({}, soap_board("<x:trainServices/>")) == ([], "Test")
    with pytest.raises(TrainDataError, match="SOAP fault"):
        ProcessDepartures({}, '<s:Envelope xmlns:s="urn:soap"><s:Body><s:Fault/></s:Body></s:Envelope>')
    with pytest.raises(TrainDataError):
        ProcessDepartures({}, "malformed")


def test_http_status_checked_before_xml_parsing(monkeypatch):
    response = requests.Response()
    response.status_code = 503
    response.url = "https://example.test"
    def post(*args, **kwargs):
        assert kwargs["timeout"] == (5, 15)
        return response
    monkeypatch.setattr("trains.requests.post", post)
    with pytest.raises(requests.HTTPError):
        loadDeparturesForStation(
            {"departureStation": "PAD", "destinationStation": "", "timeOffset": "0"},
            "test", "10",
        )


def test_cache_retains_good_data_then_expires_and_recovers():
    outcomes = iter([["good"], False, False, []])
    calls = []
    def loader():
        calls.append(1)
        return next(outcomes)
    cache = AsyncRefreshCache(loader, 10, ImmediateExecutor())
    cache.refresh_if_due(0)
    assert cache.snapshot(0).value == ["good"]
    cache.refresh_if_stale(3, 10)
    assert len(calls) == 1
    cache.refresh_if_due(10)
    assert cache.snapshot(10).value == ["good"]
    assert cache.snapshot(10).last_error is not None
    cache.refresh_if_due(20)
    assert cache.snapshot(20).value == ["good"]
    assert cache.snapshot(30).display_value is False
    cache.refresh_if_due(30)
    assert len(calls) == 3  # bounded backoff
    cache.refresh_if_due(40)
    assert cache.snapshot(40).value == []
    assert cache.snapshot(40).last_error is None


def test_cache_expires_even_if_next_request_is_still_in_flight():
    class DeferredExecutor:
        def submit(self, fn, *args):
            self.future = Future()
            return self.future
    executor = DeferredExecutor()
    cache = AsyncRefreshCache(lambda: ["good"], 10, executor)
    cache.refresh_if_due(0)
    executor.future.set_result(["good"])
    assert cache.snapshot(0).value == ["good"]
    cache.refresh_if_due(10)
    assert cache.snapshot(20).value == ["good"]
    assert cache.snapshot(30).display_value is False
    assert cache.snapshot(30).is_refreshing


def test_position_age_preferred_and_missing_age_not_assumed_fresh():
    payload = {"aircraft": [
        {"hex": "stale", "lat": 51, "lon": 0, "seen": 1, "seen_pos": 60},
        {"hex": "fresh", "lat": 51, "lon": 0, "seen": 1, "seen_pos": 0},
        {"hex": "oldfeed", "lat": 51, "lon": 0, "seen": 2},
        {"hex": "unknown", "lat": 51, "lon": 0},
    ]}
    result = parse_aircraft(payload, 51, 0, 30, None, None, 10)
    assert [row.hex for row in result] == ["fresh", "oldfeed"]


@pytest.mark.parametrize(("timestamp", "hour"), [
    ("2026-01-01T12:00:00Z", 12),
    ("2026-07-01T12:00:00Z", 13),
    ("2026-07-01T14:00:00+02:00", 13),
])
def test_alert_timestamp_automatic_uk_timezone(timestamp, hour):
    alert = parse_plane_alerts(
        [{"hex": "abc", "timestamp": timestamp}], None, 1,
        display_timezone="Europe/London",
    )[0]
    assert alert.timestamp.hour == hour
    assert alert.timestamp.tzinfo is not None


def test_alert_age_uses_absolute_time_not_summer_clock():
    rows = parse_plane_alerts(
        [{"hex": "abc", "timestamp": "2026-07-01T12:00:00Z"}],
        0.5, 1, now=datetime(2026, 7, 1, 12, 31, tzinfo=timezone.utc),
        display_timezone="Europe/London",
    )
    assert rows == []


def test_exact_cycle_counts_and_train_page_clock():
    clock = TrainPageClock(10)
    assert clock.sample(0) == 0
    assert clock.sample(9) == 9
    assert clock.sample(100) == 10  # a stalled renderer cannot skip 9 pages
    assert clock.completed_pages == 1
    assert not cycle_finished("train", 3, 2, 1)
    assert cycle_finished("train", 4, 2, 1)
    assert not cycle_finished("adsb", 4, 5, 1)
    assert cycle_finished("adsb", 5, 5, 1)


def test_metadata_reused_until_snapshot_changes():
    cache = ModeMetadataCache()
    config = {}
    value = []
    calls = []
    def calculate(*args):
        calls.append(1)
        return 5
    assert cache.get("adsb", config, value, calculate) == 5
    assert cache.get("adsb", config, value, calculate) == 5
    assert len(calls) == 1
    cache.get("adsb", config, [], calculate)
    assert len(calls) == 2


def test_bitmap_cache_has_a_byte_budget():
    cache = BitmapTextCache(max_entries=100, max_bytes=150)
    font = ImageFont.load_default()
    for i in range(50):
        cache.get(f"row {i}", font)
    assert cache.bytes_used <= 150
    assert len(cache) < 50


def test_route_cache_returns_local_data_without_waiting_for_lookup():
    class DeferredExecutor:
        def submit(self, fn, *args):
            self.future = Future()
            return self.future
    executor = DeferredExecutor()
    cache = RouteCache(executor)
    config = {"routeApiUrl": "https://example.test", "routeDisplay": "iata",
              "routeFetchTimeout": 2, "userAgent": "test"}
    aircraft = parse_aircraft({"aircraft": [
        {"hex": "abc", "flight": "BAW1", "lat": 51, "lon": 0, "seen": 1}
    ]}, 51, 0, 30, None, None, 1)
    assert cache.apply(aircraft, config, now=0)[0].route == ""
    key = (config["routeApiUrl"], "iata", "abc", "BAW1")
    executor.future.set_result(([(key, "BAW1")], {"BAW1": AdsbRoute("BAW1", "LHR", "JFK")}))
    assert cache.apply(aircraft, config, now=1, request_missing=False)[0].route == "LHR-JFK"
    assert aircraft[0].route == ""
    assert cache.apply(aircraft, config, now=301, request_missing=False)[0].route == ""
    assert cache.future is None


@pytest.mark.parametrize("primary", ["empty", "partial", "timeout"])
def test_route_lookup_uses_standing_data_for_missing_callsigns(monkeypatch, primary):
    import route_cache
    from adsb import build_detail_text

    aircraft = parse_aircraft({"aircraft": [
        {"hex": "abc", "flight": "BAW117", "lat": 51, "lon": 0, "seen": 1},
        {"hex": "def", "flight": "ITY110", "lat": 51, "lon": 0.1, "seen": 1},
        {"hex": "123", "flight": "UNKN123", "lat": 51, "lon": 0.2, "seen": 1},
    ]}, 51, 0, 30, None, None, 3)
    config = {"routeApiUrl": "https://example.test", "routeDisplay": "iata",
              "routeFetchTimeout": 2, "userAgent": "test"}
    cache = RouteCache(ImmediateExecutor())

    def fetch_primary(*args, **kwargs):
        if primary == "timeout":
            raise requests.Timeout()
        if primary == "partial":
            return [{"callsign": "BAW117", "_airport_codes_iata": "LHR-JFK"}]
        return []

    urls = []
    def fetch_standing(url, **kwargs):
        urls.append(url)
        callsign = Path(url).stem
        result = requests.Response()
        result.status_code = 404 if callsign == "UNKN123" else 200
        codes = {"BAW117": "LHR-JFK", "ITY110": "FCO-AMS"}
        result._content = json.dumps({"callsign": callsign, "_airport_codes_iata": codes.get(callsign, "")}).encode()
        return result

    monkeypatch.setattr(route_cache, "fetch_route_lookup_json", fetch_primary)
    monkeypatch.setattr(cache.http, "get", fetch_standing)
    assert [entry.route for entry in cache.apply(aircraft, config, now=0)] == ["", "", ""]
    enriched = cache.apply(aircraft, config, now=1, request_missing=False)
    assert [entry.route for entry in enriched] == ["LHR-JFK", "FCO-AMS", ""]
    assert build_detail_text(enriched[0]).startswith("LHR-JFK  ")
    expected_paths = ["IT/ITY110.json", "UN/UNKN123.json"]
    if primary != "partial":
        expected_paths.insert(0, "BA/BAW117.json")
    assert urls == [f"{route_cache.STANDING_ROUTES_URL}/{path}" for path in expected_paths]
    cache.apply(aircraft, config, now=5)
    assert cache.future is None


def test_plane_alert_reuses_identical_history(monkeypatch):
    history = PlaneAlertHistoryCache()
    class Response:
        text = '{"hex":"abc","index":1,"timestamp":"2026-07-01T12:00:00Z"}\n'
        status_code = 200
        def raise_for_status(self):
            pass
    monkeypatch.setattr(history.http, "get", lambda *a, **kw: Response())
    config = {"sourceUrl": "http://example.test:8083/cgi/stream.sh?mode=plane-alert&date=all",
              "fetchTimeout": 1, "userAgent": "test", "displayCount": 5,
              "maxAgeHours": None, "timeOffsetHours": 0, "displayTimezone": "Europe/London"}
    first = history.load(config)
    assert history.load(config) is first
    history.close()


def test_unchanged_frames_are_not_sent_until_periodic_resend():
    class Device:
        def __init__(self):
            self.calls = 0
        def display(self, image):
            self.calls += 1
    now = [0]
    device = deduplicate_display(Device(), clock=lambda: now[0])
    image = Image.new("1", (256, 64))
    device.display(image)
    device.display(image.copy())
    assert device.calls == 1
    now[0] = 10
    device.display(image)
    assert device.calls == 2
    image.putpixel((0, 0), 1)
    device.display(image)
    assert device.calls == 3


def test_display_timing_reports_moving_output_gaps_but_ignores_pauses(capsys):
    from scroll_sync import ScrollGeometry, ScrollMotion

    timing = DisplayTiming(target_fps=30, scroll_speed=30)
    motion = ScrollMotion(ScrollGeometry(width=100, height=10, speed=30))
    timing.frame("adsb", 1)
    timing.scroll_sample(motion, (-1, 0))
    timing.transferred(1, 1.010)
    timing.scroll_sample(motion, (-4, 0))
    timing.transferred(1.090, 1.100)
    timing.scroll_sample(motion, (0, 0))
    timing.transferred(3, 3.010)

    report = capsys.readouterr().out
    assert report.count("OLED scroll gap") == 1
    assert "mode=adsb t=1.100 gap_ms=90.0 output_ms=10.0" in report


def test_legacy_json_migration_backup_and_concurrent_updates(tmp_path):
    path = tmp_path / "records.json"
    legacy = {"version": 1, "observations": [
        {"timestamp": 1000, "hex": "legacy", "label": "LEGACY", "aircraft_type": "",
         "altitude_ft": 600, "speed_kt": 10, "distance_nm": 1, "vertical_rate_fpm": None}
    ], "forever": {}}
    path.write_text(json.dumps(legacy))
    assert load_adsb_record_boards(path, now=1000)[0].observation_count == 1
    aircraft = parse_aircraft({"aircraft": [
        {"hex": "new", "lat": 51, "lon": 0, "seen": 1, "alt_baro": 900}
    ]}, 51, 0, 30, None, None, 1)
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda _: update_adsb_record_store(path, aircraft, now=1001, build_boards=False), range(10)))
    assert load_adsb_record_boards(path, now=1001)[0].observation_count == 11
    assert json.loads(path.read_text()) == legacy
    backup = tmp_path / "backup.sqlite3"
    backup_adsb_record_store(path, backup)
    with sqlite3.connect(backup) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert load_adsb_record_boards(backup, now=1001)[0].observation_count == 11
    trimmed = trim_adsb_record_store(path, hex_values=["new"])
    assert trimmed.observations_after == 1
    assert trimmed.forever_after == 0
    assert path.with_suffix(".pretrim.sqlite3").exists()


def test_unmigrated_json_dry_run_does_not_create_database(tmp_path):
    path = tmp_path / "records.json"
    path.write_text('{"version":1,"observations":[],"forever":{}}')
    result = trim_adsb_record_store(path, hex_values=["test"], dry_run=True)
    assert result.observations_before == 0
    assert not path.with_suffix(".sqlite3").exists()


def test_invalid_configuration_uses_safe_defaults(monkeypatch):
    monkeypatch.setenv("refreshTime", "nope")
    monkeypatch.setenv("targetFPS", "-8")
    monkeypatch.setenv("adsbFetchTimeout", "nan")
    monkeypatch.setenv("TZ", "not-a-zone")
    config = loadConfig()
    assert config["refreshTime"] == 120
    assert config["targetFPS"] == 0
    assert config["adsb"]["fetchTimeout"] == 2
    assert config["planeAlert"]["displayTimezone"] == "Europe/London"


@pytest.mark.parametrize("mode", ["train", "adsb", "adsb-records", "plane-alert"])
@pytest.mark.parametrize("smooth_horizontal", [False, True])
def test_all_modes_render_headless_on_two_screens(monkeypatch, mode, smooth_horizontal):
    import main
    monkeypatch.setenv("headless", "True")
    monkeypatch.setenv("dualScreen", "True")
    monkeypatch.setenv("targetFPS", "0")
    monkeypatch.setenv("smoothHorizontalScroll", str(smooth_horizontal))
    monkeypatch.setenv("transportModes", mode)
    monkeypatch.setenv("transportModeCycleCount", "1")
    monkeypatch.setenv("adsbEnabled", "False")
    monkeypatch.setenv("planeAlertEnabled", "False")
    monkeypatch.setenv("screenBlankHours", "")
    monkeypatch.setenv("debug", "False")
    monkeypatch.setattr(main, "ThreadPoolExecutor", ImmediateExecutor)
    departure = {"aimed_departure_time": "12:00", "expected_departure_time": "On time",
                 "destination_name": "Bristol", "calling_at_list": "Bath and Bristol", "platform": "3"}
    monkeypatch.setattr(main, "loadData", lambda *a: ([departure] * 4, "Bath and Bristol", "Test"))
    aircraft = parse_aircraft({"aircraft": [{"hex": "abc", "lat": 51, "lon": 0, "seen": 1}]},
                             51, 0, 30, None, None, 1)
    monkeypatch.setattr(main, "loadAdsbData", lambda *a: aircraft)
    monkeypatch.setattr(main, "loadAdsbRecordsData", lambda *a: [AdsbRecordBoard("day", "Last 24 Hours", 0, [])])
    monkeypatch.setattr(main, "loadPlaneAlertData", lambda *a: parse_plane_alerts(
        [{"hex": "abc", "timestamp": "2026-07-01T12:00:00Z"}], None, 1))
    calls = []
    render = main.draw_cached_mode
    def track(*args, **kwargs):
        calls.append(args[4])
        return render(*args, **kwargs)
    monkeypatch.setattr(main, "draw_cached_mode", track)
    main.main(max_frames=10)
    assert mode in calls


@pytest.mark.parametrize("mode", ["adsb", "plane-alert", "adsb-records"])
def test_lower_rows_slide_through_every_pair_before_advancing(monkeypatch, mode):
    import main

    monkeypatch.setenv("adsbDisplayCount", "5")
    monkeypatch.setenv("planeAlertDisplayCount", "5")
    monkeypatch.setenv("scrollSpeed", "24")
    monkeypatch.setenv("loopDepartureInterval", "2")
    monkeypatch.setattr(main, "config", loadConfig(), raising=False)
    main.config["adsb"].update(nextLeftTemplate="Aircraft {position}", nextRightTemplate="")
    main.config["planeAlert"].update(nextLeftTemplate="Alert {position}", nextRightTemplate="")
    font = main.makeFont("Dot Matrix Regular.ttf", 10)
    monkeypatch.setattr(main, "font", font, raising=False)
    monkeypatch.setattr(main, "fontBold", font, raising=False)

    if mode == "adsb":
        value = parse_aircraft({"aircraft": [
            {"hex": f"{i:06x}", "lat": 51, "lon": i / 100, "seen": 1}
            for i in range(5)
        ]}, 51, 0, 30, None, None, 5)
    elif mode == "plane-alert":
        value = parse_plane_alerts([
            {"hex": f"{i:06x}", "timestamp": f"2026-07-01T12:0{i}:00Z"}
            for i in range(5)
        ], None, 5)
    else:
        metrics = [
            AdsbMetricRecord(f"metric{i}", f"Record {i}", i, "ft", f"TEST{i}", "A320", 0)
            for i in range(5)
        ]
        value = [AdsbRecordBoard("day", "Last 24 Hours", 5, metrics)]
        assert main.mode_entry_count(mode, value, main.config) == 1

    device = main.ssd1322(main.noop(), width=256, height=64)
    view, _, completion = main.draw_cached_mode(device, None, 256, 64, mode, value, 0, 0, None)
    lower = next(widget for widget, xy in view._hotspots if xy == (0, 24))

    def sample(now):
        frame = Image.new("L", lower.size)
        monkeypatch.setattr(main, "render_frame_time", now)
        lower.paste_into(frame, (0, 0))
        return frame

    for _ in range(completion.required_cycles):
        completion.mark_cycle_complete()
    first = sample(0.0)
    assert sample(1.5).tobytes() == first.tobytes()
    midway = sample(2.0)
    second = sample(2.5)
    assert first.tobytes() != second.tobytes()
    assert midway.crop((0, 0, 256, 12)).tobytes() == first.crop((0, 12, 256, 24)).tobytes()
    assert midway.crop((0, 12, 256, 24)).tobytes() == second.crop((0, 0, 256, 12)).tobytes()
    final = sample(5.0)
    assert final.crop((0, 0, 256, 12)).getbbox()
    assert final.crop((0, 12, 256, 24)).getbbox() is None
    assert not completion.entry_complete
    assert sample(7.5).tobytes() == final.tobytes()
    assert completion.entry_complete


def test_adsb_headline_renders_fields_from_environment(monkeypatch):
    import main

    monkeypatch.setenv("adsbTopLeftTemplate", "{display_name} {aircraft_type}")
    monkeypatch.setenv("adsbTopRightTemplate", "{altitude} {ground_speed}")
    monkeypatch.setattr(main, "config", loadConfig(), raising=False)
    display_font = main.makeFont("Dot Matrix Regular.ttf", 10)
    monkeypatch.setattr(main, "font", display_font, raising=False)
    monkeypatch.setattr(main, "fontBold", display_font, raising=False)
    aircraft = parse_aircraft({"aircraft": [{
        "hex": "abc123", "flight": "BAW117", "t": "B77W", "gs": 460, "alt_baro": 38000,
        "lat": 51, "lon": 0, "seen": 1,
    }]}, 51, 0, 30, None, None, 1)

    device = main.ssd1322(main.noop(), width=256, height=64)
    view = main.drawAdsbSignage(device, 256, 64, aircraft, entry_index=0)
    row = next(widget for widget, position in view._hotspots if position == (0, 0))
    rendered = Image.new("L", row.size)
    row.paste_into(rendered, (0, 0))
    expected = Image.new("L", row.size)
    expected_row = main.snapshot(256, 10, main.renderAdsbSummary("BAW117 B77W", "38000ft gs 460kt", display_font))
    expected_row.paste_into(expected, (0, 0))
    assert rendered.tobytes() == expected.tobytes()


def test_adsb_headline_keeps_left_and_right_text_apart(monkeypatch):
    import main

    bold = main.makeFont("Dot Matrix Bold.ttf", 10)
    bitmap_text = {}
    cached_text = main.cachedBitmapText

    def track_bitmap(text, text_font):
        result = cached_text(text, text_font)
        bitmap_text[id(result[2])] = text
        return result

    class Draw:
        def __init__(self):
            self.blocks = []

        def bitmap(self, position, bitmap, **kwargs):
            self.blocks.append((position[0], bitmap.width, bitmap_text[id(bitmap)]))

    monkeypatch.setattr(main, "cachedBitmapText", track_bitmap)
    width = 256
    draw = Draw()
    main.renderAdsbSummary("1st  BAW117", "B77W  460kt  12nm  38000ft", bold)(draw, width)
    assert [block[2] for block in draw.blocks] == ["1st  BAW117", "B77W  460kt  12nm  38000ft"]

    draw = Draw()
    main.renderAdsbSummary(
        "1st  BAW117  London Heathrow-New York John F Kennedy",
        "Boeing 777-300ER  460kt  12nm  38000ft",
        bold,
    )(draw, width)
    left, right = draw.blocks
    assert left[2].startswith("1st  BAW117") and left[2].endswith("...")
    assert right[2].startswith("...") and right[2].endswith("38000ft")
    assert left[0] + left[1] + 4 <= right[0]
    assert right[0] + right[1] == width


@pytest.mark.parametrize("mode", ["adsb", "plane-alert", "adsb-records"])
def test_lower_row_limits_are_independent_of_featured_entries(monkeypatch, mode):
    import data_sources
    import main

    for key, value in {
        "transportModes": "adsb,plane-alert",
        "adsbHomeLat": "51", "adsbHomeLon": "0", "adsbMaxDistanceNm": "",
        "adsbMinAltitudeFt": "", "adsbRouteLookupEnabled": "False",
        "adsbDisplayCount": "5", "adsbLowerRowCount": "10",
        "planeAlertDisplayCount": "5", "planeAlertLowerRowCount": "10",
        "adsbRecordsLowerRowCount": "3",
    }.items():
        monkeypatch.setenv(key, value)
    config = loadConfig()
    monkeypatch.setattr(main, "config", config, raising=False)
    font = main.makeFont("Dot Matrix Regular.ttf", 10)
    monkeypatch.setattr(main, "font", font, raising=False)
    monkeypatch.setattr(main, "fontBold", font, raising=False)
    config["adsb"].update(topLeftTemplate="Aircraft {position}", nextLeftTemplate="Aircraft {position}")
    config["planeAlert"].update(topLeftTemplate="Alert {position}", nextLeftTemplate="Alert {position}")

    if mode == "adsb":
        payload = {"aircraft": [
            {"hex": f"{i:06x}", "lat": 51, "lon": i / 100, "seen": 1}
            for i in range(20)
        ]}
        monkeypatch.setattr(data_sources, "fetch_aircraft_json", lambda *a, **kw: payload)
        observations = []
        monkeypatch.setattr(data_sources, "save_aircraft_records", lambda _, aircraft, *a: observations.extend(aircraft))
        entries = data_sources.loadAdsbData(config["adsb"])
        assert observations == entries[:5]
        label = "Aircraft"
    elif mode == "plane-alert":
        payload = [{"hex": f"{i:06x}", "index": i} for i in range(20)]
        monkeypatch.setattr(data_sources, "fetch_plane_alert_json", lambda *a, **kw: payload)
        entries = data_sources.loadPlaneAlertData(config["planeAlert"])
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(payload).encode()
        with closing(PlaneAlertHistoryCache()) as history:
            monkeypatch.setattr(history.http, "get", lambda *a, **kw: response)
            assert data_sources.loadPlaneAlertData(config["planeAlert"], history) == entries
        label = "Alert"
    else:
        records = [
            AdsbMetricRecord(f"metric{i}", f"Record {i}", i, "ft", f"TEST{i}", "A320", 0)
            for i in range(8)
        ]
        entries = [AdsbRecordBoard("day", "Last 24 Hours", 8, records)]

    if mode != "adsb-records":
        assert len(entries) == 15
        assert main.mode_entry_count(mode, entries, config) == 5

    featured = []
    lower_rows = []
    monkeypatch.setattr(main, "renderAdsbSummary", lambda left, *_: featured.append(left))
    monkeypatch.setattr(main, "build_summary_row_loop", lambda _, rows, *a: lower_rows.extend(rows))
    device = main.ssd1322(main.noop(), width=256, height=64)
    main.draw_cached_mode(device, None, 256, 64, mode, entries, 4, 0, None)

    if mode == "adsb-records":
        assert featured == ["Last 24 Hours"]
        assert len(lower_rows) == 3
    else:
        assert featured == [f"{label} 5"]
        assert [left for left, _ in lower_rows] == [f"{label} {i}" for i in range(6, 16)]


def test_cycle_mode_rotates_after_completed_entries_not_estimate(monkeypatch):
    import main
    from scroll_sync import ScrollCompletion

    for key, value in {
        "headless": "True", "dualScreen": "False", "targetFPS": "0",
        "transportModes": "train,adsb,adsb-records,plane-alert",
        "transportModeCycleCount": "1", "loopDepartureInterval": "1",
        "scrollSpeed": "200", "screenBlankHours": "", "debug": "False",
    }.items():
        monkeypatch.setenv(key, value)
    class Clock:
        tick = 0
        def monotonic(self):
            self.tick += 1
            return float(self.tick)
        def sleep(self, _):
            pass
    monkeypatch.setattr(main, "time", Clock())
    monkeypatch.setattr(main, "ThreadPoolExecutor", ImmediateExecutor)
    dep = {"aimed_departure_time": "12:00", "expected_departure_time": "On time",
           "destination_name": "Test", "platform": "1", "calling_at_list": "Test"}
    monkeypatch.setattr(main, "loadData", lambda *a: ([dep, dep, dep], "Test", "Test"))
    aircraft = parse_aircraft({"aircraft": [
        {"hex": f"a{i}", "lat": 51, "lon": i / 100, "seen": 1}
        for i in range(3)
    ]}, 51, 0, 30, None, None, 3)
    monkeypatch.setattr(main, "loadAdsbData", lambda *a: aircraft)
    monkeypatch.setattr(main, "loadAdsbRecordsData",
                        lambda *a: [AdsbRecordBoard("day", "Last 24 Hours", 0, [])])
    monkeypatch.setattr(main, "loadPlaneAlertData", lambda *a: parse_plane_alerts(
        [{"hex": "abc", "timestamp": "2026-07-01T12:00:00Z"}], None, 1))
    class View:
        def __init__(self, completion=None):
            self.completion = completion
        def refresh(self):
            if self.completion:
                self.completion.mark_cycle_complete()
    monkeypatch.setattr(main, "drawStartup", lambda *a, **kw: View())
    monkeypatch.setattr(main, "drawTransitionScreen", lambda *a, **kw: View())
    visits = []
    def fake_view(primary, secondary, width, height, mode, value, index, elapsed, fallback):
        visits.append((mode, index))
        completion = ScrollCompletion(main.mode_scroll_required_cycles(mode)) if mode != "train" and value else None
        return View(completion), None, completion
    monkeypatch.setattr(main, "draw_cached_mode", fake_view)
    main.main(max_frames=30)
    first_adsb = visits.index(("adsb", 0))
    assert visits[first_adsb:first_adsb + 3] == [("adsb", 0), ("adsb", 1), ("adsb", 2)]
    assert visits[first_adsb + 3][0] == "adsb-records"
    assert ("plane-alert", 0) in visits


def test_prefetch_uses_displayed_snapshot_and_stops_estimating_after_request(monkeypatch):
    import main
    from scroll_sync import ScrollCompletion

    for key, value in {
        "headless": "True", "dualScreen": "False", "targetFPS": "0",
        "transportModes": "adsb,train", "transportModeCycleCount": "1",
        "adsbRefreshTime": "1", "scrollSpeed": "30", "screenBlankHours": "",
        "debug": "False", "performanceTiming": "False",
    }.items():
        monkeypatch.setenv(key, value)

    class Clock:
        now = 0.0

        def monotonic(self):
            self.now += 0.1
            return self.now

    class View:
        def refresh(self):
            pass

    refreshed = []

    def load_aircraft(*_):
        latest = [f"snapshot-{len(refreshed)}"]
        refreshed.append(latest)
        return latest

    estimates = []
    prefetches = []

    def estimate(mode, value, config):
        estimates.append((value, len(prefetches)))
        return 5

    monkeypatch.setattr(main, "time", Clock())
    monkeypatch.setattr(main, "ThreadPoolExecutor", ImmediateExecutor)
    monkeypatch.setattr(main, "loadData", lambda *_: (False, False, "Test"))
    monkeypatch.setattr(main, "loadAdsbData", load_aircraft)
    monkeypatch.setattr(main, "drawStartup", lambda *args, **kwargs: View())
    monkeypatch.setattr(main, "draw_cached_mode", lambda *_: (View(), None, ScrollCompletion()))
    monkeypatch.setattr(main, "PREFETCH_LEAD_TIME_S", 0.0)
    monkeypatch.setattr(main, "active_mode_limit_s", estimate)
    monkeypatch.setattr(main, "prefetch_modes_for_next_cycle", lambda *args: prefetches.append(args))

    main.main(max_frames=40)

    assert len(refreshed) > 2
    assert len(prefetches) == 1
    assert len(estimates) > 1
    assert all(value is refreshed[0] and request_count == 0 for value, request_count in estimates)


def test_train_view_is_prepared_after_transition_is_visible_and_then_reused(monkeypatch):
    import main
    from scroll_sync import ScrollCompletion

    for key, value in {
        "headless": "True", "dualScreen": "False", "targetFPS": "0",
        "transportModes": "adsb,train", "transportModeCycleCount": "1",
        "adsbRefreshTime": "120", "loopDepartureInterval": "100",
        "transportTransitionDurationSeconds": "2", "screenBlankHours": "",
        "debug": "False", "performanceTiming": "False",
    }.items():
        monkeypatch.setenv(key, value)

    class Clock:
        now = 0.0

        def monotonic(self):
            self.now += 0.25
            return self.now

    events = []

    class View:
        def __init__(self, label, completion=None):
            self.label = label
            self.completion = completion

        def refresh(self):
            events.append(self.label)
            if self.completion:
                self.completion.mark_cycle_complete()

    def draw_mode(_primary, _secondary, _width, _height, mode, *_):
        assert mode == "adsb", "Rail should reuse its prepared view"
        completion = ScrollCompletion(required_cycles=1)
        return View("adsb", completion), None, completion

    def prepare_rail(_primary, _secondary, _width, _height, _value, *, clear_on_build):
        assert clear_on_build is False
        events.append("prepare")
        return View("rail"), None

    monkeypatch.setattr(main, "time", Clock())
    monkeypatch.setattr(main, "ThreadPoolExecutor", ImmediateExecutor)
    monkeypatch.setattr(main, "loadData", lambda *_: (False, False, "Test"))
    monkeypatch.setattr(main, "loadAdsbData", lambda *_: ["aircraft"])
    monkeypatch.setattr(main, "drawStartup", lambda *args, **kwargs: View("startup"))
    monkeypatch.setattr(main, "drawTransitionScreen", lambda *_: View("transition"))
    monkeypatch.setattr(main, "draw_cached_mode", draw_mode)
    monkeypatch.setattr(main, "draw_cached_train_signage", prepare_rail)

    main.main(max_frames=12)

    assert events.count("prepare") == 1
    assert events.index("transition") < events.index("prepare") < events.index("rail")

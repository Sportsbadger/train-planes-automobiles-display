"""Data source adapters. These run in background threads, never during rendering."""
from pathlib import Path
from typing import Any

from adsb import AdsbDataError, fetch_aircraft_json, parse_aircraft
from adsb_records import AdsbRecordBoard, AdsbRecordStoreError, filter_record_boards, load_adsb_record_boards, update_adsb_record_store
from display_runtime import log_operation_timing
from plane_alert import fetch_plane_alert_json, parse_plane_alerts
from trains import loadDeparturesForStation
from open import isRun


def loadData(apiConfig, journeyConfig, config):
    runHours = []
    if config['hoursPattern'].match(apiConfig['operatingHours']):
        runHours = [int(x) for x in apiConfig['operatingHours'].split('-')]
    if len(runHours) == 2 and not isRun(runHours[0], runHours[1]):
        return False, False, journeyConfig['outOfHoursName']

    departures, stationName = loadDeparturesForStation(
        journeyConfig, apiConfig["apiKey"], "10"
    )
    if not departures:
        return False, False, stationName
    return departures, departures[0]["calling_at_list"], stationName


def loadPlaneAlertData(planeAlertConfig: dict[str, Any], history_cache=None):
    if not planeAlertConfig["enabled"]:
        return False
    if history_cache is not None:
        return history_cache.load(planeAlertConfig)
    payload = fetch_plane_alert_json(
        planeAlertConfig["sourceUrl"],
        float(planeAlertConfig["fetchTimeout"]),
        planeAlertConfig["userAgent"],
    )
    return parse_plane_alerts(
        payload,
        planeAlertConfig["maxAgeHours"],
        int(planeAlertConfig["displayCount"]),
        time_offset_hours=float(planeAlertConfig["timeOffsetHours"]),
        display_timezone=planeAlertConfig["displayTimezone"],
    )


def loadAdsbData(adsbConfig, route_cache=None, http=None, timing=False):
    if not adsbConfig["enabled"]:
        return False
    if adsbConfig["homeLat"] is None or adsbConfig["homeLon"] is None:
        raise AdsbDataError("Please configure adsbHomeLat and adsbHomeLon")
    with log_operation_timing("adsb.fetch_and_decode", timing):
        payload = fetch_aircraft_json(
            adsbConfig["sourceUrl"],
            float(adsbConfig["fetchTimeout"]),
            adsbConfig["userAgent"],
            http=http,
        )
    with log_operation_timing("adsb.parse", timing):
        aircraft = parse_aircraft(
            payload,
            float(adsbConfig["homeLat"]),
            float(adsbConfig["homeLon"]),
            float(adsbConfig["maxAgeSeconds"]),
            adsbConfig["maxDistanceNm"],
            adsbConfig["minAltitudeFt"],
            int(adsbConfig["displayCount"]),
        )
    if adsbConfig["routeLookupEnabled"] and aircraft and route_cache is not None:
        aircraft = route_cache.apply(aircraft, adsbConfig)
    try:
        with log_operation_timing("adsb.sqlite_write", timing):
            update_adsb_record_store(
                Path(adsbConfig["recordsStorePath"]), aircraft, build_boards=False,
            )
    except AdsbRecordStoreError as err:
        print(f"Warning: Failed to update ADS-B records ({type(err).__name__})")
    return aircraft


def loadAdsbRecordsData(adsbConfig: dict[str, Any]) -> list[AdsbRecordBoard] | bool:
    """Load persisted ADS-B record boards for display."""
    if not adsbConfig["enabled"]:
        return False
    boards = load_adsb_record_boards(Path(adsbConfig["recordsStorePath"]))
    return filter_record_boards(boards, adsbConfig["recordsWindows"])

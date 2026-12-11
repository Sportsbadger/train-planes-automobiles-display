"""Data source adapters. These run in background threads, never during rendering."""
from datetime import datetime
from pathlib import Path
from time import time
from typing import Any

from adsb import AdsbDataError, fetch_aircraft_json, parse_aircraft
from adsb_records import AdsbRecordBoard, load_adsb_record_boards
from display_runtime import log_operation_timing
from plane_alert import fetch_plane_alert_json, parse_plane_alerts
from trains import loadDeparturesForStation
from open import isRun
from record_writer import save_aircraft_records
from scroll_sync import aircraft_snapshot_limit


def loadData(apiConfig, journeyConfig, config):
    runHours = []
    if config['hoursPattern'].match(apiConfig['operatingHours']):
        runHours = [int(x) for x in apiConfig['operatingHours'].split('-')]
    if len(runHours) == 2 and not isRun(*runHours, check_time=datetime.now(config.get("timeZone")).time()):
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
        aircraft_snapshot_limit(planeAlertConfig),
        time_offset_hours=float(planeAlertConfig["timeOffsetHours"]),
        display_timezone=planeAlertConfig["displayTimezone"],
    )


def loadAdsbData(adsbConfig, route_cache=None, http=None, timing=False, record_writer=None):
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
            aircraft_snapshot_limit(adsbConfig),
        )
    if adsbConfig["routeLookupEnabled"] and aircraft and route_cache is not None:
        aircraft = route_cache.apply(aircraft, adsbConfig)
    featured_aircraft = aircraft[:int(adsbConfig["displayCount"])]
    if record_writer is None:
        save_aircraft_records(Path(adsbConfig["recordsStorePath"]), featured_aircraft, time(), timing)
    else:
        record_writer.submit(featured_aircraft)
    return aircraft


def loadAdsbRecordsData(adsbConfig: dict[str, Any]) -> list[AdsbRecordBoard] | bool:
    """Load persisted ADS-B record boards for display."""
    if not adsbConfig["enabled"]:
        return False
    return load_adsb_record_boards(Path(adsbConfig["recordsStorePath"]), windows=adsbConfig["recordsWindows"])

import os
import re
import math
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from adsb_records import normalize_record_windows
from scroll_sync import parse_scroll_speed


DEFAULT_ADSB_RECORDS_STORE_PATH = "/data/adsb-records.json"
DEFAULT_ADSB_TOP_LEFT_TEMPLATE = "{position_ordinal}  {display_name}"
DEFAULT_ADSB_TOP_RIGHT_TEMPLATE = (
    "{aircraft_type}  {summary_speed}  {distance}  {altitude}"
)
DEFAULT_ADSB_SCROLL_TEMPLATE = "{detail}"
DEFAULT_ADSB_NEXT_LEFT_TEMPLATE = "{loop_aircraft}"
DEFAULT_ADSB_NEXT_RIGHT_TEMPLATE = "{loop_info}"

DEFAULT_PLANE_ALERT_TOP_LEFT_TEMPLATE = "{position_ordinal}  {summary_left}"
DEFAULT_PLANE_ALERT_TOP_RIGHT_TEMPLATE = "{summary_right}"
DEFAULT_PLANE_ALERT_SCROLL_TEMPLATE = "{detail}"
DEFAULT_PLANE_ALERT_NEXT_LEFT_TEMPLATE = "{loop_alert}"
DEFAULT_PLANE_ALERT_NEXT_RIGHT_TEMPLATE = "{db_category}  {loop_info}"

DEFAULT_LAST_LINE_TEXT = "****Last Line****"
MAX_PLANE_ALERT_DISPLAY_COUNT = 30


ENV_ALIASES = {
    "systemTimeZone": ("TZ",),
    "systemTargetFPS": ("targetFPS",),
    "systemScrollSpeed": ("scrollSpeed",),
    "systemSmoothHorizontalScroll": ("smoothHorizontalScroll",),
    "systemFPSTime": ("fpsTime",),
    "systemPerformanceTiming": ("performanceTiming",),
    "systemFastOledPacking": ("fastOledPacking",),
    "systemScreenRotation": ("screenRotation",),
    "systemScreenBlankHours": ("screenBlankHours",),
    "systemHeadless": ("headless",),
    "systemDebug": ("debug",),
    "systemDualScreen": ("dualScreen",),
    "systemFirstEntryBold": ("firstDepartureBold",),
    "systemLowerRowInterval": ("loopDepartureInterval",),
    "systemLastLineText": ("lastLineText",),
    "systemModes": ("transportModes",),
    "systemModeDurationSeconds": ("transportModeDurationSeconds", "modeSwitchInterval"),
    "systemModeCycleCount": ("transportModeCycleCount", "modeRunCount"),
    "systemTransitionDurationSeconds": ("transportTransitionDurationSeconds", "intermissionDuration"),
    "systemFallbackMode": ("transportFallbackMode",),
    "trainApiKey": ("apiKey",),
    "trainDepartureStation": ("departureStation",),
    "trainDestinationStation": ("destinationStation",),
    "trainTimeOffset": ("timeOffset",),
    "trainRefreshTime": ("refreshTime",),
    "trainOperatingHours": ("operatingHours",),
    "trainOutOfHoursName": ("outOfHoursName",),
    "trainScreen1Platform": ("screen1Platform",),
    "trainScreen2Platform": ("screen2Platform",),
    "trainIndividualStationDepartureTime": ("individualStationDepartureTime",),
    "trainShowDepartureNumbers": ("showDepartureNumbers",),
    "trainLoopDepartureCount": ("loopDepartureCount",),
}


def _env_value(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is not None:
        return value
    for alias in ENV_ALIASES.get(name, ()):
        value = os.getenv(alias)
        if value not in (None, ""):
            return value
    return default


def _env_bool(name: str, default: bool = False) -> bool:
    value = _env_value(name)
    if value is None:
        return default
    return value.upper() == "TRUE"


def _env_int(
    name: str,
    default: int,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    try:
        value = int(_env_value(name) or default)
    except ValueError:
        logging.warning("Invalid %s; using default", name)
        value = default
    if minimum is not None and value < minimum:
        return minimum
    if maximum is not None and value > maximum:
        return maximum
    return value


def _env_float(
    name: str,
    default: float,
    minimum: float | None = None,
) -> float:
    try:
        value = float(_env_value(name) or default)
        if not math.isfinite(value):
            raise ValueError
    except ValueError:
        logging.warning("Invalid %s; using default", name)
        value = default
    if minimum is not None and value < minimum:
        return minimum
    return value


def _env_optional_float(name: str) -> float | None:
    value = _env_value(name)
    if value in (None, ""):
        return None
    try:
        parsed = float(value)
        if math.isfinite(parsed):
            return parsed
    except ValueError:
        pass
    logging.warning("Invalid %s; ignoring optional value", name)
    return None


def _env_optional_int(
    name: str,
    minimum: int | None = None,
) -> int | None:
    value = _env_value(name)
    if value in (None, ""):
        return None
    try:
        parsed = int(value)
    except ValueError:
        logging.warning("Invalid %s; ignoring optional value", name)
        return None
    if minimum is not None and parsed < minimum:
        return minimum
    return parsed


# validate platform number
def parsePlatformData(platform):
    if platform is None:
        return ""
    elif bool(re.match(r'^(?:\d{1,2}[A-D]|[A-D]|\d{1,2})$', platform)):
        return platform
    else:
        return ""


def _transport_mode_requested(raw_modes: str | None, mode_names: set[str]) -> bool:
    if raw_modes is None:
        return False
    return any(
        raw_mode.strip().lower() in mode_names
        for raw_mode in raw_modes.split(",")
    )


def _default_transport_modes(
    raw_modes: str | None,
    adsb_enabled: bool,
    plane_alert_enabled: bool,
) -> str:
    configured_modes = (raw_modes or "").strip()
    if configured_modes and configured_modes.lower() != "train":
        return configured_modes

    modes = ["train"]
    if adsb_enabled:
        modes.append("adsb")
    if plane_alert_enabled:
        modes.append("plane-alert")
    return ",".join(modes)


def loadConfig():
    data = {
        "journey": {},
        "api": {},
        "transport": {},
        "adsb": {},
        "planeAlert": {},
    }

    data["targetFPS"] = _env_int("systemTargetFPS", 70, 0, 240)
    data["scrollSpeed"] = parse_scroll_speed(_env_value("systemScrollSpeed"))
    data["smoothHorizontalScroll"] = _env_bool("systemSmoothHorizontalScroll")
    data["refreshTime"] = _env_int("trainRefreshTime", 120, 1)
    data["fpsTime"] = _env_int("systemFPSTime", 10, 1)
    data["performanceTiming"] = _env_bool("systemPerformanceTiming")
    data["fastOledPacking"] = _env_bool("systemFastOledPacking")
    data["screenRotation"] = _env_int("systemScreenRotation", 2, 0, 3)
    data["screenBlankHours"] = _env_value("systemScreenBlankHours") or ""
    data["headless"] = _env_bool("systemHeadless")

    debug = _env_value("systemDebug", "")
    data["debug"] = False
    if debug.upper() == "TRUE":
        data["debug"] = True
    elif debug.isnumeric():
        data["debug"] = int(debug)

    data["dualScreen"] = _env_bool("systemDualScreen")
    data["firstDepartureBold"] = _env_value("systemFirstEntryBold", "").upper() != "FALSE"
    data["hoursPattern"] = re.compile("^((2[0-3]|[0-1]?[0-9])-(2[0-3]|[0-1]?[0-9]))$")

    data["journey"]["departureStation"] = _env_value("trainDepartureStation") or "PAD"

    data["journey"]["destinationStation"] = _env_value("trainDestinationStation") or ""
    if data["journey"]["destinationStation"] == "null" or data["journey"]["destinationStation"] == "undefined":
        data["journey"]["destinationStation"] = ""

    data["journey"]["individualStationDepartureTime"] = _env_bool("trainIndividualStationDepartureTime")

    data["journey"]["outOfHoursName"] = _env_value("trainOutOfHoursName") or "London Paddington"
    data["journey"]["stationAbbr"] = {"International": "Intl."}
    data["journey"]['timeOffset'] = str(_env_int("trainTimeOffset", 0, -120, 120))
    data["journey"]["screen1Platform"] = parsePlatformData(_env_value("trainScreen1Platform"))
    data["journey"]["screen2Platform"] = parsePlatformData(_env_value("trainScreen2Platform"))

    data["api"]["apiKey"] = _env_value("trainApiKey") or None
    data["api"]["operatingHours"] = _env_value("trainOperatingHours") or ""

    data["showDepartureNumbers"] = _env_bool("trainShowDepartureNumbers")
    data["loopDepartureCount"] = _env_int("trainLoopDepartureCount", 10, 2, 10)
    data["loopDepartureInterval"] = _env_int("systemLowerRowInterval", 10, 1)

    raw_transport_modes = _env_value("systemModes")

    data["adsb"]["enabled"] = _env_bool(
        "adsbEnabled",
        False,
    ) or _transport_mode_requested(
        raw_transport_modes,
        {"adsb", "adsb-records", "adsb-stats", "records"},
    )
    data["adsb"]["sourceUrl"] = (
        _env_value("adsbSourceUrl")
        or "http://192.168.1.74/readsb/data/aircraft.json"
    )
    data["adsb"]["userAgent"] = (
        _env_value("adsbUserAgent")
        or "Mozilla/5.0 TrainDepartureDisplay/ADS-B"
    )
    data["adsb"]["fetchTimeout"] = _env_float(
        "adsbFetchTimeout",
        2.0,
        minimum=0.1,
    )
    data["adsb"]["refreshTime"] = _env_int("adsbRefreshTime", 10, minimum=1)
    data["adsb"]["displayCount"] = _env_int("adsbDisplayCount", 5, minimum=1)
    data["adsb"]["lowerRowCount"] = _env_optional_int("adsbLowerRowCount", minimum=0)
    data["adsb"]["homeLat"] = _env_optional_float("adsbHomeLat")
    data["adsb"]["homeLon"] = _env_optional_float("adsbHomeLon")
    for setting, bound in (("homeLat", 90), ("homeLon", 180)):
        value = data["adsb"][setting]
        if value is not None and not -bound <= value <= bound:
            logging.warning("Invalid ADS-B home coordinate; ignoring setting")
            data["adsb"][setting] = None
    data["adsb"]["maxAgeSeconds"] = _env_float(
        "adsbMaxAgeSeconds",
        30.0,
        minimum=0.0,
    )
    data["adsb"]["maxDistanceNm"] = _env_optional_float("adsbMaxDistanceNm")
    data["adsb"]["minAltitudeFt"] = _env_optional_int("adsbMinAltitudeFt")
    data["adsb"]["routeLookupEnabled"] = _env_bool(
        "adsbRouteLookupEnabled",
        False,
    )
    data["adsb"]["routeApiUrl"] = (
        _env_value("adsbRouteApiUrl")
        or "https://api.adsb.lol/api/0/routeset"
    )
    data["adsb"]["routeFetchTimeout"] = _env_float(
        "adsbRouteFetchTimeout",
        4.0,
        minimum=0.1,
    )
    data["adsb"]["routeDisplay"] = (
        _env_value("adsbRouteDisplay") or "iata"
    ).lower()
    if data["adsb"]["routeDisplay"] not in ("iata", "icao", "city"):
        data["adsb"]["routeDisplay"] = "iata"

    data["adsb"]["topLeftTemplate"] = (
        _env_value("adsbTopLeftTemplate") or DEFAULT_ADSB_TOP_LEFT_TEMPLATE
    )
    data["adsb"]["topRightTemplate"] = (
        _env_value("adsbTopRightTemplate") or DEFAULT_ADSB_TOP_RIGHT_TEMPLATE
    )
    data["adsb"]["scrollTemplate"] = (
        _env_value("adsbScrollTemplate") or DEFAULT_ADSB_SCROLL_TEMPLATE
    )
    data["adsb"]["nextLeftTemplate"] = (
        _env_value("adsbNextLeftTemplate") or DEFAULT_ADSB_NEXT_LEFT_TEMPLATE
    )
    data["adsb"]["nextRightTemplate"] = (
        _env_value("adsbNextRightTemplate") or DEFAULT_ADSB_NEXT_RIGHT_TEMPLATE
    )
    data["adsb"]["recordsStorePath"] = (
        _env_value("adsbRecordsStorePath") or DEFAULT_ADSB_RECORDS_STORE_PATH
    )
    data["adsb"]["recordsWindows"] = normalize_record_windows(
        _env_value("adsbRecordsWindows"),
    )
    data["adsb"]["recordsLowerRowCount"] = _env_optional_int("adsbRecordsLowerRowCount", minimum=0)

    data["planeAlert"]["enabled"] = _env_bool(
        "planeAlertEnabled",
        False,
    ) or _transport_mode_requested(
        raw_transport_modes,
        {"plane-alert", "planealert"},
    )
    data["planeAlert"]["sourceUrl"] = (
        _env_value("planeAlertSourceUrl")
        or "http://192.168.1.74:8083/cgi/stream.sh?mode=plane-alert&date=all"
    )
    data["planeAlert"]["userAgent"] = (
        _env_value("planeAlertUserAgent")
        or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        )
    )
    data["planeAlert"]["fetchTimeout"] = _env_float(
        "planeAlertFetchTimeout",
        90.0,
        minimum=0.1,
    )
    data["planeAlert"]["refreshTime"] = _env_int(
        "planeAlertRefreshTime",
        30,
        minimum=1,
    )
    data["planeAlert"]["displayCount"] = _env_int(
        "planeAlertDisplayCount",
        MAX_PLANE_ALERT_DISPLAY_COUNT,
        minimum=1,
        maximum=MAX_PLANE_ALERT_DISPLAY_COUNT,
    )
    data["planeAlert"]["lowerRowCount"] = _env_optional_int("planeAlertLowerRowCount", minimum=0)
    data["planeAlert"]["maxAgeHours"] = _env_optional_float(
        "planeAlertMaxAgeHours",
    )
    data["planeAlert"]["timeOffsetHours"] = _env_float(
        "planeAlertTimeOffset",
        0.0,
    )
    time_zone = _env_value("systemTimeZone")
    try:
        zone = ZoneInfo(time_zone) if time_zone else None
    except (ZoneInfoNotFoundError, ValueError):
        logging.warning("Invalid systemTimeZone; using Europe/London")
        zone = ZoneInfo("Europe/London")
    data["timeZone"] = zone
    data["planeAlert"]["displayTimezone"] = zone.key if zone else "Europe/London"
    data["planeAlert"]["topLeftTemplate"] = (
        _env_value("planeAlertTopLeftTemplate")
        or DEFAULT_PLANE_ALERT_TOP_LEFT_TEMPLATE
    )
    data["planeAlert"]["topRightTemplate"] = (
        _env_value("planeAlertTopRightTemplate")
        or DEFAULT_PLANE_ALERT_TOP_RIGHT_TEMPLATE
    )
    data["planeAlert"]["scrollTemplate"] = (
        _env_value("planeAlertScrollTemplate")
        or DEFAULT_PLANE_ALERT_SCROLL_TEMPLATE
    )
    data["planeAlert"]["nextLeftTemplate"] = (
        _env_value("planeAlertNextLeftTemplate")
        or DEFAULT_PLANE_ALERT_NEXT_LEFT_TEMPLATE
    )
    data["planeAlert"]["nextRightTemplate"] = (
        _env_value("planeAlertNextRightTemplate")
        or DEFAULT_PLANE_ALERT_NEXT_RIGHT_TEMPLATE
    )

    data["transport"]["modes"] = _default_transport_modes(
        raw_transport_modes,
        data["adsb"]["enabled"],
        data["planeAlert"]["enabled"],
    )
    data["transport"]["lastLineText"] = (
        _env_value("systemLastLineText") or DEFAULT_LAST_LINE_TEXT
    )
    data["transport"]["modeDurationSeconds"] = _env_int(
        "systemModeDurationSeconds",
        300,
        minimum=1,
    )
    data["transport"]["modeCycleCount"] = _env_optional_int(
        "systemModeCycleCount",
        minimum=1,
    )
    data["transport"]["transitionDurationSeconds"] = _env_float(
        "systemTransitionDurationSeconds",
        2.0,
        minimum=2.0,
    )
    # Keep the old configuration keys during the environment-name migration.
    data["transport"]["modeSwitchInterval"] = data["transport"][
        "modeDurationSeconds"
    ]
    data["transport"]["modeRunCount"] = data["transport"]["modeCycleCount"]
    data["transport"]["intermissionDuration"] = data["transport"][
        "transitionDurationSeconds"
    ]
    data["transport"]["fallbackMode"] = (
        _env_value("systemFallbackMode") or "train"
    ).lower()
    if data["transport"]["fallbackMode"] not in {"train", "none"}:
        # Legacy users could specify any non-train value to disable fallback.
        logging.warning("Unknown systemFallbackMode; using unavailable screen")
        data["transport"]["fallbackMode"] = "none"

    return data


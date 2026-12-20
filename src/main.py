import os
import signal
import time
from functools import lru_cache
from pathlib import Path

import requests

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from PIL import ImageFont, Image, ImageDraw

from adsb import (
    AdsbAircraft,
    build_aircraft_template_text,
    select_featured_aircraft_index,
    select_secondary_aircraft_display_rows,
)
from adsb_records import (
    AdsbRecordBoard,
    build_record_summary_text,
    format_record_line,
)
from config import loadConfig
from plane_alert import (
    PlaneAlert,
    PlaneAlertHistoryCache,
    build_plane_alert_template_text,
    select_featured_plane_alert_index,
    select_secondary_plane_alert_display_rows,
)
from open import isRun
from departure_loop import (
    build_loop_state,
    get_looped_departures,
    ordinal,
)
from transport_modes import (
    MINIMUM_INTERMISSION_DURATION_S,
    TRANSITION_IMAGE_NAMES,
    TransitionState,
    build_mode_state,
    mark_transition_visible,
    mode_run_duration_s,
    parse_modes,
    transition_image_name,
    transition_is_complete,
    aligned_mode_switch_interval_s,
    update_mode_state,
)
from refresh_cache import AsyncRefreshCache
from bitmap_cache import BitmapTextCache
from display_runtime import (
    ActiveFrameRate, DisplayTiming, ModeMetadataCache, TrainPageClock, cycle_finished,
    deduplicate_display, log_operation_timing,
)
from route_cache import RouteCache
from data_sources import loadData, loadAdsbData, loadAdsbRecordsData, loadPlaneAlertData
from record_writer import AdsbRecordWriter
from oled import FastSSD1322
from scroll_sync import (
    SCROLL_REQUIRED_CYCLES,
    DETAIL_SCROLL_PAUSE_S,
    TRAIN_SCROLL_PAUSE_S,
    ScrollCompletion,
    ScrollGeometry,
    ScrollMotion,
    aircraft_snapshot_limit,
    departure_loop_frame,
    mode_scroll_required_cycles,
)

from luma.core.interface.serial import spi, noop
from luma.core.render import canvas
from luma.oled.device import ssd1322
from luma.core.virtual import viewport, snapshot
from luma.core.sprite_system import framerate_regulator

import socket, re, uuid
from typing import Any, Callable

def makeFont(name, size):
    font_path = os.path.abspath(
        os.path.join(
            os.path.dirname(__file__),
            'fonts',
            name
        )
    )
    return ImageFont.truetype(font_path, size, layout_engine=ImageFont.Layout.BASIC)


def renderDestination(departure, font, pos):
    departureTime = departure["aimed_departure_time"]
    destinationName = departure["destination_name"]

    def drawText(draw, *_):
        if config["showDepartureNumbers"]:
            train = f"{pos}  {departureTime}  {destinationName}"
        else:
            train = f"{departureTime}  {destinationName}"
        _, _, bitmap = cachedBitmapText(train, font)
        draw.bitmap((0, 0), bitmap, fill="yellow")

    return drawText


def renderServiceStatus(departure):
    def drawText(draw, width, *_):
        train = ""

        if departure["expected_departure_time"] == "On time":
            train = "On time"
        elif departure["expected_departure_time"] == "Cancelled":
            train = "Cancelled"
        elif departure["expected_departure_time"] == "Delayed":
            train = "Delayed"
        else:
            if isinstance(departure["expected_departure_time"], str):
                train = 'Exp ' + departure["expected_departure_time"]

            if departure["aimed_departure_time"] == departure["expected_departure_time"]:
                train = "On time"

        w, _, bitmap = cachedBitmapText(train, font)
        draw.bitmap((width - w, 0), bitmap, fill="yellow")
    return drawText


def renderPlatform(departure):
    def drawText(draw, *_):
        if "platform" in departure:
            platform = "Plat " + departure["platform"]
            if departure["platform"].lower() == "bus":
                platform = "BUS"
            _, _, bitmap = cachedBitmapText(platform, font)
            draw.bitmap((0, 0), bitmap, fill="yellow")
    return drawText


def renderCallingAt(draw, *_):
    stations = "Calling at: "
    _, _, bitmap = cachedBitmapText(stations, font)
    draw.bitmap((0, 0), bitmap, fill="yellow")


bitmapRenderCache = BitmapTextCache(max_entries=512)
clockRenderCache = BitmapTextCache(max_entries=128, max_bytes=256 * 1024)


def cachedBitmapText(text, font):
    return bitmapRenderCache.get(text, font)


CACHE_REFRESH_CHECK_INTERVAL_S = 1.0
# Leave time for fetching and record-store persistence before rendering.
PREFETCH_LEAD_TIME_S = 10.0
PLANE_ENTRY_SCROLL_MULTIPLIER = 2.0
STATIC_SNAPSHOT_INTERVAL_S = 60.0
SCROLL_SNAPSHOT_INTERVAL_S = 0.02
LOWER_ROW_HEIGHT = 12
LOWER_ROWS_BLOCK_HEIGHT = 2 * LOWER_ROW_HEIGHT
LOWER_ROW_CHANGE_RATE = 0.8
# A single timestamp shared by every hotspot on both displays in a frame.
render_frame_time = time.monotonic()
train_loop_elapsed = 0.0
mode_metadata = ModeMetadataCache()
SCROLL_SYNCED_MODES = {"adsb", "adsb-records", "plane-alert"}


def mode_entry_interval_s(
    mode: str,
    app_config: dict[str, Any],
    value: Any | None = None,
) -> float:
    """Return seconds to keep a mode entry active before advancing."""
    return mode_metadata.get(mode, app_config, value, _calculate_mode_entry_interval)


def _calculate_mode_entry_interval(mode, app_config, value):
    base_interval = max(1.0, float(app_config["loopDepartureInterval"]))
    if mode in {"adsb", "plane-alert"}:
        base_interval *= PLANE_ENTRY_SCROLL_MULTIPLIER
    elif mode == "train":
        return max(base_interval, LOWER_ROWS_BLOCK_HEIGHT / app_config["scrollSpeed"]) / LOWER_ROW_CHANGE_RATE

    detail_duration = max_mode_scroll_duration_s(mode, value, app_config)
    page_count = (_max_summary_row_count(mode, value, app_config) + 1) // 2
    if page_count > 1:
        lower_interval = _summary_page_interval(page_count, detail_duration, app_config)
        base_interval = max(base_interval, page_count * lower_interval)
    return max(base_interval, detail_duration)


def _max_summary_row_count(mode, value, app_config):
    if not isinstance(value, list):
        return 0
    if mode in {"adsb", "plane-alert"}:
        settings = app_config["adsb" if mode == "adsb" else "planeAlert"]
        return _aircraft_summary_window(settings, len(value))
    if mode == "adsb-records":
        limit = app_config["adsb"]["recordsLowerRowCount"]
        available = max((len(board.records) for board in value), default=0)
        return available if limit is None else min(available, limit)
    return 0


def _aircraft_summary_window(settings, available):
    limit = settings["lowerRowCount"]
    return min(available, settings["displayCount"] if limit is None else limit)


def _summary_page_interval(page_count, detail_duration, app_config):
    slide_time = LOWER_ROWS_BLOCK_HEIGHT / app_config["scrollSpeed"]
    preferred = float(app_config["loopDepartureInterval"])
    # Fit pages alongside the detail scroll when possible, with a readable hold.
    nominal_interval = max(slide_time, min(preferred, max(slide_time + 1.0, detail_duration / page_count)))
    return nominal_interval / LOWER_ROW_CHANGE_RATE


def effective_scroll_frame_interval_s(app_config: dict[str, Any]) -> float:
    """Return the slowest expected frame interval for scroll animation."""
    target_fps = float(app_config.get("targetFPS") or 0)
    return max(SCROLL_SNAPSHOT_INTERVAL_S, 1.0 / target_fps) if target_fps > 0 else SCROLL_SNAPSHOT_INTERVAL_S


def max_mode_scroll_duration_s(
    mode: str,
    value: Any | None,
    app_config: dict[str, Any],
) -> float:
    """Return the longest scroll animation duration needed by a mode."""
    scroll_texts = mode_scroll_texts(mode, value, app_config)
    if not scroll_texts:
        return 0.0
    return max(
        scroll_animation_duration_s(
            text,
            speed=app_config["scrollSpeed"],
            frame_interval_s=effective_scroll_frame_interval_s(app_config),
            cycles=mode_scroll_required_cycles(mode),
        )
        for text in scroll_texts
    )


def mode_scroll_texts(
    mode: str,
    value: Any | None,
    app_config: dict[str, Any],
) -> list[str]:
    """Return scroll-row texts that can be displayed for a transport mode."""
    if not isinstance(value, list):
        return []

    if mode == "adsb":
        aircraft = value[: app_config["adsb"]["displayCount"]]
        if not all(isinstance(item, AdsbAircraft) for item in aircraft):
            return []
        template = app_config["adsb"]["scrollTemplate"]
        return [
            build_aircraft_template_text(template, item, position)
            for position, item in enumerate(aircraft, start=1)
        ]

    if mode == "plane-alert":
        alerts = value[: app_config["planeAlert"]["displayCount"]]
        if not all(isinstance(item, PlaneAlert) for item in alerts):
            return []
        template = app_config["planeAlert"]["scrollTemplate"]
        return [
            build_plane_alert_template_text(template, alert, position)
            for position, alert in enumerate(alerts, start=1)
        ]

    if mode == "adsb-records":
        if not all(isinstance(item, AdsbRecordBoard) for item in value):
            return []
        return [build_record_summary_text(board) for board in value]

    return []


def scroll_animation_duration_s(
    text: str,
    *,
    speed: float,
    frame_interval_s: float = SCROLL_SNAPSHOT_INTERVAL_S,
    cycles: int = SCROLL_REQUIRED_CYCLES,
) -> float:
    """Estimate actual scroll time plus a frame-boundary allowance per cycle."""
    text_width, text_height, _bitmap = cachedBitmapText(text, font)
    duration = ScrollGeometry(text_width, text_height, speed).duration_s
    return (duration + 2 * frame_interval_s) * max(1, cycles)


def mode_entry_count(
    mode: str,
    value: Any,
    app_config: dict[str, Any],
) -> int:
    """Return the number of entries/pages needed for one full mode cycle."""
    if mode == "adsb" and isinstance(value, list):
        return max(1, min(len(value), int(app_config["adsb"]["displayCount"])))
    if mode == "plane-alert" and isinstance(value, list):
        return max(1, min(len(value), int(app_config["planeAlert"]["displayCount"])))
    if mode == "adsb-records" and isinstance(value, list):
        return max(1, len(value))
    if mode != "train" or not isinstance(value, tuple) or len(value) < 1:
        return 1

    departures = value[0]
    if not isinstance(departures, list):
        return 1
    loop_departure_count = int(app_config["loopDepartureCount"])
    platforms = [app_config["journey"]["screen1Platform"]]
    if app_config["dualScreen"]:
        platforms.append(app_config["journey"]["screen2Platform"])
    counts = [
        sum(1 for departure in departures if not platform or departure.get("platform") == platform)
        for platform in platforms
    ]
    visible_loop_departures = min(max(max(counts) - 1, 0), loop_departure_count)
    return max(1, (visible_loop_departures + 1) // 2)


def renderStations(
    stations,
    initial_pause_s=TRAIN_SCROLL_PAUSE_S,
    completion: ScrollCompletion | None = None,
    timing: DisplayTiming | None = None,
    pause_device=None,
):
    txt_width, txt_height, bitmap = cachedBitmapText(stations, font)
    motion = ScrollMotion(
        ScrollGeometry(txt_width, txt_height, config["scrollSpeed"], initial_pause_s),
        completion,
        smooth_horizontal=config["smoothHorizontalScroll"],
    )

    def drawText(draw, *_):
        position = motion.sample(render_frame_time)
        if pause_device is not None:
            pause_device.record_pause_until = motion.reading_pause_until(render_frame_time)
        if timing is not None:
            timing.scroll_sample(motion, position)
        if position is not None:
            draw.bitmap(position, bitmap, fill="yellow")

    return drawText


def renderTime(draw, width, *_):
    rawTime = datetime.now(config["timeZone"]).time()
    hour, minute, second = str(rawTime).split('.')[0].split(':')

    w1, _, HMBitmap = clockRenderCache.get("{}:{}".format(hour, minute), fontBoldLarge)
    w2, _, _ = clockRenderCache.get(':00', fontBoldTall)
    _, _, SBitmap = clockRenderCache.get(':{}'.format(second), fontBoldTall)

    draw.bitmap(((width - w1 - w2) / 2, 0), HMBitmap, fill="yellow")
    draw.bitmap((((width - w1 - w2) / 2) + w1, 5), SBitmap, fill="yellow")


def renderTimeWithModeLabel(label: str) -> Callable[..., None]:
    """Render the clock row with a transport mode label on the left."""

    def drawText(draw: ImageDraw.ImageDraw, width: int, *_: Any) -> None:
        renderTime(draw, width)
        _, _, bitmap = cachedBitmapText(label, font)
        draw.bitmap((0, 3), bitmap, fill="yellow")

    return drawText


def renderDebugScreen(lines):
    def drawDebug(draw, *_):
        # draw a box
        draw.rectangle((1, 1, 254, 45), outline="yellow", fill=None)

        # coords for each line of text
        coords = {
            '1A': (5, 5),
            '1B': (45, 5),
            '2A': (5, 18),
            '2B': (45, 18),
            '3A': (5, 31),
            '3B': (45, 31),
            '3C': (140, 31)
        }

        # loop through lines and check if cached
        for key, text in lines.items():
            w, _, bitmap = cachedBitmapText(text, font)
            draw.bitmap(coords[key], bitmap, fill="yellow")        

    return drawDebug

def renderWelcomeTo(xOffset):
    def drawText(draw, *_):
        text = "Welcome to"
        draw.text((int(xOffset), 0), text=text, font=fontBold, fill="yellow")

    return drawText


def renderPoweredBy(xOffset):
    def drawText(draw, *_):
        text = "Powered by"
        draw.text((int(xOffset), 0), text=text, font=fontBold, fill="yellow")

    return drawText


def renderNRE(xOffset):
    def drawText(draw, *_):
        text = "National Rail Enquiries"
        draw.text((int(xOffset), 0), text=text, font=fontBold, fill="yellow")

    return drawText


def renderName(xOffset):
    def drawText(draw, *_):
        text = "UK Train Departure Display"
        draw.text((int(xOffset), 0), text=text, font=fontBold, fill="yellow")

    return drawText

def renderVersion(xOffset):
    def drawText(draw, *_):
        text = "v" + getVersionNumber().strip() + " " + getVersionDate()
        draw.text((int(xOffset), 0), text=text, font=font, fill="yellow")

    return drawText

def renderDepartureStation(departureStation, xOffset):
    def draw(draw, *_):
        text = departureStation
        draw.text((int(xOffset), 0), text=text, font=fontBold, fill="yellow")

    return draw


def renderDots(draw, *_):
    text = ".  .  ."
    draw.text((0, 0), text=text, font=fontBold, fill="yellow")



def drawStartup(device, width, height):
    virtualViewport = viewport(device, width=width, height=height)

    with canvas(device):
        nameSize = int(fontBold.getlength("UK Train Departure Display"))
        versionSize = int(font.getlength("v" + getVersionNumber().strip() + " " + getVersionDate()))
        poweredSize = int(fontBold.getlength("Powered by"))
        NRESize = int(fontBold.getlength("National Rail Enquiries"))

        rowOne = snapshot(width, 10, renderName((width - nameSize) / 2), interval=10)
        rowTwo = snapshot(width, 10, renderVersion((width - versionSize) / 2), interval=10)
        rowThree = snapshot(width, 10, renderPoweredBy((width - poweredSize) / 2), interval=10)
        rowFour = snapshot(width, 10, renderNRE((width - NRESize) / 2), interval=10)

        if len(virtualViewport._hotspots) > 0:
            for hotspot, xy in virtualViewport._hotspots:
                virtualViewport.remove_hotspot(hotspot, xy)

        virtualViewport.add_hotspot(rowOne, (0, 0))
        virtualViewport.add_hotspot(rowTwo, (0, 12))
        virtualViewport.add_hotspot(rowThree, (0, 24))
        virtualViewport.add_hotspot(rowFour, (0, 36))

    return virtualViewport

def drawDebugScreen(device, width, height, screen="1", showTime=False):
    virtualViewport = viewport(device, width=width, height=height)

    versionNumber = getVersionNumber().strip()
    
    ipAddress = getIp()

    macAddress = ':'.join(re.findall('..', '%012x' % uuid.getnode())).upper()

    debugLines = {}

    # ok let's build the strings, there's a bit of optional data here so let's do it the old fashioned way with appends

    debugLines["1A"] = "Display"

    debugLines["1B"] = f"= {config['journey']['departureStation']}"

    # has a destination been set? add it in!
    if(config["journey"]["destinationStation"]):
        debugLines["1B"] += f"->{config['journey']['destinationStation']}"

    # what about a plaform?
    if(config["journey"]["screen"+screen+"Platform"]):
        debugLines["1B"] += f" (Plat{config['journey']['screen'+screen+'Platform']}) "
    else:
        debugLines["1B"] += " (PlatAll) "

    # refresh time
    debugLines["1B"] += f"{config['refreshTime']}s "
    
    # this wasn't set on my default so will wrap it in if, just in case
    if(config['api']['operatingHours']):
        debugLines["1B"] += f"{config['api']['operatingHours']}h"
    
    debugLines["2A"] = "Script"
    debugLines["2B"] = f"= T_D_D:  {versionNumber}"

    debugLines["3A"] = "Address"
    debugLines["3B"] = f"= {macAddress}"
    debugLines["3C"] = f"IP={ipAddress}"

    theBox = snapshot(width, 64, renderDebugScreen(debugLines), interval=config["refreshTime"])
    virtualViewport.add_hotspot(theBox, (0, 0))

    if(showTime):
        rowTime = snapshot(
        width,
        14,
        renderTimeWithModeLabel("ADSB"),
        interval=0.1,
    )
        virtualViewport.add_hotspot(rowTime, (0, 50))

    return virtualViewport




def drawBlankSignage(device, width, height, departureStation, *, clear_on_build=True):

    welcomeSize = int(fontBold.getlength("Welcome to"))
    stationSize = int(fontBold.getlength(departureStation))

    if clear_on_build:
        device.clear()

    virtualViewport = viewport(device, width=width, height=height)

    rowOne = snapshot(width, 10, renderWelcomeTo(
        (width - welcomeSize) / 2), interval=config["refreshTime"])
    rowTwo = snapshot(width, 10, renderDepartureStation(
        departureStation, (width - stationSize) / 2), interval=config["refreshTime"])
    rowThree = snapshot(width, 10, renderDots, interval=config["refreshTime"])
    # this will skip a second sometimes if set to 1, but a hotspot burns CPU
    # so set to snapshot of 0.1; you won't notice
    rowTime = snapshot(width, 14, renderTime, interval=0.1)

    if len(virtualViewport._hotspots) > 0:
        for vhotspot, xy in virtualViewport._hotspots:
            virtualViewport.remove_hotspot(vhotspot, xy)

    virtualViewport.add_hotspot(rowOne, (0, 0))
    virtualViewport.add_hotspot(rowTwo, (0, 12))
    virtualViewport.add_hotspot(rowThree, (0, 24))
    virtualViewport.add_hotspot(rowTime, (0, 50))

    return virtualViewport


@lru_cache(maxsize=len(TRANSITION_IMAGE_NAMES))
def load_transition_image(target_mode: str) -> Image.Image:
    """Load and cache a mode transition image."""
    image_path = (
        Path(__file__).resolve().parent
        / "images"
        / "transitions"
        / transition_image_name(target_mode)
    )
    with Image.open(image_path) as source_image:
        return source_image.convert("1").copy()


def drawTransitionScreen(
    display_device: Any,
    width: int,
    height: int,
    target_mode: str,
) -> Any:
    """Build a static transition screen while target data is refreshed."""
    transition_image = load_transition_image(target_mode)
    virtual_viewport = viewport(display_device, width=width, height=height)

    def render_transition(draw: ImageDraw.ImageDraw, *_: Any) -> None:
        draw.bitmap((0, 0), transition_image, fill="yellow")

    transition = snapshot(
        width,
        height,
        render_transition,
        interval=STATIC_SNAPSHOT_INTERVAL_S,
    )
    virtual_viewport.add_hotspot(transition, (0, 0))
    return virtual_viewport


# Compatibility name for callers using the previous public function.
drawIntermission = drawTransitionScreen


def platform_filter(departureData, platformNumber, station):
    platformDepartures = []
    for sub in departureData:
        if platformNumber == "":
            platformDepartures.append(sub)
        elif sub.get('platform') is not None:
            if sub['platform'] == platformNumber:
                res = sub
                platformDepartures.append(res)

    if len(platformDepartures) > 0:
        firstDepartureDestinations = platformDepartures[0]["calling_at_list"]
        platformData = platformDepartures, firstDepartureDestinations, station
    else:
        platformData = platformDepartures, "", station

    return platformData


def drawSignage(device, width, height, data, *, clear_on_build=True):

    virtualViewport = viewport(device, width=width, height=height)

    status = "Exp 00:00"
    callingAt = "Calling at: "
    platform = "Plat 888"

    departures, firstDepartureDestinations, departureStation = data

    w = int(font.getlength(callingAt))

    callingWidth = w
    width = virtualViewport.width

    # First measure the text size
    w = int(font.getlength(status))
    pw = int(font.getlength(platform))

    if len(departures) == 0:
        noTrains = drawBlankSignage(device, width=width, height=height,
                                    departureStation=departureStation, clear_on_build=clear_on_build)
        return noTrains

    firstFont = font
    if config['firstDepartureBold']:
        firstFont = fontBold

    rowOneA = snapshot(
        width - w - pw - 5, 10, renderDestination(departures[0], firstFont, '1st'), interval=config["refreshTime"])
    rowOneB = snapshot(w, 10, renderServiceStatus(
        departures[0]), interval=10)
    rowOneC = snapshot(pw, 10, renderPlatform(departures[0]), interval=config["refreshTime"])
    rowTwoA = snapshot(callingWidth, 10, renderCallingAt, interval=config["refreshTime"])
    rowTwoB = snapshot(width - callingWidth, 10,
                       renderStations(firstDepartureDestinations,
                                      timing=getattr(device, "scroll_timing", None)), interval=0.02)

    loop_state = build_loop_state(
        departures,
        config["loopDepartureCount"],
        time.monotonic(),
    )

    loop_row_gap = LOWER_ROW_HEIGHT
    loop_block_height = LOWER_ROWS_BLOCK_HEIGHT
    loop_frame_interval = SCROLL_SNAPSHOT_INTERVAL_S

    def draw_loop_destination(
        draw: ImageDraw.ImageDraw,
        y_offset: int,
        departure: dict[str, str],
        position: int,
        *_: Any,
    ) -> None:
        if config["showDepartureNumbers"]:
            train = f"{ordinal(position)}  {departure['aimed_departure_time']}  {departure['destination_name']}"
        else:
            train = f"{departure['aimed_departure_time']}  {departure['destination_name']}"
        _, _, bitmap = cachedBitmapText(train, font)
        draw.bitmap((0, y_offset), bitmap, fill="yellow")

    def draw_loop_status(
        draw: ImageDraw.ImageDraw,
        y_offset: int,
        departure: dict[str, str],
        _position: int,
        width: int,
    ) -> None:
        train = ""
        if departure["expected_departure_time"] == "On time":
            train = "On time"
        elif departure["expected_departure_time"] == "Cancelled":
            train = "Cancelled"
        elif departure["expected_departure_time"] == "Delayed":
            train = "Delayed"
        else:
            if isinstance(departure["expected_departure_time"], str):
                train = "Exp " + departure["expected_departure_time"]
            if departure["aimed_departure_time"] == departure["expected_departure_time"]:
                train = "On time"
        text_width, _, bitmap = cachedBitmapText(train, font)
        draw.bitmap((width - text_width, y_offset), bitmap, fill="yellow")

    def draw_loop_platform(
        draw: ImageDraw.ImageDraw,
        y_offset: int,
        departure: dict[str, str],
        _position: int,
        *_: Any,
    ) -> None:
        if "platform" not in departure:
            return
        platform = "Plat " + departure["platform"]
        if departure["platform"].lower() == "bus":
            platform = "BUS"
        _, _, bitmap = cachedBitmapText(platform, font)
        draw.bitmap((0, y_offset), bitmap, fill="yellow")

    if len(loop_state.departures) > 0:
        # Render each pair once, clipping the individual columns before
        # composing them into one scrolling bitmap.
        pages = []
        columns = [
            (0, width - w - pw, draw_loop_destination),
            (width - w - pw, pw, draw_loop_platform),
            (width - w, w, draw_loop_status),
        ]
        for index in range(0, len(loop_state.departures), 2):
            page = Image.new("L", (width, loop_block_height))
            departures_for_pair = get_looped_departures(loop_state.departures, index)
            for x, column_width, renderer in columns:
                column = Image.new("L", (column_width, loop_block_height))
                column_draw = ImageDraw.Draw(column)
                for row, (position, departure) in enumerate(departures_for_pair):
                    renderer(column_draw, row * loop_row_gap, departure, position, column_width)
                page.paste(column, (x, 0))
            pages.append(page)

        interval = mode_entry_interval_s("train", config)
        speed = config["scrollSpeed"]

        def render_loop_page(draw, *_):
            current, upcoming, offset = departure_loop_frame(
                train_loop_elapsed, len(loop_state.departures),
                interval, loop_block_height, speed,
            )
            draw.bitmap((0, -offset), pages[current // 2], fill="yellow")
            draw.bitmap((0, loop_block_height - offset), pages[upcoming // 2], fill="yellow")

        rowThree = snapshot(width, loop_block_height, render_loop_page,
                            interval=loop_frame_interval)

    rowTime = snapshot(width, 14, renderTime, interval=0.1)

    if len(virtualViewport._hotspots) > 0:
        for vhotspot, xy in virtualViewport._hotspots:
            virtualViewport.remove_hotspot(vhotspot, xy)

    virtualViewport.add_hotspot(rowOneA, (0, 0))
    virtualViewport.add_hotspot(rowOneB, (width - w, 0))
    virtualViewport.add_hotspot(rowOneC, (width - w - pw, 0))
    virtualViewport.add_hotspot(rowTwoA, (0, 12))
    virtualViewport.add_hotspot(rowTwoB, (callingWidth, 12))

    if len(loop_state.departures) > 0:
        virtualViewport.add_hotspot(rowThree, (0, 24))

    virtualViewport.add_hotspot(rowTime, (0, 50))

    return virtualViewport


def _fit_summary_bitmap(text, text_font, available, *, keep_end=False):
    if not text or available <= 0:
        return 0, None
    text_width, _, bitmap = cachedBitmapText(text, text_font)
    if text_width <= available:
        return text_width, bitmap

    marker = "..."
    best_width, _, best_bitmap = cachedBitmapText(marker, text_font)
    if best_width > available:
        return 0, None

    low, high = 1, len(text) - 1
    while low <= high:
        length = (low + high) // 2
        candidate = marker + text[-length:].lstrip() if keep_end else text[:length].rstrip() + marker
        candidate_width, _, candidate_bitmap = cachedBitmapText(candidate, text_font)
        if candidate_width <= available:
            best_width, best_bitmap = candidate_width, candidate_bitmap
            low = length + 1
        else:
            high = length - 1
    return best_width, best_bitmap


def renderAdsbSummary(left_text: str, right_text: str, display_font):
    def drawText(draw, width, *_):
        left_width = cachedBitmapText(left_text, display_font)[0] if left_text else 0
        right_width = cachedBitmapText(right_text, display_font)[0] if right_text else 0
        gap = 4 if left_text and right_text else 0
        available = max(0, width - gap)
        # Leave room for the callsign when the right side is too wide.
        right_budget = min(right_width, available - min(left_width, available // 2))
        right_width, right_bitmap = _fit_summary_bitmap(right_text, display_font, right_budget, keep_end=True)
        _, left_bitmap = _fit_summary_bitmap(left_text, display_font, available - right_width)

        if left_bitmap is not None:
            draw.bitmap((0, 0), left_bitmap, fill="yellow")
        if right_bitmap is not None:
            draw.bitmap(
                (width - right_width, 0),
                right_bitmap,
                fill="yellow",
            )

    return drawText


def build_summary_row_loop(
    width: int,
    rows: list[tuple[str, str | None]],
    detail_text: str,
    detail_cycles: int,
    completion: ScrollCompletion | None,
) -> snapshot | None:
    """Build a snapshot that slides through pairs of compact summary rows."""
    if not rows:
        return None
    pages = []
    for start in range(0, len(rows), 2):
        page = Image.new("L", (width, LOWER_ROWS_BLOCK_HEIGHT))
        draw = ImageDraw.Draw(page)
        for index, (left, right) in enumerate(rows[start:start + 2]):
            y = index * LOWER_ROW_HEIGHT
            left_width, _, left_bitmap = cachedBitmapText(left, font)
            x = max(0, (width - left_width) // 2) if right is None else 0
            draw.bitmap((x, y), left_bitmap, fill=255)
            if right:
                right_width, _, right_bitmap = cachedBitmapText(right, font)
                draw.bitmap((max(0, width - right_width), y), right_bitmap, fill=255)
        pages.append(page)

    if len(pages) == 1:
        def draw_static(draw, *_):
            draw.bitmap((0, 0), pages[0], fill="yellow")

        return snapshot(width, LOWER_ROWS_BLOCK_HEIGHT, draw_static, interval=STATIC_SNAPSHOT_INTERVAL_S)

    speed = config["scrollSpeed"]
    detail_duration = scroll_animation_duration_s(
        detail_text, speed=speed,
        frame_interval_s=effective_scroll_frame_interval_s(config), cycles=detail_cycles,
    )
    interval = _summary_page_interval(len(pages), detail_duration, config)
    clock = TrainPageClock(interval)
    if completion is not None:
        completion.lower_rows_pending = True

    def draw_loop(draw, *_):
        elapsed = clock.sample(render_frame_time)
        if completion is not None and clock.completed_pages >= len(pages):
            completion.lower_rows_pending = False
            if completion.complete:
                draw.bitmap((0, 0), pages[-1], fill="yellow")
                return
        current, upcoming, offset = departure_loop_frame(
            elapsed, len(rows), interval, LOWER_ROWS_BLOCK_HEIGHT, speed,
        )
        draw.bitmap((0, -offset), pages[current // 2], fill="yellow")
        if offset:
            draw.bitmap((0, LOWER_ROWS_BLOCK_HEIGHT - offset), pages[upcoming // 2], fill="yellow")

    return snapshot(width, LOWER_ROWS_BLOCK_HEIGHT, draw_loop, interval=SCROLL_SNAPSHOT_INTERVAL_S)


def renderAdsbBearing(aircraft):
    def drawText(draw, width, *_):
        bearing = f"{aircraft.bearing_deg:03d}deg"
        text_width, _, bitmap = cachedBitmapText(bearing, font)
        draw.bitmap((width - text_width, 0), bitmap, fill="yellow")

    return drawText


def renderTrackingLabel(draw, *_):
    label = "Tracking: "
    _, _, bitmap = cachedBitmapText(label, font)
    draw.bitmap((0, 0), bitmap, fill="yellow")


def drawAdsbSignage(
    device: Any,
    width: int,
    height: int,
    aircraft: list[Any],
    mode_elapsed_s: float | None = None,
    entry_index: int | None = None,
    scroll_completion: ScrollCompletion | None = None,
) -> Any:
    if len(aircraft) == 0:
        return drawBlankSignage(
            device,
            width=width,
            height=height,
            departureStation="No aircraft",
        )

    virtualViewport = viewport(device, width=width, height=height)
    width = virtualViewport.width
    firstFont = fontBold if config['firstDepartureBold'] else font

    top_left_template = config["adsb"]["topLeftTemplate"]
    top_right_template = config["adsb"]["topRightTemplate"]
    scroll_template = config["adsb"]["scrollTemplate"]
    next_left_template = config["adsb"]["nextLeftTemplate"]
    next_right_template = config["adsb"]["nextRightTemplate"]

    display_aircraft = aircraft[: config["adsb"]["displayCount"]]
    if entry_index is None:
        featured_index = select_featured_aircraft_index(
            display_aircraft,
            mode_elapsed_s if mode_elapsed_s is not None else time.monotonic(),
            mode_entry_interval_s("adsb", config, aircraft),
        )
    else:
        featured_index = entry_index % len(display_aircraft)
    featured_aircraft = display_aircraft[featured_index]
    featured_position = featured_index + 1
    top_left_text = build_aircraft_template_text(
        top_left_template,
        featured_aircraft,
        featured_position,
    )
    top_right_text = build_aircraft_template_text(
        top_right_template,
        featured_aircraft,
        featured_position,
    )
    scroll_text = build_aircraft_template_text(
        scroll_template,
        featured_aircraft,
        featured_position,
    )

    rowOneA = snapshot(
        width,
        10,
        renderAdsbSummary(top_left_text, top_right_text, firstFont),
        interval=STATIC_SNAPSHOT_INTERVAL_S,
    )
    rowTwoB = snapshot(
        width,
        10,
        renderStations(
            scroll_text,
            initial_pause_s=DETAIL_SCROLL_PAUSE_S,
            completion=scroll_completion,
            timing=getattr(device, "scroll_timing", None),
            pause_device=device if hasattr(device, "record_pause_until") else None,
        ),
        interval=SCROLL_SNAPSHOT_INTERVAL_S,
    )

    remaining = select_secondary_aircraft_display_rows(
        aircraft[:aircraft_snapshot_limit(config["adsb"])],
        featured_index,
        window=_aircraft_summary_window(config["adsb"], len(aircraft)),
    )
    rows = [
        (config["transport"]["lastLineText"], None)
        if plane is None
        else (
            build_aircraft_template_text(next_left_template, plane, position),
            build_aircraft_template_text(next_right_template, plane, position),
        )
        for position, plane in remaining
    ]
    rowThree = build_summary_row_loop(width, rows, scroll_text, SCROLL_REQUIRED_CYCLES, scroll_completion)

    rowTime = snapshot(
        width,
        14,
        renderTimeWithModeLabel("ADSB"),
        interval=0.1,
    )

    if len(virtualViewport._hotspots) > 0:
        for vhotspot, xy in virtualViewport._hotspots:
            virtualViewport.remove_hotspot(vhotspot, xy)

    virtualViewport.add_hotspot(rowOneA, (0, 0))
    virtualViewport.add_hotspot(rowTwoB, (0, 12))

    if rowThree is not None:
        virtualViewport.add_hotspot(rowThree, (0, 24))

    virtualViewport.add_hotspot(rowTime, (0, 50))

    return virtualViewport


def drawAdsbRecordsSignage(
    device: Any,
    width: int,
    height: int,
    boards: list[AdsbRecordBoard],
    mode_elapsed_s: float | None = None,
    entry_index: int | None = None,
    scroll_completion: ScrollCompletion | None = None,
) -> Any:
    """Build ADS-B record signage for day, week, and all-time boards."""
    if len(boards) == 0:
        return drawBlankSignage(
            device,
            width=width,
            height=height,
            departureStation="No ADS-B records",
        )

    virtualViewport = viewport(device, width=width, height=height)
    width = virtualViewport.width
    firstFont = fontBold if config['firstDepartureBold'] else font
    if entry_index is None:
        elapsed = mode_elapsed_s if mode_elapsed_s is not None else time.monotonic()
        entry_index = int(elapsed // mode_entry_interval_s("adsb-records", config, boards))
    board = boards[entry_index % len(boards)]

    top_left_text = board.title
    top_right_text = f"{board.observation_count} hits"
    scroll_text = build_record_summary_text(board)

    rowOne = snapshot(
        width,
        10,
        renderAdsbSummary(top_left_text, top_right_text, firstFont),
        interval=STATIC_SNAPSHOT_INTERVAL_S,
    )
    rowTwo = snapshot(
        width,
        10,
        renderStations(
            scroll_text,
            initial_pause_s=DETAIL_SCROLL_PAUSE_S,
            completion=scroll_completion,
            timing=getattr(device, "scroll_timing", None),
            pause_device=device if hasattr(device, "record_pause_until") else None,
        ),
        interval=SCROLL_SNAPSHOT_INTERVAL_S,
    )

    limit = config["adsb"]["recordsLowerRowCount"]
    rows = [(format_record_line(record), record.aircraft_type) for record in board.records[:limit]]
    if not rows and limit != 0:
        rows = [("Collecting first records", None)]
    rowThree = build_summary_row_loop(
        width, rows, scroll_text, mode_scroll_required_cycles("adsb-records"), scroll_completion,
    )
    rowTime = snapshot(
        width,
        14,
        renderTimeWithModeLabel("Statistics"),
        interval=0.1,
    )

    if len(virtualViewport._hotspots) > 0:
        for vhotspot, xy in virtualViewport._hotspots:
            virtualViewport.remove_hotspot(vhotspot, xy)

    virtualViewport.add_hotspot(rowOne, (0, 0))
    virtualViewport.add_hotspot(rowTwo, (0, 12))
    if rowThree is not None:
        virtualViewport.add_hotspot(rowThree, (0, 24))
    virtualViewport.add_hotspot(rowTime, (0, 50))

    return virtualViewport


def renderTemplateSummary(
    left_text: str,
    right_text: str,
    display_font: Any,
) -> Callable[..., None]:
    def drawText(draw: ImageDraw.ImageDraw, width: int, *_: Any) -> None:
        _, _, left_bitmap = cachedBitmapText(left_text, display_font)
        right_width, _, right_bitmap = cachedBitmapText(right_text, font)
        draw.bitmap((0, 0), left_bitmap, fill="yellow")
        if right_text:
            draw.bitmap(
                (max(0, width - right_width), 0),
                right_bitmap,
                fill="yellow",
            )

    return drawText


def drawPlaneAlertSignage(
    device: Any,
    width: int,
    height: int,
    alerts: list[Any],
    mode_elapsed_s: float | None = None,
    entry_index: int | None = None,
    scroll_completion: ScrollCompletion | None = None,
) -> Any:
    if len(alerts) == 0:
        return drawBlankSignage(
            device,
            width=width,
            height=height,
            departureStation="No alerts",
        )

    virtualViewport = viewport(device, width=width, height=height)
    width = virtualViewport.width
    firstFont = fontBold if config['firstDepartureBold'] else font

    display_alerts = alerts[: config["planeAlert"]["displayCount"]]
    top_left_template = config["planeAlert"]["topLeftTemplate"]
    top_right_template = config["planeAlert"]["topRightTemplate"]
    scroll_template = config["planeAlert"]["scrollTemplate"]
    next_left_template = config["planeAlert"]["nextLeftTemplate"]
    next_right_template = config["planeAlert"]["nextRightTemplate"]

    if entry_index is None:
        featured_index = select_featured_plane_alert_index(
            display_alerts,
            mode_elapsed_s if mode_elapsed_s is not None else time.monotonic(),
            mode_entry_interval_s("plane-alert", config, display_alerts),
        )
    else:
        featured_index = entry_index % len(display_alerts)
    featured_alert = display_alerts[featured_index]
    featured_position = featured_index + 1
    top_left_text = build_plane_alert_template_text(
        top_left_template,
        featured_alert,
        featured_position,
    )
    top_right_text = build_plane_alert_template_text(
        top_right_template,
        featured_alert,
        featured_position,
    )
    scroll_text = build_plane_alert_template_text(
        scroll_template,
        featured_alert,
        featured_position,
    )

    rowOneA = snapshot(
        width,
        10,
        renderAdsbSummary(top_left_text, top_right_text, firstFont),
        interval=STATIC_SNAPSHOT_INTERVAL_S,
    )
    rowTwoB = snapshot(
        width,
        10,
        renderStations(
            scroll_text,
            initial_pause_s=DETAIL_SCROLL_PAUSE_S,
            completion=scroll_completion,
            timing=getattr(device, "scroll_timing", None),
            pause_device=device if hasattr(device, "record_pause_until") else None,
        ),
        interval=SCROLL_SNAPSHOT_INTERVAL_S,
    )

    remaining = select_secondary_plane_alert_display_rows(
        alerts[:aircraft_snapshot_limit(config["planeAlert"])],
        featured_index,
        window=_aircraft_summary_window(config["planeAlert"], len(alerts)),
    )
    rows = [
        (config["transport"]["lastLineText"], None)
        if alert is None
        else (
            build_plane_alert_template_text(next_left_template, alert, position),
            build_plane_alert_template_text(next_right_template, alert, position),
        )
        for position, alert in remaining
    ]
    rowThree = build_summary_row_loop(width, rows, scroll_text, SCROLL_REQUIRED_CYCLES, scroll_completion)

    rowTime = snapshot(
        width,
        14,
        renderTimeWithModeLabel("Watchlist"),
        interval=0.1,
    )

    if len(virtualViewport._hotspots) > 0:
        for vhotspot, xy in virtualViewport._hotspots:
            virtualViewport.remove_hotspot(vhotspot, xy)

    virtualViewport.add_hotspot(rowOneA, (0, 0))
    virtualViewport.add_hotspot(rowTwoB, (0, 12))

    if rowThree is not None:
        virtualViewport.add_hotspot(rowThree, (0, 24))

    virtualViewport.add_hotspot(rowTime, (0, 50))

    return virtualViewport


def getIp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0)
    try:
        # doesn't even have to be reachable
        s.connect(('10.254.254.254', 1))
        IP = s.getsockname()[0]
    except Exception:
        IP = '127.0.0.1'
    finally:
        s.close()
    return IP

def getVersionNumber():
    return (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()

def getVersionDate():
    modification_timestamp = (Path(__file__).resolve().parent.parent / "VERSION").stat().st_mtime

    # Convert the timestamp to a readable datetime object
    return datetime.fromtimestamp(modification_timestamp).strftime('%d %b %Y')


def next_transport_mode(modes: list[str], active_mode: str) -> str | None:
    """Return the mode that follows the active transport mode."""
    if len(modes) < 2 or active_mode not in modes:
        return None
    active_index = modes.index(active_mode)
    return modes[(active_index + 1) % len(modes)]


def active_mode_limit_s(
    mode: str,
    value: Any,
    app_config: dict[str, Any],
) -> float:
    """Return seconds before the active transport mode will switch."""
    entry_interval = mode_entry_interval_s(mode, app_config, value)
    mode_cycle_count = app_config["transport"].get("modeCycleCount")
    if mode_cycle_count is None:
        switch_interval = float(app_config["transport"]["modeDurationSeconds"])
        return aligned_mode_switch_interval_s(switch_interval, entry_interval)
    return mode_run_duration_s(
        mode,
        mode_entry_count(mode, value, app_config),
        entry_interval,
        int(mode_cycle_count),
    )


def prefetch_modes_for_next_cycle(
    caches: dict[str, AsyncRefreshCache[Any]],
    modes: list[str],
    active_mode: str,
    now: float,
) -> None:
    """Start refreshes for the next mode before it is displayed."""
    next_mode = next_transport_mode(modes, active_mode)
    if next_mode is None or next_mode not in caches:
        return

    next_cache = caches[next_mode]
    # Refresh early when the value will become stale before the mode switch.
    prefetch_maximum_age_s = max(
        0.0,
        next_cache.refresh_interval_s - PREFETCH_LEAD_TIME_S,
    )
    next_cache.refresh_if_stale(now, prefetch_maximum_age_s)


def draw_cached_train_signage(
    primary_device: Any,
    secondary_device: Any,
    width: int,
    height: int,
    train_data: Any,
    *,
    clear_on_build: bool = True,
) -> tuple[Any, Any]:
    """Build train viewports from cached train data without network I/O."""
    if train_data is None or train_data is False:
        message = "Loading trains" if train_data is None else "Trains unavailable"
        primary = drawBlankSignage(
            primary_device,
            width=width,
            height=height,
            departureStation=message,
            clear_on_build=clear_on_build,
        )
        secondary = None
        if config['dualScreen']:
            secondary = drawBlankSignage(
                secondary_device,
                width=width,
                height=height,
                departureStation=message,
                clear_on_build=clear_on_build,
            )
        return primary, secondary

    if train_data[0] is False:
        primary = drawBlankSignage(
            primary_device,
            width=width,
            height=height,
            departureStation=train_data[2],
            clear_on_build=clear_on_build,
        )
        secondary = None
        if config['dualScreen']:
            secondary = drawBlankSignage(
                secondary_device,
                width=width,
                height=height,
                departureStation=train_data[2],
                clear_on_build=clear_on_build,
            )
        return primary, secondary

    departure_data = train_data[0]
    station = train_data[2]
    screen_data = platform_filter(
        departure_data,
        config["journey"]["screen1Platform"],
        station,
    )
    primary = drawSignage(
        primary_device,
        width=width,
        height=height,
        data=screen_data,
        clear_on_build=clear_on_build,
    )
    secondary = None
    if config['dualScreen']:
        screen2_data = platform_filter(
            departure_data,
            config["journey"]["screen2Platform"],
            station,
        )
        secondary = drawSignage(
            secondary_device,
            width=width,
            height=height,
            data=screen2_data,
            clear_on_build=clear_on_build,
        )
    return primary, secondary

def draw_cached_mode(primary, secondary, width, height, mode, value, entry_index, elapsed, fallback):
    """Select and build the view for a cache snapshot; never perform network I/O."""
    if mode == "train" or (value is False and config["transport"]["fallbackMode"] == "train"):
        first, second = draw_cached_train_signage(primary, secondary, width, height,
                                                  value if mode == "train" else fallback)
        return first, second, None

    labels = {"adsb": "ADS-B", "adsb-records": "ADS-B records", "plane-alert": "Plane-Alert"}
    if value is None or value is False:
        label = f"Loading {labels[mode]}" if value is None else f"{labels[mode]} unavailable"
        first = drawBlankSignage(primary, width, height, label)
        second = drawBlankSignage(secondary, width, height, label) if secondary is not None else None
        return first, second, None

    renderer = {"adsb": drawAdsbSignage, "adsb-records": drawAdsbRecordsSignage,
                "plane-alert": drawPlaneAlertSignage}[mode]
    completion = ScrollCompletion(mode_scroll_required_cycles(mode)) if value else None
    first = renderer(primary, width, height, value, mode_elapsed_s=elapsed,
                     entry_index=entry_index, scroll_completion=completion)
    second = renderer(secondary, width, height, value, mode_elapsed_s=elapsed,
                      entry_index=entry_index) if secondary is not None else None
    return first, second, completion


def main(max_frames: int | None = None, *, should_stop: Callable[[], bool] | None = None):
    """Run the display. A finite frame count supports the hardware-free harness."""
    global config, font, fontBold, fontBoldTall, fontBoldLarge, render_frame_time, train_loop_elapsed
    frames = 0
    record_writer = None
    try:
        print('Starting Train Departure Display v' + getVersionNumber())
        config = loadConfig()
        timing_enabled = config["performanceTiming"]
        timing = DisplayTiming(config["targetFPS"], config["scrollSpeed"]) if timing_enabled else None
        display_driver = FastSSD1322 if config["fastOledPacking"] else ssd1322
        print(("Display settings: modes={}, FPS={}, scrollSpeed={}, dualScreen={}, "
               "fastOledPacking={}, smoothHorizontalScroll={}").format(
            config["transport"]["modes"], config["targetFPS"], config["scrollSpeed"],
            config["dualScreen"], config["fastOledPacking"], config["smoothHorizontalScroll"]
        ))
        if config['headless']:
            print('Headless mode, running main loop without serial comms')
            serial = noop()
        else:
            import RPi.GPIO as GPIO
            GPIO.setwarnings(False)
            serial = spi(port=0)

        device = deduplicate_display(display_driver(serial, mode="1", rotate=config['screenRotation']),
                                     timing=timing)

        if config['dualScreen']:
            serial1 = noop() if config['headless'] else spi(port=1, gpio_DC=5, gpio_RST=6)
            device1 = deduplicate_display(display_driver(serial1, mode="1", rotate=config['screenRotation']))
        font = makeFont("Dot Matrix Regular.ttf", 10)
        fontBold = makeFont("Dot Matrix Bold.ttf", 10)
        fontBoldTall = makeFont("Dot Matrix Bold Tall.ttf", 10)
        fontBoldLarge = makeFont("Dot Matrix Bold.ttf", 20)

        widgetWidth = 256
        widgetHeight = 64

        regulator = framerate_regulator(config['targetFPS'])
        transportModes = parse_modes(
            config["transport"]["modes"],
            config["adsb"]["enabled"],
            config["planeAlert"]["enabled"],
        )
        modeState = build_mode_state(transportModes, time.monotonic())
        refreshExecutor = ThreadPoolExecutor(max_workers=4)
        routeExecutor = ThreadPoolExecutor(max_workers=1)
        route_cache = RouteCache(routeExecutor, timing=timing_enabled)
        adsb_http = requests.Session()
        alert_history = PlaneAlertHistoryCache()
        displayCaches: dict[str, AsyncRefreshCache[Any]] = {
            "train": AsyncRefreshCache(
                lambda: loadData(config["api"], config["journey"], config),
                float(config["refreshTime"]),
                refreshExecutor,
                name="train",
                timing=timing_enabled,
            ),
        }
        if config["adsb"]["enabled"]:
            record_writer = AdsbRecordWriter(Path(config["adsb"]["recordsStorePath"]), timing_enabled)
            device.record_pause_until = 0.0
            if config["dualScreen"]:
                device1.record_pause_until = 0.0
            displayCaches["adsb"] = AsyncRefreshCache(
                lambda: loadAdsbData(config["adsb"], route_cache, adsb_http, timing_enabled, record_writer),
                float(config["adsb"]["refreshTime"]),
                refreshExecutor,
                name="adsb",
                timing=timing_enabled,
            )
            displayCaches["adsb-records"] = AsyncRefreshCache(
                lambda: loadAdsbRecordsData(config["adsb"]),
                float(config["adsb"]["refreshTime"]),
                refreshExecutor,
                name="adsb-records",
                timing=timing_enabled,
            )
        if config["planeAlert"]["enabled"]:
            displayCaches["plane-alert"] = AsyncRefreshCache(
                lambda: loadPlaneAlertData(config["planeAlert"], alert_history),
                float(config["planeAlert"]["refreshTime"]),
                refreshExecutor,
                name="plane-alert",
                timing=timing_enabled,
            )

        initial_refresh_modes = {
            modeState.active_mode,
            config["transport"]["fallbackMode"],
        }
        if "adsb-records" in initial_refresh_modes:
            initial_refresh_modes.add("adsb")
        for cache_mode in initial_refresh_modes:
            if cache_mode in displayCaches:
                displayCaches[cache_mode].refresh_if_due(time.monotonic(), force=True)

        def prepare_train_view(value):
            with log_operation_timing("train.prepare_view", timing_enabled):
                return value, draw_cached_train_signage(
                    device, device1 if config["dualScreen"] else None,
                    widgetWidth, widgetHeight, value, clear_on_build=False,
                )

        prepared_train = None
        if (config['debug'] > 1):
            # render screen and sleep for specified seconds
            virtual = drawDebugScreen(device, width=widgetWidth, height=widgetHeight)
            virtual.refresh()
            if config['dualScreen']:
                virtual1 = drawDebugScreen(device1, width=widgetWidth, height=widgetHeight, screen="2")
                virtual1.refresh()
            time.sleep(config['debug'])
        else:
            # display NRE attribution while data loads
            virtual = drawStartup(device, width=widgetWidth, height=widgetHeight)
            virtual.refresh()
            if config['dualScreen']:
                virtual1 = drawStartup(device1, width=widgetWidth, height=widgetHeight)
                virtual1.refresh()
            if config['headless'] is not True:
                splash_until = time.monotonic() + 5
                if record_writer is not None:
                    record_writer.set_pause(splash_until)
                if modeState.active_mode == "train" and not config["debug"]:
                    while (now := time.monotonic()) < splash_until:
                        train_data = displayCaches["train"].snapshot(now).display_value
                        if train_data is not None and train_data is not False:
                            prepared_train = prepare_train_view(train_data)
                            break
                        time.sleep(min(0.1, splash_until - now))
                time.sleep(max(0.0, splash_until - time.monotonic()))
                if record_writer is not None:
                    record_writer.set_pause(0.0)

        timeAtStart = 0
        timeNow = time.monotonic()
        frame_rate = ActiveFrameRate(config['fpsTime'])
        lastCacheRefreshCheck = 0.0
        prefetchedForModeSwitch: str | None = None
        activeScrollCompletion: ScrollCompletion | None = None
        syncedEntryIndex = 0
        transition_state: TransitionState | None = None
        cycle_snapshot = None
        last_rendered_value = None
        train_clock = TrainPageClock(mode_entry_interval_s("train", config))
        screen_is_blank = False

        blankHours = []
        if config['hoursPattern'].match(config['screenBlankHours']):
            blankHours = [int(x) for x in config['screenBlankHours'].split('-')]

        while (max_frames is None or frames < max_frames) and (should_stop is None or not should_stop()):
            frames += 1
            with regulator:
                if len(blankHours) == 2 and isRun(*blankHours, check_time=datetime.now(config["timeZone"]).time()):
                    if not screen_is_blank:
                        frame_rate.reset()
                        if timing is not None:
                            timing.frame(None, time.monotonic())
                            timing.reset_scroll()
                        device.clear()
                        if config['dualScreen']:
                            device1.clear()
                        if record_writer is not None:
                            record_writer.set_pause(float("inf"))
                        screen_is_blank = True
                    time.sleep(10)
                else:
                    if screen_is_blank:
                        screen_is_blank = False
                        timeAtStart = 0
                        if record_writer is not None:
                            record_writer.set_pause(0.0)
                    previousMode = modeState.active_mode
                    now_monotonic = time.monotonic()
                    recent_fps = frame_rate.sample(now_monotonic)
                    if recent_fps is not None:
                        print(f'Effective FPS (recent active interval): {recent_fps:.2f}')
                    if timing is not None:
                        timing.frame(previousMode, now_monotonic)
                    active_snapshot = None
                    if modeState.active_mode in displayCaches:
                        active_snapshot = displayCaches[modeState.active_mode].snapshot(
                            now_monotonic,
                        ).display_value
                    if transition_state is not None:
                        target_snapshot = displayCaches[
                            transition_state.target_mode
                        ].snapshot(now_monotonic)
                        train_data = target_snapshot.display_value
                        if (
                            transition_state.target_mode == "train" and transition_state.visible_since is not None
                            and not config["debug"] and train_data is not None and train_data is not False
                            and (prepared_train is None or prepared_train[0] is not train_data)
                        ):
                            prepared_train = prepare_train_view(train_data)
                        if transition_is_complete(
                            transition_state,
                            now_monotonic,
                            float(
                                config["transport"]["transitionDurationSeconds"]
                            ),
                            target_snapshot.is_refreshing and target_snapshot.value is None,
                        ):
                            transition_state = None
                            modeState.last_switch = now_monotonic
                            timeAtStart = 0
                            active_snapshot = target_snapshot.display_value

                    run_count = config["transport"].get("modeCycleCount")
                    if transition_state is None and run_count is not None:
                        if active_snapshot is False and cycle_snapshot is not None:
                            cycle_snapshot = None
                            activeScrollCompletion = None
                            timeAtStart = 0
                        if cycle_snapshot is None and active_snapshot is not None and active_snapshot is not False:
                            cycle_snapshot = active_snapshot
                            train_clock = TrainPageClock(mode_entry_interval_s("train", config))
                            syncedEntryIndex = 0
                            timeAtStart = 0
                        if cycle_snapshot is not None:
                            active_snapshot = cycle_snapshot

                    scrollCompletedThisFrame = False
                    if (
                        modeState.active_mode in SCROLL_SYNCED_MODES
                        and activeScrollCompletion is not None
                        and activeScrollCompletion.entry_complete
                    ):
                        syncedEntryIndex += 1
                        activeScrollCompletion = None
                        scrollCompletedThisFrame = True
                    can_switch_mode = transition_state is None and not (
                        modeState.active_mode in SCROLL_SYNCED_MODES
                        and activeScrollCompletion is not None
                        and not activeScrollCompletion.entry_complete
                    )
                    if can_switch_mode and run_count is not None:
                        active_mode = modeState.active_mode
                        entry_count = mode_entry_count(active_mode, active_snapshot, config)
                        if active_mode == "train":
                            completed_entries = train_clock.completed_pages
                        elif isinstance(active_snapshot, list) and active_snapshot:
                            completed_entries = syncedEntryIndex
                        else:
                            # Empty/unavailable modes have no scrolling renderer.
                            completed_entries = int(
                                max(0, now_monotonic - modeState.last_switch)
                                / mode_entry_interval_s(active_mode, config, active_snapshot)
                            )
                        if cycle_finished(active_mode, completed_entries, entry_count, run_count):
                            if len(transportModes) > 1:
                                modeState.active_mode = next_transport_mode(transportModes, active_mode)
                            modeState.last_switch = now_monotonic
                            cycle_snapshot = None
                            if len(transportModes) == 1 and active_mode in displayCaches:
                                active_snapshot = displayCaches[active_mode].snapshot(now_monotonic).display_value
                                if active_snapshot is not False:
                                    cycle_snapshot = active_snapshot
                            syncedEntryIndex = 0
                            train_clock = TrainPageClock(mode_entry_interval_s("train", config))
                            timeAtStart = 0
                            scrollCompletedThisFrame = True
                    elif can_switch_mode:
                        update_mode_state(
                            modeState,
                            transportModes,
                            now_monotonic,
                            float(config["transport"]["modeDurationSeconds"]),
                            mode_run_count=None,
                            entry_count=mode_entry_count(
                                modeState.active_mode,
                                active_snapshot,
                                config,
                            ),
                            entry_interval_s=mode_entry_interval_s(
                                modeState.active_mode,
                                config,
                                active_snapshot,
                            ),
                        )
                    if modeState.active_mode != previousMode:
                        if timing is not None:
                            timing.reset_scroll()
                        timeAtStart = 0
                        prefetchedForModeSwitch = None
                        activeScrollCompletion = None
                        syncedEntryIndex = 0
                        cycle_snapshot = None
                        prepared_train = None
                        last_rendered_value = None
                        train_clock = TrainPageClock(mode_entry_interval_s("train", config))
                        active_snapshot = None
                        if modeState.active_mode in displayCaches:
                            active_cache = displayCaches[modeState.active_mode]
                            active_cache.refresh_if_stale(now_monotonic, active_cache.refresh_interval_s)
                            active_snapshot = active_cache.snapshot(now_monotonic).display_value
                            transition_state = TransitionState(
                                target_mode=modeState.active_mode,
                                requested_at=now_monotonic,
                            )
                            virtual = drawTransitionScreen(
                                device,
                                widgetWidth,
                                widgetHeight,
                                modeState.active_mode,
                            )
                            if config['dualScreen']:
                                virtual1 = drawTransitionScreen(
                                    device1,
                                    widgetWidth,
                                    widgetHeight,
                                    modeState.active_mode,
                                )
                    refreshInterval = config["refreshTime"]
                    if modeState.active_mode in {"adsb", "adsb-records", "plane-alert"}:
                        refreshInterval = mode_entry_interval_s(
                            modeState.active_mode,
                            config,
                            active_snapshot,
                        )

                    if (
                        now_monotonic - lastCacheRefreshCheck
                        >= CACHE_REFRESH_CHECK_INTERVAL_S
                    ):
                        lastCacheRefreshCheck = now_monotonic
                        if modeState.active_mode in displayCaches:
                            displayCaches[modeState.active_mode].refresh_if_due(now_monotonic)
                        fallback_mode = config["transport"]["fallbackMode"]
                        if fallback_mode in displayCaches and active_snapshot is False:
                            displayCaches[fallback_mode].refresh_if_due(now_monotonic)

                        if len(transportModes) > 1 and prefetchedForModeSwitch != modeState.active_mode:
                            # A running cycle can keep showing an older snapshot after
                            # a refresh. Time the same snapshot the renderer uses.
                            active_limit = active_mode_limit_s(
                                modeState.active_mode,
                                active_snapshot,
                                config,
                            )
                            elapsed = now_monotonic - modeState.last_switch
                            if elapsed >= max(0.0, active_limit - PREFETCH_LEAD_TIME_S):
                                prefetch_modes_for_next_cycle(
                                    displayCaches, transportModes,
                                    modeState.active_mode, now_monotonic,
                                )
                                prefetchedForModeSwitch = modeState.active_mode

                    shouldRedraw = timeAtStart == 0 or active_snapshot is not last_rendered_value
                    if config["debug"] == True:
                        shouldRedraw = timeNow - timeAtStart >= refreshInterval
                    if modeState.active_mode in SCROLL_SYNCED_MODES:
                        if activeScrollCompletion is None:
                            shouldRedraw = (
                                scrollCompletedThisFrame
                                or timeAtStart == 0
                                or active_snapshot is not last_rendered_value
                                or timeNow - timeAtStart >= refreshInterval
                            )
                        else:
                            shouldRedraw = activeScrollCompletion.entry_complete
                    if transition_state is not None:
                        shouldRedraw = False

                    if shouldRedraw:
                        if timing is not None:
                            timing.reset_scroll()
                        if record_writer is not None:
                            record_writer.set_pause(0.0)
                            device.record_pause_until = 0.0
                            if config["dualScreen"]:
                                device1.record_pause_until = 0.0
                        if config["debug"] is True:
                            virtual = drawDebugScreen(device, widgetWidth, widgetHeight, showTime=True)
                            if config["dualScreen"]:
                                virtual1 = drawDebugScreen(device1, widgetWidth, widgetHeight, screen="2", showTime=True)
                        else:
                            if (modeState.active_mode == "train" and prepared_train is not None
                                    and prepared_train[0] is active_snapshot):
                                virtual, virtual1_candidate = prepared_train[1]
                                activeScrollCompletion = None
                            else:
                                fallback = displayCaches["train"].snapshot(now_monotonic).display_value
                                with log_operation_timing(f"{modeState.active_mode}.build_view", timing_enabled):
                                    view_snapshot = active_snapshot
                                    if (modeState.active_mode == "adsb" and active_snapshot
                                            and config["adsb"]["routeLookupEnabled"]):
                                        # The cycle holds the aircraft order while route lookups finish.
                                        view_snapshot = route_cache.apply(
                                            active_snapshot, config["adsb"], now=now_monotonic,
                                            request_missing=False,
                                        )
                                    virtual, virtual1_candidate, activeScrollCompletion = draw_cached_mode(
                                        device, device1 if config["dualScreen"] else None,
                                        widgetWidth, widgetHeight, modeState.active_mode,
                                        view_snapshot, syncedEntryIndex,
                                        now_monotonic - modeState.last_switch, fallback,
                                    )
                            prepared_train = None
                            if config["dualScreen"]:
                                virtual1 = virtual1_candidate
                        timeAtStart = time.monotonic()
                        last_rendered_value = active_snapshot

                    timeNow = time.monotonic()
                    render_frame_time = time.monotonic()
                    if transition_state is None:
                        train_loop_elapsed = train_clock.sample(render_frame_time)
                    virtual.refresh()
                    if config['dualScreen']:
                        virtual1.refresh()
                    if transition_state is not None:
                        mark_transition_visible(
                            transition_state,
                            time.monotonic(),
                        )
                    if record_writer is not None:
                        if transition_state is not None:
                            transition_pause = max(MINIMUM_INTERMISSION_DURATION_S,
                                                   config["transport"]["transitionDurationSeconds"])
                            record_writer.set_pause(transition_state.visible_since + transition_pause)
                        else:
                            pause_until = device.record_pause_until
                            if config["dualScreen"]:
                                pause_until = min(pause_until, device1.record_pause_until)
                            record_writer.set_pause(pause_until)

    except KeyboardInterrupt:
        pass
    except ValueError as err:
        if max_frames is not None:
            raise
        print(f"Error: {err}")
    finally:
        if "refreshExecutor" in locals():
            refreshExecutor.shutdown(wait=False, cancel_futures=True)
        if record_writer is not None:
            record_writer.close()
        if "routeExecutor" in locals():
            routeExecutor.shutdown(wait=False, cancel_futures=True)
    # except KeyError as err:
    #     print(f"Error: Please ensure the {err} environment variable is set")

if __name__ == "__main__":
    stop_requested = False

    def request_stop(_signum, _frame):
        global stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, request_stop)
    main(should_stop=lambda: stop_requested)


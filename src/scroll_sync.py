from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite

SCROLL_REQUIRED_CYCLES = 2
STATS_SCROLL_REQUIRED_CYCLES = 1
DEFAULT_SCROLL_SPEED = 50.0  # pixels per second
MIN_SCROLL_SPEED = 1.0
MAX_SCROLL_SPEED = 200.0
TRAIN_SCROLL_PAUSE_S = 0.4
DETAIL_SCROLL_PAUSE_S = 1.0
SCROLL_EXIT_PAUSE_S = 0.16


def aircraft_snapshot_limit(config: dict) -> int:
    """Keep enough entries to follow the last featured aircraft with a full lower list."""
    return int(config["displayCount"]) + (config.get("lowerRowCount") or 0)


def parse_scroll_speed(value: str | None) -> float:
    """Return a valid positive speed, or the default for malformed input."""
    try:
        speed = float(value) if value else DEFAULT_SCROLL_SPEED
    except ValueError:
        return DEFAULT_SCROLL_SPEED
    if not isfinite(speed):
        return DEFAULT_SCROLL_SPEED
    return max(MIN_SCROLL_SPEED, min(MAX_SCROLL_SPEED, speed))


@dataclass(frozen=True)
class ScrollGeometry:
    """The geometry and time-based pauses for one text scroll cycle."""

    width: int
    height: int
    speed: float
    initial_pause_s: float = DETAIL_SCROLL_PAUSE_S
    exit_pause_s: float = SCROLL_EXIT_PAUSE_S

    @property
    def duration_s(self) -> float:
        return (self.height + self.width) / self.speed + self.initial_pause_s + self.exit_pause_s

    def position(self, elapsed_s: float) -> tuple[int, int]:
        """Sample bitmap coordinates from elapsed time, not rendered frames."""
        elapsed = max(0.0, elapsed_s)
        rise_s = self.height / self.speed
        if elapsed < rise_s:
            return 0, max(0, self.height - int(elapsed * self.speed))
        slide_elapsed = max(0.0, elapsed - rise_s - self.initial_pause_s)
        return -min(self.width, int(slide_elapsed * self.speed)), 0


@dataclass
class ScrollMotion:
    """Render-driven cycle completion with optional horizontal frame pacing.

    Each new cycle starts when the preceding one has actually been rendered
    through its exit. A long render stall cannot count unseen cycles.
    """

    geometry: ScrollGeometry
    completion: ScrollCompletion | None = None
    started_at: float | None = None
    smooth_horizontal: bool = False
    _last_horizontal_sample: float | None = field(default=None, init=False)
    _horizontal_pixels: int = field(default=0, init=False)
    _pixel_credit: float = field(default=0.0, init=False)
    _exited_at: float | None = field(default=None, init=False)

    def reading_pause_until(self, now: float) -> float:
        """Return the deadline of the stationary pause before text slides."""
        if self.started_at is None or (self.completion is not None and self.completion.complete):
            return 0.0
        pause_start = self.started_at + self.geometry.height / self.geometry.speed
        pause_end = pause_start + self.geometry.initial_pause_s
        return pause_end if pause_start <= now < pause_end else 0.0

    def sample(self, now: float) -> tuple[int, int] | None:
        if self.completion is not None and self.completion.complete:
            return None
        if self.started_at is None:
            self.started_at = now
        elapsed = max(0.0, now - self.started_at)
        if self.smooth_horizontal:
            slide_start = (
                self.started_at + self.geometry.height / self.geometry.speed + self.geometry.initial_pause_s
            )
            if now >= slide_start:
                return self._sample_horizontal(now, slide_start)
            return self.geometry.position(elapsed)
        if elapsed >= self.geometry.duration_s:
            return self._finish_cycle(now)
        return self.geometry.position(elapsed)

    def _sample_horizontal(self, now: float, slide_start: float) -> tuple[int, int] | None:
        if self._exited_at is not None:
            if now >= self._exited_at + self.geometry.exit_pause_s:
                return self._finish_cycle(now)
            return -self.geometry.width, 0

        previous = self._last_horizontal_sample
        if previous is None:
            previous = slide_start
        self._last_horizontal_sample = max(previous, now)
        # Keep fractional progress at high frame rates and discard time lost to stalls.
        self._pixel_credit += min(1.0, (self._last_horizontal_sample - previous) * self.geometry.speed)
        if self._pixel_credit >= 1.0 and self._horizontal_pixels < self.geometry.width:
            self._pixel_credit -= 1.0
            self._horizontal_pixels += 1
        if self._horizontal_pixels == self.geometry.width:
            self._exited_at = now
        return -self._horizontal_pixels, 0

    def _finish_cycle(self, now: float) -> tuple[int, int] | None:
        if self.completion is not None:
            self.completion.mark_cycle_complete()
            if self.completion.complete:
                return None
        self.started_at = now
        self._last_horizontal_sample = None
        self._horizontal_pixels = 0
        self._pixel_credit = 0.0
        self._exited_at = None
        return self.geometry.position(0.0)


def departure_loop_frame(
    elapsed_s: float,
    departure_count: int,
    interval_s: float,
    block_height: int,
    speed: float,
) -> tuple[int, int, int]:
    """Return current/next pair indexes and a shared vertical pixel offset.

    All columns sample the same frame timestamp. Odd counts finish with a
    single departure rather than wrapping to an overlapping pair.
    """
    if departure_count <= 0:
        return 0, 0, 0
    page_count = (departure_count + 1) // 2
    slide_s = block_height / speed
    period_s = max(interval_s, slide_s)
    elapsed = max(0.0, elapsed_s)
    page_number, within = divmod(elapsed, period_s)
    if elapsed >= (page_number + 1) * period_s:
        # A clock advancing by a fractional period can round onto this boundary.
        page_number += 1
        within = 0.0
    page = int(page_number) % page_count
    offset = int(max(0.0, within - (period_s - slide_s)) * speed)
    return page * 2, ((page + 1) % page_count) * 2, min(block_height, offset)


@dataclass
class ScrollCompletion:
    """Tracks the detail scroll and any lower pages for one featured entry."""

    required_cycles: int = SCROLL_REQUIRED_CYCLES
    completed_cycles: int = 0
    complete: bool = False
    lower_rows_pending: bool = False

    @property
    def entry_complete(self) -> bool:
        return self.complete and not self.lower_rows_pending

    def __post_init__(self) -> None:
        """Normalize the required cycle count after initialization."""
        self.required_cycles = max(1, self.required_cycles)

    def mark_cycle_complete(self) -> None:
        """Record one fully exited scroll cycle."""
        if self.complete:
            return
        self.completed_cycles += 1
        self.complete = self.completed_cycles >= self.required_cycles


def mode_scroll_required_cycles(mode: str) -> int:
    """Return how many full scroll exits are required before advancing.

    Args:
        mode: Active transport mode name.

    Returns:
        One scroll cycle for ADS-B statistics, otherwise the default cycle
        count used by aircraft detail rows.
    """
    if mode == "adsb-records":
        return STATS_SCROLL_REQUIRED_CYCLES
    return SCROLL_REQUIRED_CYCLES


"""Small hardware-independent helpers shared by the display render loop."""
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic


class ModeMetadataCache:
    """Memoize one duration per mode and immutable refresh snapshot."""

    def __init__(self):
        self.entries = {}

    def get(self, mode, config, value, calculate):
        stored = self.entries.get(mode)
        if stored is not None and stored[0] is config and stored[1] is value:
            return stored[2]
        result = calculate(mode, config, value)
        self.entries[mode] = config, value, result
        return result


@dataclass
class TrainPageClock:
    """Advance a page only after a rendered interval, not missed wall time."""
    period: float
    started_at: float | None = None
    completed_pages: int = 0

    def sample(self, now: float) -> float:
        if self.started_at is None:
            self.started_at = now
        elapsed = max(0.0, now - self.started_at)
        if elapsed >= self.period:
            self.completed_pages += 1
            self.started_at = now
            elapsed = 0
        return self.completed_pages * self.period + elapsed


class ActiveFrameRate:
    """Measure recent render-loop FPS, excluding periods when the screen is blank."""

    def __init__(self, interval):
        self.interval = interval
        self.reset()

    def reset(self):
        self.started_at = None
        self.frames = 0

    def sample(self, now):
        if self.started_at is None:
            self.started_at = now
            return None
        self.frames += 1
        elapsed = now - self.started_at
        if elapsed < self.interval:
            return None
        fps = self.frames / elapsed
        self.started_at = now
        self.frames = 0
        return fps


def cycle_finished(mode: str, pages: int, entry_count: int, run_count: int) -> bool:
    return pages >= max(1, entry_count) * max(1, run_count) * (2 if mode == "train" else 1)


@contextmanager
def log_operation_timing(operation, enabled):
    if not enabled:
        yield
        return

    started = monotonic()
    try:
        yield
    finally:
        duration_ms = (monotonic() - started) * 1000
        print(f"[timing] {operation} t={started:.3f} duration_ms={duration_ms:.1f}", flush=True)


class DisplayTiming:
    """Report render stalls and transfer gaps during continuous horizontal motion."""

    def __init__(self, target_fps, scroll_speed):
        frame_period = 1 / (target_fps or 30)
        self.frame_gap_limit = max(0.050, 1.75 * frame_period)
        self.output_gap_limit = max(self.frame_gap_limit, 1.75 / scroll_speed)
        self.mode = None
        self.last_frame = None
        self.last_report = {}
        self.reset_scroll()

    def frame(self, mode, now):
        if mode is not None and mode == self.mode and self.last_frame is not None:
            gap = now - self.last_frame
            if gap >= self.frame_gap_limit:
                self._report("render gap", now, gap_ms=gap * 1000)
        self.mode = mode
        self.last_frame = now

    def reset_scroll(self):
        self.scroll = None
        self.last_scroll = None
        self.last_output = None

    def scroll_sample(self, motion, position):
        # Ignore the rise, reading pause and exit pause in the gap measurements.
        self.scroll = motion if position and -motion.geometry.width < position[0] < 0 else None

    def transferred(self, started, finished):
        transfer = finished - started
        if self.mode is not None:
            if self.scroll is not None and self.scroll is self.last_scroll:
                gap = finished - self.last_output
                if gap >= self.output_gap_limit:
                    self._report("OLED scroll gap", finished, gap_ms=gap * 1000,
                                 output_ms=transfer * 1000)
            if transfer >= self.frame_gap_limit:
                self._report("slow OLED output", finished, output_ms=transfer * 1000)
        self.last_output = finished
        self.last_scroll = self.scroll

    def _report(self, event, now, **measurements):
        if now - self.last_report.get(event, float("-inf")) < 1:
            return
        self.last_report[event] = now
        details = " ".join(f"{name}={value:.1f}" for name, value in measurements.items())
        print(f"[timing] {event} mode={self.mode} t={now:.3f} {details}", flush=True)


def deduplicate_display(device, resend_after_s: float = 10, clock=monotonic, *, timing=None):
    """Skip redundant SPI transfers, periodically sending a full frame anyway."""
    original_display = device.display
    previous = None
    last_sent = float("-inf")

    def display(image):
        nonlocal previous, last_sent
        key = (image.mode, image.size, image.tobytes())
        now = clock()
        if key != previous or now - last_sent >= resend_after_s:
            original_display(image)
            if timing is not None:
                timing.transferred(now, clock())
            previous, last_sent = key, now

    device.display = display
    if timing is not None:
        device.scroll_timing = timing
    return device

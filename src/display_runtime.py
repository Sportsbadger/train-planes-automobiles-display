"""Small hardware-independent helpers shared by the display render loop."""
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


def cycle_finished(mode: str, pages: int, entry_count: int, run_count: int) -> bool:
    return pages >= max(1, entry_count) * max(1, run_count) * (2 if mode == "train" else 1)


def deduplicate_display(device, resend_after_s: float = 10, clock=monotonic):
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
            previous, last_sent = key, now

    device.display = display
    return device

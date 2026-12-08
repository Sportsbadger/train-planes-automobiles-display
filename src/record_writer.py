"""Save ADS-B observations off the render thread, preferably in a pause."""

from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Condition
from time import monotonic, time

from adsb_records import AdsbRecordStoreError, update_adsb_record_store
from display_runtime import log_operation_timing


def save_aircraft_records(path, aircraft, observed_at, timing):
    try:
        with log_operation_timing("adsb.sqlite_write", timing):
            update_adsb_record_store(path, aircraft, now=observed_at, build_boards=False)
    except AdsbRecordStoreError as err:
        print(f"Warning: Failed to update ADS-B records ({type(err).__name__})")


class AdsbRecordWriter:
    """Serialise writes without delaying ADS-B publication during normal operation."""

    MIN_PAUSE_S = 0.4
    MAX_DEFERRAL_S = 2.0
    MAX_PENDING = 4

    def __init__(self, path, timing=False):
        self.path = path
        self.timing = timing
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="adsb-records")
        self._slots = BoundedSemaphore(self.MAX_PENDING)
        self._condition = Condition()
        self._pause_until = 0.0
        self._closed = False

    def set_pause(self, until):
        """Publish the end of a known static interval from the render thread."""
        if until == self._pause_until:
            return
        with self._condition:
            self._pause_until = until
            self._condition.notify()

    def submit(self, aircraft):
        observed_at = time()
        deadline = monotonic() + self.MAX_DEFERRAL_S
        # Apply backpressure to the data worker if storage cannot keep up.
        # Never block the renderer or silently discard a captured batch.
        self._slots.acquire()
        try:
            with self._condition:
                if not self._closed:
                    self._executor.submit(self._write, tuple(aircraft), observed_at, deadline)
                    return
        except BaseException:
            self._slots.release()
            raise
        self._slots.release()
        # A refresh already in progress can finish after the renderer exits.
        save_aircraft_records(self.path, aircraft, observed_at, self.timing)

    def _write(self, aircraft, observed_at, deadline):
        try:
            with self._condition:
                now = monotonic()
                while not self._closed and now < deadline and self._pause_until - now < self.MIN_PAUSE_S:
                    self._condition.wait(deadline - now)
                    now = monotonic()
                in_pause = self._pause_until - now >= self.MIN_PAUSE_S
            if self.timing:
                reason = "pause" if in_pause else "shutdown" if self._closed else "deadline"
                print(f"[timing] adsb.write_schedule t={now:.3f} reason={reason}", flush=True)
            save_aircraft_records(self.path, aircraft, observed_at, self.timing)
        finally:
            self._slots.release()

    def close(self):
        """Release deferrals and drain submitted work on normal shutdown."""
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        self._executor.shutdown(wait=True)

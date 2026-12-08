from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from threading import Lock
from typing import Callable, Generic, TypeVar

from display_runtime import log_operation_timing

T = TypeVar("T")


@dataclass(frozen=True)
class CacheSnapshot(Generic[T]):
    """Current cache state returned to the display loop."""

    value: T | None
    is_refreshing: bool
    last_success_monotonic: float | None
    last_error: Exception | None
    expired: bool = False

    @property
    def display_value(self):
        """Distinguish an unavailable source from a first load."""
        if self.value is None and (self.last_error is not None or self.expired):
            return False
        return self.value


class AsyncRefreshCache(Generic[T]):
    """Refresh display data in a background thread and serve the last result.

    The display loop must stay fast enough to keep OLED animations smooth. This
    cache lets network loaders run off the render path while the UI keeps using
    the latest completed result.
    """

    def __init__(
        self,
        loader: Callable[[], T],
        refresh_interval_s: float,
        executor: ThreadPoolExecutor,
        *,
        name: str = "source",
        timing: bool = False,
    ) -> None:
        """Create an async refresh cache.

        Args:
            loader: Callable that fetches and parses one data source.
            refresh_interval_s: Minimum seconds between refresh attempts.
            executor: Shared executor for background network work.
            name: Source name used in log messages.
            timing: Log time spent inside the refresh worker.
        """
        if refresh_interval_s <= 0:
            raise ValueError("refresh_interval_s must be greater than zero")

        def timed_load():
            with log_operation_timing(f"{name}.refresh", True):
                return loader()

        self._loader = timed_load if timing else loader
        self._refresh_interval_s = refresh_interval_s
        self._executor = executor
        self._name = name
        self._lock = Lock()
        self._future: Future[T] | None = None
        self._value: T | None = None
        self._last_attempt_monotonic: float | None = None
        self._last_success_monotonic: float | None = None
        self._last_error: Exception | None = None
        self._failures = 0

    @property
    def refresh_interval_s(self) -> float:
        """Return the configured minimum interval between refresh attempts."""
        return self._refresh_interval_s

    def refresh_if_due(self, now: float, *, force: bool = False) -> None:
        """Start a background refresh if no refresh is active and one is due.

        Args:
            now: Current monotonic timestamp.
            force: Start immediately regardless of the refresh interval.
        """
        with self._lock:
            self._collect_completed_locked(now)
            if self._future is not None:
                return
            if not force and not self._is_due_locked(now):
                return
            self._last_attempt_monotonic = now
            self._future = self._executor.submit(self._loader)

    def snapshot(self, now: float) -> CacheSnapshot[T]:
        """Return the latest completed value and refresh status.

        Args:
            now: Current monotonic timestamp.
        """
        with self._lock:
            self._collect_completed_locked(now)
            expired = (
                self._last_success_monotonic is not None
                and now - self._last_success_monotonic >= self._refresh_interval_s * 3
            )
            return CacheSnapshot(
                value=None if expired else self._value,
                is_refreshing=self._future is not None,
                last_success_monotonic=self._last_success_monotonic,
                last_error=self._last_error,
                expired=expired,
            )

    def refresh_if_stale(self, now: float, maximum_age_s: float) -> None:
        """Refresh when no usable value exists or its age exceeds a limit.

        Args:
            now: Current monotonic timestamp.
            maximum_age_s: Maximum acceptable age of the current value.
        """
        if maximum_age_s < 0:
            raise ValueError("maximum_age_s must not be negative")

        with self._lock:
            self._collect_completed_locked(now)
            if self._future is not None:
                return
            is_stale = (
                self._value is None
                or self._last_success_monotonic is None
                or now - self._last_success_monotonic >= maximum_age_s
            )
            if not is_stale:
                return
            if self._last_error is not None and not self._is_due_locked(now):
                return
            self._last_attempt_monotonic = now
            self._future = self._executor.submit(self._loader)

    def _is_due_locked(self, now: float) -> bool:
        if self._last_attempt_monotonic is None:
            return True
        delay = self._refresh_interval_s * min(4, 2 ** max(0, self._failures - 1))
        reference = self._last_attempt_monotonic
        if self._last_error is None and self._last_success_monotonic is not None:
            reference = max(reference, self._last_success_monotonic)
        return now - reference >= delay

    def _collect_completed_locked(self, now: float) -> None:
        if self._future is None or not self._future.done():
            return

        future = self._future
        self._future = None
        try:
            result = future.result()
            if result is False or result is None:
                raise ValueError("Source returned an unavailable result")
            if self._value != result:
                self._value = result
            self._last_success_monotonic = now
            self._last_error = None
            self._failures = 0
        except Exception as err:
            self._last_error = err
            self._failures = min(3, self._failures + 1)
            print(f"Warning: {self._name} refresh failed ({type(err).__name__}); attempt {self._failures}")

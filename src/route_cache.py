"""Optional route enrichment that never waits for the external service."""
from concurrent.futures import Executor, Future
from dataclasses import replace
from threading import Lock
from time import monotonic
import requests

from adsb import fetch_route_lookup_json, parse_route_lookup
from display_runtime import log_operation_timing


class RouteCache:
    def __init__(self, executor: Executor, ttl_s: float = 300, max_entries: int = 256, *, timing=False):
        self.executor = executor
        self.ttl_s = ttl_s
        self.max_entries = max_entries
        self.entries = {}
        self.future: Future | None = None
        self.lock = Lock()
        self.http = requests.Session()
        self.timing = timing

    def apply(self, aircraft, config, now=None):
        now = monotonic() if now is None else now
        with self.lock:
            if self.future is not None and self.future.done():
                try:
                    requested, routes = self.future.result()
                    for key, callsign in requested:
                        self.entries[key] = (now, routes.get(callsign))
                except Exception as err:
                    print(f"Warning: route lookup failed ({type(err).__name__})")
                self.future = None
            self.entries = {
                key: entry for key, entry in self.entries.items()
                if now - entry[0] < (self.ttl_s if entry[1] else min(60, self.ttl_s))
            }
            missing = []
            result = []
            for item in aircraft:
                callsign = "".join(item.flight.upper().split())
                key = (config["routeApiUrl"], config["routeDisplay"], item.hex, callsign)
                entry = self.entries.get(key)
                if callsign and entry is None:
                    missing.append((key, callsign, item))
                route = entry[1] if entry else None
                result.append(replace(item, origin=route.origin, destination=route.destination) if route else item)
            if missing and self.future is None:
                self.future = self.executor.submit(self._lookup, missing, config.copy())
            while len(self.entries) > self.max_entries:
                self.entries.pop(next(iter(self.entries)))
            return result

    def _lookup(self, missing, config):
        with log_operation_timing("adsb.route_lookup", self.timing):
            payload = fetch_route_lookup_json(
                config["routeApiUrl"], [item for _, _, item in missing],
                float(config["routeFetchTimeout"]), config["userAgent"],
                http=self.http,
            )
            return [(key, callsign) for key, callsign, _ in missing], parse_route_lookup(
                payload, config["routeDisplay"]
            )

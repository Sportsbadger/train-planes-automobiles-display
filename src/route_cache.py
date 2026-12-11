"""Optional route enrichment that never waits for the external service."""
from concurrent.futures import Executor, Future
from dataclasses import replace
import re
from threading import Lock
from time import monotonic
import requests

from adsb import AdsbRouteDataError, fetch_route_lookup_json, parse_route_lookup
from display_runtime import log_operation_timing

STANDING_ROUTES_URL = "https://vrs-standing-data.adsb.lol/routes"
STANDING_ROUTE_CALLSIGN = re.compile(r"[A-Z0-9]{3,8}")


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

    def apply(self, aircraft, config, now=None, *, request_missing=True):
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
                if request_missing and callsign and entry is None:
                    missing.append((key, callsign, item))
                route = entry[1] if entry else None
                result.append(replace(item, origin=route.origin, destination=route.destination) if route else item)
            if missing and self.future is None:
                self.future = self.executor.submit(self._lookup, missing, config.copy())
            while len(self.entries) > self.max_entries:
                self.entries.pop(next(iter(self.entries)))
            return result

    def _lookup(self, missing, config):
        timeout = float(config["routeFetchTimeout"])
        display = config["routeDisplay"]
        user_agent = config["userAgent"]
        with log_operation_timing("adsb.route_lookup", self.timing):
            try:
                payload = fetch_route_lookup_json(
                    config["routeApiUrl"], [item for _, _, item in missing],
                    timeout, user_agent, http=self.http,
                )
                routes = parse_route_lookup(payload, display)
            except (AdsbRouteDataError, requests.RequestException) as err:
                print(f"Warning: ADS-B primary route lookup failed ({type(err).__name__})", flush=True)
                routes = {}

            primary_count = len(routes)
            completed = set(routes)
            deadline = monotonic() + timeout
            for callsign in dict.fromkeys(callsign for _, callsign, _ in missing):
                if callsign in completed:
                    continue
                if not STANDING_ROUTE_CALLSIGN.fullmatch(callsign):
                    completed.add(callsign)
                    continue
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                completed.add(callsign)
                route = self._lookup_standing_route(callsign, display, user_agent, remaining)
                if route is not None:
                    routes[callsign] = route

            if self.timing:
                print(f"[routes] primary={primary_count} standing={len(routes) - primary_count}", flush=True)
            return [(key, callsign) for key, callsign, _ in missing if callsign in completed], routes

    def _lookup_standing_route(self, callsign, display, user_agent, timeout):
        try:
            response = self.http.get(
                f"{STANDING_ROUTES_URL}/{callsign[:2]}/{callsign}.json",
                headers={"Accept": "application/json", "User-Agent": user_agent},
                timeout=timeout,
            )
            if response.status_code == 404:
                return None
            response.raise_for_status()
            return parse_route_lookup([response.json()], display).get(callsign)
        except (ValueError, requests.RequestException):
            return None

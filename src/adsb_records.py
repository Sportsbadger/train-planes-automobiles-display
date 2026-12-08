from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Iterable, Literal, Mapping, Sequence

from adsb import AdsbAircraft, format_altitude, format_speed

RecordWindow = Literal["day", "week", "forever"]
MetricDirection = Literal["max", "min"]

DAY_SECONDS = 24 * 60 * 60
WEEK_SECONDS = 7 * DAY_SECONDS
CURRENT_STORE_VERSION = 1
DEFAULT_RECORD_WINDOWS: tuple[RecordWindow, ...] = ("day", "week", "forever")


@dataclass(frozen=True)
class AdsbRecordObservation:
    """Single ADS-B observation persisted for rolling record windows."""

    timestamp: float
    hex: str
    label: str
    aircraft_type: str
    altitude_ft: int | None
    speed_kt: int | None
    distance_nm: float
    vertical_rate_fpm: int | None


@dataclass(frozen=True)
class AdsbMetricRecord:
    """Best aircraft observation for one record metric."""

    metric: str
    label: str
    value: float
    unit: str
    aircraft_label: str
    aircraft_type: str
    timestamp: float
    aircraft_hex: str = ""


@dataclass(frozen=True)
class AdsbRecordBoard:
    """Display-ready ADS-B records for one time window."""

    window: RecordWindow
    title: str
    observation_count: int
    records: list[AdsbMetricRecord]


@dataclass(frozen=True)
class AdsbRecordTrimResult:
    """Summary of an ADS-B record store trim operation."""

    observations_before: int
    observations_after: int
    forever_before: int
    forever_after: int


@dataclass(frozen=True)
class MetricDefinition:
    """Defines how to evaluate one aircraft record metric."""

    key: str
    label: str
    field: str
    direction: MetricDirection
    unit: str
    minimum_value: float | None = None
    maximum_value: float | None = None


METRIC_DEFINITIONS: tuple[MetricDefinition, ...] = (
    MetricDefinition("highest", "Highest", "altitude_ft", "max", "ft"),
    MetricDefinition("lowest", "Lowest", "altitude_ft", "min", "ft"),
    MetricDefinition("fastest", "Fastest", "speed_kt", "max", "kt"),
    MetricDefinition("slowest", "Slowest", "speed_kt", "min", "kt"),
    MetricDefinition("furthest", "Furthest", "distance_nm", "max", "nm"),
    MetricDefinition("nearest", "Nearest", "distance_nm", "min", "nm"),
    MetricDefinition(
        "climb",
        "Climb",
        "vertical_rate_fpm",
        "max",
        "fpm",
        minimum_value=1,
    ),
    MetricDefinition(
        "descent",
        "Descent",
        "vertical_rate_fpm",
        "min",
        "fpm",
        maximum_value=-1,
    ),
)

WINDOW_TITLES: dict[RecordWindow, str] = {
    "day": "Last 24 Hours",
    "week": "Last 7 Days",
    "forever": "All Time",
}

WINDOW_ALIASES: dict[str, RecordWindow] = {
    "24h": "day",
    "24hr": "day",
    "24hrs": "day",
    "24hour": "day",
    "24hours": "day",
    "day": "day",
    "daily": "day",
    "last24h": "day",
    "last24hr": "day",
    "last24hours": "day",
    "7d": "week",
    "7day": "week",
    "7days": "week",
    "week": "week",
    "weekly": "week",
    "last7d": "week",
    "last7days": "week",
    "all": "forever",
    "alltime": "forever",
    "forever": "forever",
}




def normalize_record_windows(
    raw_windows: str | Iterable[str] | None,
) -> list[RecordWindow]:
    """Normalize configured ADS-B record windows for display.

    Args:
        raw_windows: Comma-separated string or iterable of window names.

    Returns:
        Ordered, de-duplicated record windows. Invalid values are ignored, and
        all windows are returned when no valid value is configured.
    """
    if raw_windows is None:
        return list(DEFAULT_RECORD_WINDOWS)

    if isinstance(raw_windows, str):
        raw_values = raw_windows.split(",")
    else:
        raw_values = raw_windows

    windows: list[RecordWindow] = []
    for raw_value in raw_values:
        normalized = _normalize_window_token(str(raw_value))
        if normalized is None or normalized in windows:
            continue
        windows.append(normalized)

    if windows:
        return windows
    return list(DEFAULT_RECORD_WINDOWS)


def filter_record_boards(
    boards: Sequence[AdsbRecordBoard],
    windows: Sequence[RecordWindow],
) -> list[AdsbRecordBoard]:
    """Filter record boards to configured display windows."""
    allowed = set(windows)
    return [board for board in boards if board.window in allowed]


class AdsbRecordStoreError(ValueError):
    """Raised when ADS-B record storage cannot be read or written."""


def _database_path(store_path: Path) -> Path:
    """Keep legacy JSON as a migration backup; never overwrite it."""
    return store_path if store_path.suffix in {".db", ".sqlite3"} else store_path.with_suffix(".sqlite3")


@contextmanager
def _record_database(store_path: Path):
    db_path = _database_path(store_path)
    db = None
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(db_path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=15000")
        # A transaction serializes migration and subsequent writers.
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            timestamp REAL NOT NULL, hex TEXT NOT NULL, label TEXT NOT NULL,
            aircraft_type TEXT NOT NULL, altitude_ft INTEGER, speed_kt INTEGER,
            distance_nm REAL, vertical_rate_fpm INTEGER)""")
        db.execute("CREATE INDEX IF NOT EXISTS observation_time ON observations(timestamp)")
        db.execute("CREATE TABLE IF NOT EXISTS forever (metric TEXT PRIMARY KEY, record TEXT NOT NULL)")
        schema = db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()
        if schema is None:
            if store_path != db_path and store_path.exists():
                legacy = _load_store(store_path)
                _insert_observations(db, _read_observations(legacy))
                _save_forever(db, _read_forever_records(legacy))
            db.execute("INSERT INTO metadata VALUES ('schema', '1')")
        elif schema["value"] != "1":
            raise AdsbRecordStoreError("Unsupported ADS-B records database schema")
        db.commit()
        yield db
        db.commit()
    except (OSError, sqlite3.Error) as err:
        if db is not None:
            db.rollback()
        raise AdsbRecordStoreError(f"ADS-B record database could not be accessed: {db_path}") from err
    finally:
        if db is not None:
            db.close()


def _insert_observations(db, observations):
    db.executemany(
        """INSERT INTO observations(timestamp, hex, label, aircraft_type, altitude_ft,
           speed_kt, distance_nm, vertical_rate_fpm) VALUES
           (:timestamp, :hex, :label, :aircraft_type, :altitude_ft, :speed_kt,
            :distance_nm, :vertical_rate_fpm)""",
        (asdict(item) for item in observations),
    )


def _database_forever(db):
    result = {}
    for row in db.execute("SELECT metric, record FROM forever"):
        record = _parse_metric_record(json.loads(row["record"]))
        if record:
            result[row["metric"]] = record
    return result


def _save_forever(db, records):
    db.executemany("INSERT OR REPLACE INTO forever VALUES (?, ?)", (
        (key, json.dumps(asdict(record), separators=(",", ":")))
        for key, record in records.items()
    ))


def _database_boards(db, timestamp, windows=DEFAULT_RECORD_WINDOWS):
    boards = []
    week_count = None
    for window, duration in (("day", DAY_SECONDS), ("week", WEEK_SECONDS)):
        if window not in windows:
            continue
        cutoff = timestamp - duration
        count = db.execute("SELECT COUNT(*) FROM observations WHERE timestamp >= ?", (cutoff,)).fetchone()[0]
        if window == "week":
            week_count = count
        records = []
        for definition in METRIC_DEFINITIONS:
            # Column and order names are constants from METRIC_DEFINITIONS.
            field = definition.field
            clauses = ["timestamp >= ?", f"{field} IS NOT NULL"]
            params = [cutoff]
            if definition.minimum_value is not None:
                clauses.append(f"{field} >= ?")
                params.append(definition.minimum_value)
            if definition.maximum_value is not None:
                clauses.append(f"{field} <= ?")
                params.append(definition.maximum_value)
            direction = "DESC" if definition.direction == "max" else "ASC"
            row = db.execute(
                f"SELECT * FROM observations WHERE {' AND '.join(clauses)} "
                f"ORDER BY {field} {direction}, timestamp DESC, rowid ASC LIMIT 1",
                params,
            ).fetchone()
            if row is not None:
                record = _best_metric_record([AdsbRecordObservation(**dict(row))], definition)
                if record is not None:
                    records.append(record)
        boards.append(AdsbRecordBoard(window, WINDOW_TITLES[window], count, records))
    if "forever" in windows:
        if week_count is None:
            week_count = db.execute(
                "SELECT COUNT(*) FROM observations WHERE timestamp >= ?", (timestamp - WEEK_SECONDS,)
            ).fetchone()[0]
        boards.append(AdsbRecordBoard("forever", WINDOW_TITLES["forever"], week_count,
                                     _ordered_records(_database_forever(db))))
    return boards


def update_adsb_record_store(
    store_path: Path,
    aircraft: Iterable[AdsbAircraft],
    now: float | None = None,
    *,
    build_boards: bool = True,
) -> list[AdsbRecordBoard]:
    """Append only new observations and update all-time extrema transactionally."""
    timestamp = time.time() if now is None else now
    observations = [aircraft_to_observation(item, timestamp) for item in aircraft]
    with _record_database(store_path) as db:
        db.execute("BEGIN IMMEDIATE")
        _insert_observations(db, observations)
        db.execute("DELETE FROM observations WHERE timestamp < ?", (timestamp - WEEK_SECONDS,))
        previous = _database_forever(db)
        updated = merge_forever_records(previous, observations)
        _save_forever(db, {key: value for key, value in updated.items() if previous.get(key) != value})
        return _database_boards(db, timestamp) if build_boards else []


def load_adsb_record_boards(
    store_path: Path,
    now: float | None = None,
    *,
    windows: Sequence[RecordWindow] = DEFAULT_RECORD_WINDOWS,
) -> list[AdsbRecordBoard]:
    """Load only indexed rolling extrema and counts rather than the entire history."""
    timestamp = time.time() if now is None else now
    with _record_database(store_path) as db:
        db.execute("BEGIN")
        return _database_boards(db, timestamp, windows)


def backup_adsb_record_store(store_path: Path, destination: Path) -> None:
    """Create a consistent database backup without stopping the running display."""
    if destination.resolve() in {_database_path(store_path).resolve(), store_path.resolve()}:
        raise AdsbRecordStoreError("Backup destination must be different from the live database")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent, suffix=".sqlite3", delete=False) as tmp:
            temporary_path = Path(tmp.name)
        try:
            with _record_database(store_path) as db:
                with closing(sqlite3.connect(temporary_path)) as target:
                    db.backup(target)
                    if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise AdsbRecordStoreError("ADS-B records backup failed integrity check")
            temporary_path.replace(destination)
        finally:
            temporary_path.unlink(missing_ok=True)
    except (OSError, sqlite3.Error) as err:
        raise AdsbRecordStoreError("ADS-B records backup failed") from err


def trim_adsb_record_store(
    store_path: Path,
    *,
    hex_values: Iterable[str] = (),
    labels: Iterable[str] = (),
    forever_metrics: Iterable[str] = (),
    dry_run: bool = False,
) -> AdsbRecordTrimResult:
    """Trim records transactionally, preserving a backup before a real trim."""
    hex_keys = {_normalize_match_value(value) for value in hex_values}
    label_keys = {_normalize_match_value(value) for value in labels}
    metric_keys = {_normalize_match_value(value) for value in forever_metrics}
    def remove_forever(key, value):
        return (_normalize_match_value(key) in metric_keys
                or _normalize_match_value(value.aircraft_label) in label_keys
                or _normalize_match_value(value.aircraft_hex) in hex_keys)

    # Dry-running against an unmigrated JSON store must not create a database.
    if dry_run and not _database_path(store_path).exists():
        legacy = _load_store(store_path) if store_path != _database_path(store_path) else {}
        observations = _read_observations(legacy)
        forever = _read_forever_records(legacy)
        after = sum(not _matches_trim_criteria(
            _normalize_match_value(row.hex), _normalize_match_value(row.label), hex_keys, label_keys
        ) for row in observations)
        forever_after = sum(not remove_forever(key, value) for key, value in forever.items())
        return AdsbRecordTrimResult(len(observations), after, len(forever), forever_after)
    if not dry_run:
        backup_adsb_record_store(store_path, _database_path(store_path).with_suffix(".pretrim.sqlite3"))
    with _record_database(store_path) as db:
        db.execute("BEGIN IMMEDIATE")
        forever = _database_forever(db)
        observations_before = db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        removed = []
        for row in db.execute("SELECT rowid, hex, label FROM observations"):
            if _matches_trim_criteria(_normalize_match_value(row["hex"]), _normalize_match_value(row["label"]), hex_keys, label_keys):
                removed.append((row["rowid"],))
        forever_removed = [
            (key,) for key, value in forever.items()
            if remove_forever(key, value)
        ]
        if not dry_run:
            db.executemany("DELETE FROM observations WHERE rowid = ?", removed)
            db.executemany("DELETE FROM forever WHERE metric = ?", forever_removed)
        return AdsbRecordTrimResult(observations_before, observations_before - len(removed),
                                    len(forever), len(forever) - len(forever_removed))


def aircraft_to_observation(
    aircraft: AdsbAircraft,
    timestamp: float,
) -> AdsbRecordObservation:
    """Convert one parsed ADS-B aircraft item to a record observation."""
    return AdsbRecordObservation(
        timestamp=timestamp,
        hex=aircraft.hex,
        label=aircraft.display_name,
        aircraft_type=aircraft.aircraft_type,
        altitude_ft=aircraft.altitude_ft,
        speed_kt=aircraft.true_air_speed_kt or aircraft.ground_speed_kt,
        distance_nm=aircraft.distance_nm,
        vertical_rate_fpm=aircraft.vertical_rate_fpm,
    )


def prune_observations(
    observations: Iterable[AdsbRecordObservation],
    now: float,
) -> list[AdsbRecordObservation]:
    """Return observations needed for rolling windows, newest first."""
    cutoff = now - WEEK_SECONDS
    return sorted(
        (item for item in observations if item.timestamp >= cutoff),
        key=lambda item: item.timestamp,
        reverse=True,
    )


def merge_forever_records(
    existing: Mapping[str, AdsbMetricRecord],
    observations: Iterable[AdsbRecordObservation],
) -> dict[str, AdsbMetricRecord]:
    """Merge new observations into durable all-time metric records."""
    merged = dict(existing)
    for definition in METRIC_DEFINITIONS:
        candidate = _best_metric_record(observations, definition)
        if candidate is None:
            continue
        current = merged.get(definition.key)
        if current is None or _is_better(candidate.value, current.value, definition):
            merged[definition.key] = candidate
    return merged


def build_record_boards(
    observations: Iterable[AdsbRecordObservation],
    forever_records: Mapping[str, AdsbMetricRecord],
    now: float,
) -> list[AdsbRecordBoard]:
    """Build day, week, and forever display boards from stored observations."""
    observations_list = list(observations)
    return [
        _build_rolling_board("day", observations_list, now - DAY_SECONDS),
        _build_rolling_board("week", observations_list, now - WEEK_SECONDS),
        AdsbRecordBoard(
            window="forever",
            title=WINDOW_TITLES["forever"],
            observation_count=len(observations_list),
            records=_ordered_records(forever_records),
        ),
    ]


def record_board_page_count(
    board: AdsbRecordBoard,
    rows_per_page: int = 2,
) -> int:
    """Return display pages needed for one ADS-B record board.

    Args:
        board: Record board to paginate.
        rows_per_page: Maximum metric records shown on each page.

    Returns:
        At least one page for each board, even when still collecting records.
    """
    safe_rows = max(1, rows_per_page)
    if not board.records:
        return 1
    return max(1, (len(board.records) + safe_rows - 1) // safe_rows)


def record_mode_entry_count(
    boards: list[AdsbRecordBoard],
    rows_per_page: int = 2,
) -> int:
    """Return total display pages for all ADS-B record boards."""
    if not boards:
        return 1
    return sum(record_board_page_count(board, rows_per_page) for board in boards)


def select_record_display_page(
    boards: list[AdsbRecordBoard],
    now: float,
    interval_s: float,
    rows_per_page: int = 2,
    *,
    entry_index: int | None = None,
) -> tuple[AdsbRecordBoard | None, list[AdsbMetricRecord]]:
    """Select the active ADS-B record board and metric rows.

    Args:
        boards: Available day/week/forever record boards.
        now: Elapsed or monotonic seconds used for deterministic paging.
        interval_s: Seconds to keep each metric page active.
        rows_per_page: Maximum metric records shown in lower compact rows.
        entry_index: Completed-scroll page number when known. Avoids converting
            an exact index through floating-point elapsed time and back.

    Returns:
        Selected board and its visible metric rows. If no boards are available,
        returns ``(None, [])``.
    """
    if not boards:
        return None, []

    safe_interval = max(interval_s, 1.0)
    safe_rows = max(1, rows_per_page)
    page_index = (entry_index if entry_index is not None else int(now // safe_interval)) % record_mode_entry_count(
        boards,
        safe_rows,
    )

    for board in boards:
        board_pages = record_board_page_count(board, safe_rows)
        if page_index >= board_pages:
            page_index -= board_pages
            continue
        start = page_index * safe_rows
        return board, board.records[start:start + safe_rows]

    return boards[0], boards[0].records[:safe_rows]


def select_record_board_index(
    boards: list[AdsbRecordBoard],
    now: float,
    interval_s: float,
) -> int:
    """Select which ADS-B record board should be displayed."""
    board, _rows = select_record_display_page(boards, now, interval_s)
    if board is None:
        return 0
    return boards.index(board)


def build_record_summary_text(board: AdsbRecordBoard) -> str:
    """Build compact scrolling summary text for a record board."""
    if not board.records:
        return "No ADS-B records collected yet"
    return "  ".join(format_record_line(record) for record in board.records)


def format_record_line(record: AdsbMetricRecord) -> str:
    """Format one ADS-B metric record for display."""
    return f"{record.label} {format_record_value(record)} {record.aircraft_label}"


def format_record_value(record: AdsbMetricRecord) -> str:
    """Format a metric record value with display units."""
    if record.unit == "ft":
        return format_altitude(int(record.value))
    if record.unit == "kt":
        return format_speed(int(record.value))
    if record.unit == "nm":
        return f"{record.value:.1f}nm"
    if record.metric == "descent":
        return f"-{abs(int(record.value))}fpm"
    return f"{int(record.value)}fpm"


def _normalize_match_value(value: str) -> str:
    return value.strip().casefold()


def _matches_trim_criteria(
    hex_value: str,
    label: str,
    hex_values: set[str],
    labels: set[str],
) -> bool:
    if hex_value and hex_value in hex_values:
        return True
    if label and label in labels:
        return True
    return False


def _normalize_window_token(raw_value: str) -> RecordWindow | None:
    normalized = "".join(
        character
        for character in raw_value.strip().lower()
        if character.isalnum()
    )
    if not normalized:
        return None
    return WINDOW_ALIASES.get(normalized)


def _build_rolling_board(
    window: RecordWindow,
    observations: list[AdsbRecordObservation],
    cutoff: float,
) -> AdsbRecordBoard:
    window_observations = [item for item in observations if item.timestamp >= cutoff]
    records = [
        record
        for definition in METRIC_DEFINITIONS
        for record in [_best_metric_record(window_observations, definition)]
        if record is not None
    ]
    return AdsbRecordBoard(
        window=window,
        title=WINDOW_TITLES[window],
        observation_count=len(window_observations),
        records=records,
    )


def _ordered_records(
    records: Mapping[str, AdsbMetricRecord],
) -> list[AdsbMetricRecord]:
    return [
        records[definition.key]
        for definition in METRIC_DEFINITIONS
        if definition.key in records
    ]


def _best_metric_record(
    observations: Iterable[AdsbRecordObservation],
    definition: MetricDefinition,
) -> AdsbMetricRecord | None:
    best: AdsbRecordObservation | None = None
    best_value: float | None = None
    for observation in observations:
        raw_value = getattr(observation, definition.field)
        if raw_value is None:
            continue
        value = float(raw_value)
        if not _metric_value_allowed(value, definition):
            continue
        if best_value is None or _is_better(value, best_value, definition):
            best = observation
            best_value = value
    if best is None or best_value is None:
        return None
    return AdsbMetricRecord(
        metric=definition.key,
        label=definition.label,
        value=best_value,
        unit=definition.unit,
        aircraft_label=best.label,
        aircraft_type=best.aircraft_type,
        timestamp=best.timestamp,
        aircraft_hex=best.hex,
    )


def _metric_value_allowed(value: float, definition: MetricDefinition) -> bool:
    if definition.minimum_value is not None and value < definition.minimum_value:
        return False
    if definition.maximum_value is not None and value > definition.maximum_value:
        return False
    return True


def _is_better(
    candidate: float,
    current: float,
    definition: MetricDefinition,
) -> bool:
    if definition.direction == "max":
        return candidate > current
    return candidate < current


def _load_store(store_path: Path) -> dict[str, Any]:
    if not store_path.exists():
        return {"version": CURRENT_STORE_VERSION, "observations": [], "forever": {}}
    try:
        with store_path.open("r", encoding="utf-8") as file_handle:
            payload = json.load(file_handle)
    except json.JSONDecodeError as err:
        raise AdsbRecordStoreError(
            f"ADS-B records store is not valid JSON: {store_path}"
        ) from err
    except OSError as err:
        raise AdsbRecordStoreError(
            f"ADS-B records store could not be read: {store_path}"
        ) from err
    if not isinstance(payload, dict):
        raise AdsbRecordStoreError("ADS-B records store must be a JSON object")
    return payload


def _read_observations(store: Mapping[str, Any]) -> list[AdsbRecordObservation]:
    raw_observations = store.get("observations", [])
    if not isinstance(raw_observations, list):
        raise AdsbRecordStoreError("ADS-B records observations must be a list")
    observations = []
    for item in raw_observations:
        if not isinstance(item, Mapping):
            continue
        observation = _parse_observation(item)
        if observation is not None:
            observations.append(observation)
    return observations


def _read_forever_records(store: Mapping[str, Any]) -> dict[str, AdsbMetricRecord]:
    raw_records = store.get("forever", {})
    if not isinstance(raw_records, Mapping):
        raise AdsbRecordStoreError("ADS-B forever records must be an object")
    records = {}
    for key, value in raw_records.items():
        if not isinstance(key, str) or not isinstance(value, Mapping):
            continue
        record = _parse_metric_record(value)
        if record is not None:
            records[key] = record
    return records


def _parse_observation(item: Mapping[str, Any]) -> AdsbRecordObservation | None:
    timestamp = _optional_float(item.get("timestamp"))
    label = _clean_text(item.get("label"))
    hex_value = _clean_text(item.get("hex"))
    distance_nm = _optional_float(item.get("distance_nm"))
    if timestamp is None or not label or not hex_value or distance_nm is None:
        return None
    return AdsbRecordObservation(
        timestamp=timestamp,
        hex=hex_value,
        label=label,
        aircraft_type=_clean_text(item.get("aircraft_type")),
        altitude_ft=_optional_int(item.get("altitude_ft")),
        speed_kt=_optional_int(item.get("speed_kt")),
        distance_nm=distance_nm,
        vertical_rate_fpm=_optional_int(item.get("vertical_rate_fpm")),
    )


def _parse_metric_record(item: Mapping[str, Any]) -> AdsbMetricRecord | None:
    metric = _clean_text(item.get("metric"))
    label = _clean_text(item.get("label"))
    value = _optional_float(item.get("value"))
    unit = _clean_text(item.get("unit"))
    aircraft_label = _clean_text(item.get("aircraft_label"))
    timestamp = _optional_float(item.get("timestamp"))
    if not metric or not label or value is None or not unit or not aircraft_label:
        return None
    if timestamp is None:
        return None
    return AdsbMetricRecord(
        metric=metric,
        label=label,
        value=value,
        unit=unit,
        aircraft_label=aircraft_label,
        aircraft_type=_clean_text(item.get("aircraft_type")),
        timestamp=timestamp,
        aircraft_hex=_clean_text(item.get("aircraft_hex")),
    )


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


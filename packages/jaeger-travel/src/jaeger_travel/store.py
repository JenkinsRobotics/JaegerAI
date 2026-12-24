"""Embedded SQLite WAL trip/itinerary store with timezone validation and fail-closed booking guard."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Self
from zoneinfo import ZoneInfo

AUTO_BOOKING_ENABLED: bool = False

_VALID_TRIP_STATUSES = frozenset({"planned", "active", "completed", "cancelled"})
_VALID_SEGMENT_TYPES = frozenset({"flight", "lodging", "ground_transport", "activity"})


class AutoBookingForbiddenError(PermissionError):
    """Raised whenever autonomous booking or paid reservation execution is attempted."""


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _validate_timezone(tz_name: str) -> ZoneInfo:
    cleaned = tz_name.strip()
    if not cleaned:
        raise ValueError("Timezone name cannot be empty")
    return ZoneInfo(cleaned)


def _normalize_date(value: str | date) -> str:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, datetime):
        return value.date().isoformat()
    text = str(value).strip()
    date.fromisoformat(text)
    return text


def parse_aware_datetime(value: str | datetime, tz_name: str) -> datetime:
    """Parse an ISO string or datetime and bind/convert it to the specified IANA timezone."""
    tz = _validate_timezone(tz_name)
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).strip())
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


@dataclass(slots=True)
class Trip:
    trip_id: str
    name: str
    destination: str
    start_date: str
    end_date: str
    home_timezone: str = "UTC"
    status: str = "planned"
    notes: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ItinerarySegment:
    segment_id: str
    trip_id: str
    segment_type: str
    title: str
    provider: str
    confirmation_code: str
    start_at: str
    start_tz: str
    end_at: str
    end_tz: str
    origin: str = ""
    destination: str = ""
    location: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    notes: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PackingItem:
    item_id: str
    trip_id: str
    name: str
    category: str
    quantity: int = 1
    packed: bool = False
    required: bool = True
    notes: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TravelStore:
    """Thread-safe SQLite WAL store for trips, timezone-aware itinerary segments, and packing lists."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            resolved = Path.home() / ".jaeger" / "travel" / "travel.db"
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = str(resolved)
        elif str(db_path) == ":memory:":
            self._db_path = ":memory:"
        else:
            resolved = Path(db_path)
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = str(resolved)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @property
    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
            return str(row[0]).lower() if row else ""

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS trips (
                    trip_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    destination TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    home_timezone TEXT NOT NULL DEFAULT 'UTC',
                    status TEXT NOT NULL DEFAULT 'planned',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS segments (
                    segment_id TEXT PRIMARY KEY,
                    trip_id TEXT NOT NULL REFERENCES trips(trip_id) ON DELETE CASCADE,
                    segment_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT '',
                    confirmation_code TEXT NOT NULL DEFAULT '',
                    start_at TEXT NOT NULL,
                    start_tz TEXT NOT NULL,
                    end_at TEXT NOT NULL,
                    end_tz TEXT NOT NULL,
                    origin TEXT NOT NULL DEFAULT '',
                    destination TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_segments_trip ON segments(trip_id);

                CREATE TABLE IF NOT EXISTS packing_items (
                    item_id TEXT PRIMARY KEY,
                    trip_id TEXT NOT NULL REFERENCES trips(trip_id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    quantity INTEGER NOT NULL DEFAULT 1,
                    packed INTEGER NOT NULL DEFAULT 0,
                    required INTEGER NOT NULL DEFAULT 1,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_packing_trip ON packing_items(trip_id);
                """
            )
            self._conn.commit()

    # --- Trips ---

    def create_trip(
        self,
        name: str,
        destination: str,
        start_date: str | date,
        end_date: str | date,
        *,
        home_timezone: str = "UTC",
        status: str = "planned",
        notes: str = "",
        trip_id: str | None = None,
    ) -> Trip:
        if not name.strip() or not destination.strip():
            raise ValueError("Trip name and destination cannot be empty")
        _validate_timezone(home_timezone)
        st = status.strip().lower()
        if st not in _VALID_TRIP_STATUSES:
            raise ValueError(f"Unsupported trip status: {status!r}")
        start_iso = _normalize_date(start_date)
        end_iso = _normalize_date(end_date)
        if date.fromisoformat(end_iso) < date.fromisoformat(start_iso):
            raise ValueError("Trip end_date cannot be earlier than start_date")

        tid = trip_id or f"trip_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO trips (
                    trip_id, name, destination, start_date, end_date,
                    home_timezone, status, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (tid, name.strip(), destination.strip(), start_iso, end_iso, home_timezone.strip(), st, notes, now, now),
            )
            self._conn.commit()
        return self.get_trip(tid)

    def get_trip(self, trip_id: str) -> Trip:
        with self._lock:
            row = self._conn.execute("SELECT * FROM trips WHERE trip_id = ?", (trip_id,)).fetchone()
        if row is None:
            raise KeyError(f"Trip not found: {trip_id}")
        return Trip(**dict(row))

    def list_trips(self, *, status: str | None = None) -> list[Trip]:
        with self._lock:
            if status:
                st = status.strip().lower()
                if st not in _VALID_TRIP_STATUSES:
                    raise ValueError(f"Unsupported trip status: {status!r}")
                rows = self._conn.execute(
                    "SELECT * FROM trips WHERE status = ? ORDER BY start_date ASC", (st,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM trips ORDER BY start_date ASC").fetchall()
        return [Trip(**dict(r)) for r in rows]

    def update_trip_status(self, trip_id: str, status: str) -> Trip:
        st = status.strip().lower()
        if st not in _VALID_TRIP_STATUSES:
            raise ValueError(f"Unsupported trip status: {status!r}")
        now = _utc_now_iso()
        with self._lock:
            self.get_trip(trip_id)
            self._conn.execute(
                "UPDATE trips SET status = ?, updated_at = ? WHERE trip_id = ?",
                (st, now, trip_id),
            )
            self._conn.commit()
        return self.get_trip(trip_id)

    # --- Segments ---

    def add_segment(
        self,
        trip_id: str,
        segment_type: str,
        title: str,
        start_at: str | datetime,
        start_tz: str,
        end_at: str | datetime,
        end_tz: str | None = None,
        *,
        provider: str = "",
        confirmation_code: str = "",
        origin: str = "",
        destination: str = "",
        location: str = "",
        metadata: dict[str, Any] | None = None,
        notes: str = "",
        segment_id: str | None = None,
    ) -> ItinerarySegment:
        seg_type = segment_type.strip().lower()
        if seg_type not in _VALID_SEGMENT_TYPES:
            raise ValueError(f"Unsupported segment_type: {segment_type!r}")
        if not title.strip():
            raise ValueError("Segment title cannot be empty")

        resolved_end_tz = (end_tz or start_tz).strip()
        start_dt = parse_aware_datetime(start_at, start_tz)
        end_dt = parse_aware_datetime(end_at, resolved_end_tz)
        if end_dt.astimezone(UTC) < start_dt.astimezone(UTC):
            raise ValueError("Segment end_at cannot be earlier than start_at in UTC")

        sid = segment_id or f"seg_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        with self._lock:
            self.get_trip(trip_id)
            self._conn.execute(
                """
                INSERT INTO segments (
                    segment_id, trip_id, segment_type, title, provider, confirmation_code,
                    start_at, start_tz, end_at, end_tz, origin, destination, location,
                    metadata_json, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid, trip_id, seg_type, title.strip(), provider.strip(), confirmation_code.strip(),
                    start_dt.isoformat(), start_tz.strip(), end_dt.isoformat(), resolved_end_tz,
                    origin.strip(), destination.strip(), location.strip(),
                    json.dumps(metadata or {}, sort_keys=True), notes, now, now,
                ),
            )
            self._conn.commit()
        return self.get_segment(sid)

    def get_segment(self, segment_id: str) -> ItinerarySegment:
        with self._lock:
            row = self._conn.execute("SELECT * FROM segments WHERE segment_id = ?", (segment_id,)).fetchone()
        if row is None:
            raise KeyError(f"Segment not found: {segment_id}")
        return self._row_to_segment(row)

    def list_segments(self, trip_id: str, *, segment_type: str | None = None) -> list[ItinerarySegment]:
        with self._lock:
            if segment_type:
                st = segment_type.strip().lower()
                if st not in _VALID_SEGMENT_TYPES:
                    raise ValueError(f"Unsupported segment_type: {segment_type!r}")
                rows = self._conn.execute(
                    "SELECT * FROM segments WHERE trip_id = ? AND segment_type = ?",
                    (trip_id, st),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM segments WHERE trip_id = ?", (trip_id,)).fetchall()
        segments = [self._row_to_segment(r) for r in rows]
        return sorted(
            segments,
            key=lambda s: (
                parse_aware_datetime(s.start_at, s.start_tz).astimezone(UTC),
                parse_aware_datetime(s.end_at, s.end_tz).astimezone(UTC),
                s.segment_id,
            ),
        )

    def delete_segment(self, segment_id: str) -> None:
        with self._lock:
            self.get_segment(segment_id)
            self._conn.execute("DELETE FROM segments WHERE segment_id = ?", (segment_id,))
            self._conn.commit()

    # --- Packing Checklist ---

    def add_packing_item(
        self,
        trip_id: str,
        name: str,
        category: str = "general",
        *,
        quantity: int = 1,
        packed: bool = False,
        required: bool = True,
        notes: str = "",
        item_id: str | None = None,
    ) -> PackingItem:
        if not name.strip():
            raise ValueError("Packing item name cannot be empty")
        if quantity <= 0:
            raise ValueError("Packing item quantity must be positive")
        iid = item_id or f"pack_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        with self._lock:
            self.get_trip(trip_id)
            self._conn.execute(
                """
                INSERT INTO packing_items (
                    item_id, trip_id, name, category, quantity, packed, required, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    iid, trip_id, name.strip(), category.strip().lower(), int(quantity),
                    1 if packed else 0, 1 if required else 0, notes, now, now,
                ),
            )
            self._conn.commit()
        return self.get_packing_item(iid)

    def get_packing_item(self, item_id: str) -> PackingItem:
        with self._lock:
            row = self._conn.execute("SELECT * FROM packing_items WHERE item_id = ?", (item_id,)).fetchone()
        if row is None:
            raise KeyError(f"Packing item not found: {item_id}")
        return self._row_to_packing_item(row)

    def list_packing_items(
        self,
        trip_id: str,
        *,
        category: str | None = None,
        packed: bool | None = None,
    ) -> list[PackingItem]:
        clauses = ["trip_id = ?"]
        params: list[Any] = [trip_id]
        if category is not None:
            clauses.append("category = ?")
            params.append(category.strip().lower())
        if packed is not None:
            clauses.append("packed = ?")
            params.append(1 if packed else 0)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM packing_items WHERE {' AND '.join(clauses)} ORDER BY category ASC, name ASC",
                params,
            ).fetchall()
        return [self._row_to_packing_item(r) for r in rows]

    def set_packing_item_packed(self, item_id: str, packed: bool) -> PackingItem:
        now = _utc_now_iso()
        with self._lock:
            self.get_packing_item(item_id)
            self._conn.execute(
                "UPDATE packing_items SET packed = ?, updated_at = ? WHERE item_id = ?",
                (1 if packed else 0, now, item_id),
            )
            self._conn.commit()
        return self.get_packing_item(item_id)

    def remove_packing_item(self, item_id: str) -> None:
        with self._lock:
            self.get_packing_item(item_id)
            self._conn.execute("DELETE FROM packing_items WHERE item_id = ?", (item_id,))
            self._conn.commit()

    def execute_auto_booking(self, *_: Any, **__: Any) -> None:
        """Fail-closed guard: jaeger-travel is strictly advisory and NEVER auto-books reservations."""
        raise AutoBookingForbiddenError(
            "Autonomous travel booking is strictly forbidden (AUTO_BOOKING_ENABLED=False)."
        )

    @staticmethod
    def _row_to_segment(row: sqlite3.Row) -> ItinerarySegment:
        data = dict(row)
        metadata = json.loads(data.pop("metadata_json", "{}"))
        return ItinerarySegment(**data, metadata=metadata)

    @staticmethod
    def _row_to_packing_item(row: sqlite3.Row) -> PackingItem:
        data = dict(row)
        data["packed"] = bool(data["packed"])
        data["required"] = bool(data["required"])
        return PackingItem(**data)

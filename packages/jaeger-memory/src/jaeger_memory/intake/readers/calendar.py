"""Read-only Calendar reader over ``Calendar.sqlitedb`` (schema-tolerant).

Apple's Calendar store is a Core Data database whose entity/column names shift
between macOS releases (``Z…CALENDARITEM`` tables, ``Z``-prefixed attribute
columns, Core Data epoch timestamps).  Instead of pinning one release's
schema, this reader *introspects* the copy it is given:

1. find a table whose name looks like the calendar-item entity,
2. map its columns from a small candidate list (summary, start, end, location,
   notes, last-modified, uid),
3. treat numeric timestamps as Core Data epoch (2001-01-01) when the schema is
   ``Z``-prefixed, otherwise as Unix epoch.

A store that cannot be mapped is reported ``unavailable`` with a note; intake
never guesses and never writes to it.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any

from .base import (
    Batch,
    connect_readonly,
    copy_with_wal,
    make_item,
    probe_path,
)

DEFAULT_ROOT = "~/Library/Group Containers/group.com.apple.calendar"
APPLE_EPOCH_OFFSET_S = 978_307_200.0

_CANDIDATE_TABLES = (
    "zci_calendaritem",
    "zcicalendaritem",
    "zcalendaritem",
    "calendar_items",
    "calendaritems",
    "calendar_item",
    "calendaritem",
    "events",
    "event",
)

_COLUMN_CANDIDATES: dict[str, tuple[str, ...]] = {
    "summary": ("zsummary", "summary", "title", "ztitle", "name"),
    "start": ("zstartdate", "startdate", "start_date", "start_ts", "dtstart", "zstart", "start"),
    "end": ("zenddate", "enddate", "end_date", "end_ts", "dtend", "zend", "end"),
    "location": ("zlocation", "location", "zlocationstring"),
    "notes": ("znotes", "notes", "zdescription", "description", "body"),
    "modified": (
        "zlastmodifieddate", "zlastmodified", "zmodifieddate", "zmodificationdate",
        "last_modified", "lastmodified", "modified_date", "modification_date", "updated_at", "modified",
    ),
    "uid": ("zuid", "uid", "zcalendaruid", "calendaruid", "guid", "zguid", "uuid"),
}


def default_calendar_root() -> Path:
    return Path(os.environ.get("JAEGER_CALENDAR_ROOT") or DEFAULT_ROOT).expanduser()


def _has_table(conn: Any, name: str) -> bool:
    return bool(
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    )


def _to_epoch(value: Any, *, core_data: bool) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return 0.0
    if num <= 0:
        return 0.0
    if num > 1e15:  # nanoseconds
        num = num / 1e9
    elif num > 1e11:  # milliseconds
        num = num / 1e3
    if core_data:
        return num + APPLE_EPOCH_OFFSET_S
    return num


class _Schema:
    """Resolved mapping of the calendar-item table in a copied store."""

    def __init__(self, table: str, cols: dict[str, str], core_data: bool) -> None:
        self.table = table
        self.cols = cols
        self.core_data = core_data

    @property
    def sort_col(self) -> str:
        return self.cols["modified"] or self.cols["start"]

    def col(self, key: str) -> str:
        return self.cols.get(key) or ""


class CalendarReader:
    """Read-only Calendar reader.  One item per calendar event row."""

    source = "calendar"

    def __init__(self, root: Path | str | None = None, *, db_name: str = "Calendar.sqlitedb") -> None:
        self._root = Path(root).expanduser() if root else default_calendar_root()
        self._db = self._root / db_name
        self._schema: _Schema | None = None

    @property
    def db_path(self) -> Path:
        return self._db

    def probe(self) -> str:
        if not self._root.exists():
            return "unavailable"
        return probe_path(self._db)

    # ------------------------------------------------------------------ schema resolution
    def _resolve_schema(self, conn: Any) -> _Schema | None:
        if self._schema is not None:
            return self._schema
        tables = {
            str(r[0]).lower(): str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        table = ""
        for candidate in _CANDIDATE_TABLES:
            if candidate in tables:
                table = tables[candidate]
                break
        if not table:
            return None
        cols = {str(r[1]).lower(): str(r[1]) for r in conn.execute(f"PRAGMA table_info('{table}')")}
        if not cols:
            return None
        core_data = table.lower() == "calendaritem" or (table.startswith("Z") and any(orig.startswith("Z") for orig in cols.values()))
        mapped: dict[str, str] = {}
        for key, names in _COLUMN_CANDIDATES.items():
            for name in names:
                if name in cols:
                    mapped[key] = cols[name]
                    break
        if "start" not in mapped and "summary" not in mapped:
            return None
        self._schema = _Schema(table, mapped, core_data)
        return self._schema

    def _pk_col(self, schema: _Schema) -> str:  # pragma: no cover - retained for callers that need the pk name
        return "Z_PK" if schema.core_data else "ROWID"

    # ------------------------------------------------------------------ contract
    def init_cursor(self, lane: str) -> dict[str, Any]:
        if not self._db.exists():
            return {"after": "", "count": 0}
        if lane == "live":
            copy, stack = copy_with_wal(self._db)
            try:
                with contextlib.closing(connect_readonly(copy)) as conn:
                    schema = self._resolve_schema(conn)
                    if not schema:
                        return {"after": "", "count": 0}
                    row = conn.execute(
                        f"SELECT {_quote(schema.sort_col)} AS sort_val, ROWID AS pk FROM {_quote(schema.table)} "
                        f"ORDER BY {_quote(schema.sort_col)} DESC, ROWID DESC LIMIT 1"
                    ).fetchone()
                    if not row or row[0] is None:
                        return {"after": "", "count": 0}
                    top = _to_epoch(row[0], core_data=schema.core_data)
                    return {"after": _key(top, int(row[1])), "count": 0}
            except Exception:  # noqa: BLE001  # health: allow JH003 -- boundary handler returns structured error without crashing caller
                return {"after": "", "count": 0}
            finally:
                stack.close()
        return {"after": "", "count": 0}

    def total_estimate(self) -> int:
        copy, stack = copy_with_wal(self._db)
        try:
            with contextlib.closing(connect_readonly(copy)) as conn:
                schema = self._resolve_schema(conn)
                if not schema:
                    return 0
                row = conn.execute(f"SELECT COUNT(*) FROM {_quote(schema.table)}").fetchone()
                return int(row[0]) if row else 0
        except Exception:  # noqa: BLE001  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return 0
        finally:
            stack.close()

    def read(self, *, cursor: Any = None, lane: str = "live", limit: int = 200) -> Batch:
        if not self._db.exists():
            return Batch(self.source, status="unavailable", note=f"missing {self._db}")
        cur = dict(cursor) if isinstance(cursor, dict) else (self.init_cursor(lane) if cursor is None else None)
        if cur is None:
            return Batch(self.source, status="error", note="bad calendar cursor")
        after = str(cur.get("after") or "")
        copy, stack = copy_with_wal(self._db)
        try:
            with contextlib.closing(connect_readonly(copy)) as conn:
                schema = self._resolve_schema(conn)
                if not schema:
                    return Batch(
                        self.source,
                        status="unavailable",
                        note="calendar store schema not recognised (no calendar-item table)",
                    )
                pk = "Z_PK" if schema.table.startswith("Z") and schema.core_data else "ROWID"
                rows = conn.execute(
                    f"SELECT {pk} AS pk, * FROM {_quote(schema.table)} ORDER BY {pk}"
                ).fetchall()
                batch = Batch(self.source, status="ok")
                count = 0
                last_row: Any = None
                ordered = [(row, self._item(row, schema)) for row in rows]
                ordered.sort(key=lambda pair: _key(pair[1]["ts"], int(pair[0]["pk"])))
                for row, item in ordered:
                    row_key = _key(item["ts"], int(row["pk"]))
                    if after and row_key <= after:
                        continue
                    batch.items.append(item)
                    last_row = row
                    count += 1
                    if count >= int(limit):
                        batch.has_more = True
                        break
                if batch.items and last_row is not None:
                    batch.next_cursor = {
                        "after": _key(batch.items[-1]["ts"], int(last_row["pk"])),
                        "count": int(cur.get("count") or 0) + len(batch.items),
                    }
                else:
                    batch.next_cursor = cur
                return batch
        except Exception as exc:  # noqa: BLE001  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            return Batch(self.source, status="error", note=f"calendar read failed: {type(exc).__name__}")
        finally:
            stack.close()

    # ------------------------------------------------------------------ item building
    def _item(self, row: Any, schema: _Schema) -> dict[str, Any]:
        def val(key: str) -> Any:
            col = schema.col(key)
            try:
                return row[col] if col else None
            except (IndexError, KeyError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                return None

        summary = str(val("summary") or "(untitled event)")
        notes = str(val("notes") or "")
        location = str(val("location") or "")
        ts = _to_epoch(val("modified"), core_data=schema.core_data) or _to_epoch(val("start"), core_data=schema.core_data)
        start = _to_epoch(val("start"), core_data=schema.core_data)
        end = _to_epoch(val("end"), core_data=schema.core_data)
        uid = str(val("uid") or "")
        text = "\n".join(part for part in (summary, location, notes) if part)
        pk = int(row["pk"])
        link = f"calendar://event/{uid or pk}"
        item = make_item(
            source=self.source,
            source_id=uid or f"pk:{pk}",
            text=text,
            title=summary,
            ts=ts,
            thread_id=uid,
            link=link,
            people=[],
            lane="live",
        )
        item["attachments"] = [{"start": start, "end": end, "location": location}]
        return item


def _key(ts: float, pk: int) -> str:
    """Fixed-width sort key so lexicographic order equals (time, row) order."""
    return f"{int(float(ts or 0) * 1e6):020d}|{int(pk):012d}"


def _quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


__all__ = ["CalendarReader", "default_calendar_root"]

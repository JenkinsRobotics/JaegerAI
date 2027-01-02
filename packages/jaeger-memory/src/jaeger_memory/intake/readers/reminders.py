"""Read-only Reminders reader over the on-disk Reminders stores (schema-tolerant).

Reminders keeps several Core Data stores (``Container_v1/Stores/Data-*.sqlite``).
Each is copied (WAL sidecars included) before it is opened, its entity table is
found by name and its columns mapped from a small candidate list (title, notes,
due, completed, modified, created, identifier, tombstone flag).  Timestamps are
Core Data epoch when the table is ``Z``-prefixed, Unix epoch otherwise.  A
store that cannot be mapped is skipped with a note; nothing here writes to it.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterator

from . import _coredata as cd
from .base import Batch, connect_readonly, copy_with_wal, make_item, probe_path

DEFAULT_ROOT = "~/Library/Group Containers/group.com.apple.reminders/Container_v1/Stores"
STORE_GLOB = "Data-*.sqlite"

_TABLE_CANDIDATES = ("zremcdreminder", "znode", "zreminder", "zreminders", "reminders", "reminder")
_COLUMN_CANDIDATES: dict[str, tuple[str, ...]] = {
    "title": ("ztitle1", "ztitle", "title", "name", "zsummary", "summary"),
    "notes": ("zcontent", "content", "znotes", "notes", "zdescription", "description", "body"),
    "due": ("zduedate", "duedate", "due", "due_date", "duedateutc"),
    "completed": ("zcompletiondate", "zcompleteddate", "completeddate", "completed", "completed_at", "completion_date"),
    "modified": (
        "zlastmodifieddate", "zmodificationdate", "zmodifieddate", "modificationdate", "modification_date",
        "modified", "lastmodified", "updated_at",
    ),
    "created": ("zcreationdate", "creationdate", "creation_date", "created", "created_at"),
    "identifier": ("zidentifier", "identifier", "zuuid", "uuid", "zguid", "guid"),
    "deleted": ("zmarkedfordeletion", "zmarkedfordeletiondate", "markedfordeletion", "deleted", "is_deleted"),
    "priority": ("zpriority", "priority"),
}


def default_reminders_root() -> Path:
    return Path(os.environ.get("JAEGER_REMINDERS_ROOT") or DEFAULT_ROOT).expanduser()


class _Schema:
    def __init__(self, table: str, cols: dict[str, str], core_data: bool) -> None:
        self.table = table
        self.cols = cols
        self.core_data = core_data

    def col(self, key: str) -> str:
        return self.cols.get(key, "")


class RemindersReader:
    """Read-only Reminders reader.  One item per reminder row that is not tombstoned."""

    source = "reminders"

    def __init__(self, root: Path | str | None = None, *, store_glob: str = STORE_GLOB) -> None:
        self._root = Path(root).expanduser() if root else default_reminders_root()
        self._glob = store_glob
        self._schemas: dict[str, _Schema] = {}

    @property
    def root(self) -> Path:
        return self._root

    def stores(self) -> list[Path]:
        """Every store file the reader will read, in a stable order."""
        if self._root.is_file():
            return [self._root]
        if not self._root.is_dir():
            return []
        return sorted(p for p in self._root.glob(self._glob) if p.is_file())

    def probe(self) -> str:
        stores = self.stores()
        if not stores:
            return "unavailable"
        states = [probe_path(p) for p in stores]
        if "ok" in states:
            return "ok"
        if "needs_permission" in states:
            return "needs_permission"
        return "unavailable"

    # ------------------------------------------------------------------ schema resolution
    def _resolve_schema(self, conn: sqlite3.Connection, store: Path) -> _Schema | None:
        cached = self._schemas.get(str(store))
        if cached is not None:
            return cached
        table = cd.find_table(conn, _TABLE_CANDIDATES)
        cols = cd.map_columns(cd.table_columns(conn, table), _COLUMN_CANDIDATES) if table else {}
        if not table or "title" not in cols:
            return None
        schema = _Schema(table, cols, cd.is_core_data(table, cd.table_columns(conn, table)))
        self._schemas[str(store)] = schema
        return schema

    @contextlib.contextmanager
    def _open(self, store: Path) -> Iterator[tuple[sqlite3.Connection, _Schema | None]]:
        copy, stack = copy_with_wal(store)
        try:
            with contextlib.closing(connect_readonly(copy)) as conn:
                yield conn, self._resolve_schema(conn, store)
        finally:
            stack.close()

    # ------------------------------------------------------------------ contract
    def init_cursor(self, lane: str) -> dict[str, Any]:
        stores: dict[str, dict[str, Any]] = {}
        for store in self.stores():
            stores[store.name] = {"after": "", "count": 0}
        if lane != "live":
            return {"stores": stores}
        for store in self.stores():
            try:
                with self._open(store) as (conn, schema):
                    if not schema:
                        continue
                    pk = cd.pk_column(schema.core_data)
                    col = schema.col("modified") or schema.col("created") or schema.col("due")
                    order = f"ORDER BY {cd.quote_ident(col)} DESC, {pk} DESC" if col else f"ORDER BY {pk} DESC"
                    row = conn.execute(
                        f"SELECT {cd.quote_ident(col) if col else pk} AS sort_val, {pk} AS pk FROM {cd.quote_ident(schema.table)} {order} LIMIT 1"
                    ).fetchone()
                    if row and row[0] is not None:
                        stores[store.name]["after"] = cd.sort_key(cd.to_epoch(row[0], core_data=schema.core_data), int(row[1]))
            except Exception:  # noqa: BLE001 - an unreadable store baselines empty  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                continue
        return {"stores": stores}

    def total_estimate(self) -> int:
        total = 0
        for store in self.stores():
            try:
                with self._open(store) as (conn, schema):
                    if not schema:
                        continue
                    row = conn.execute(f"SELECT COUNT(*) FROM {cd.quote_ident(schema.table)}").fetchone()
                    total += int(row[0]) if row else 0
            except Exception:  # noqa: BLE001  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                continue
        return total

    def read(self, *, cursor: Any = None, lane: str = "live", limit: int = 200) -> Batch:
        stores = self.stores()
        if not stores:
            return Batch(self.source, status="unavailable", note=f"no {self._glob} under {self._root}")
        cur = dict(cursor) if isinstance(cursor, dict) else (self.init_cursor(lane) if cursor is None else None)
        if cur is None or not isinstance(cur.get("stores"), dict):
            return Batch(self.source, status="error", note="bad reminders cursor")
        cursors: dict[str, dict[str, Any]] = {str(k): dict(v) for k, v in cur["stores"].items()}
        batch = Batch(self.source, status="ok")
        remaining = int(limit)
        notes: list[str] = []
        for store in stores:
            slot = cursors.setdefault(store.name, {"after": "", "count": 0})
            after = str(slot.get("after") or "")
            try:
                with self._open(store) as (conn, schema):
                    if not schema:
                        notes.append(f"{store.name}: schema not recognised")
                        continue
                    pk = cd.pk_column(schema.core_data)
                    rows = conn.execute(
                        f"SELECT {pk} AS pk, * FROM {cd.quote_ident(schema.table)} ORDER BY {pk}"
                    ).fetchall()
            except Exception as exc:  # noqa: BLE001 - one bad store never blocks the others  # health: allow JH003 -- boundary handler returns structured error without crashing caller
                notes.append(f"{store.name}: {type(exc).__name__}")
                continue
            emitted_here = 0
            pairs = [(row, self._item(row, schema, store.name)) for row in rows]
            ordered = [(row, item) for row, item in pairs if item is not None]
            ordered.sort(key=lambda pair: cd.sort_key(pair[1]["ts"], int(pair[0]["pk"])))
            for row, item in ordered:
                key = cd.sort_key(item["ts"], int(row["pk"]))
                if after and key <= after:
                    continue
                if remaining <= 0:
                    batch.has_more = True
                    break
                batch.items.append(item)
                remaining -= 1
                emitted_here += 1
                slot["after"] = key
                slot["count"] = int(slot.get("count") or 0) + 1
            if emitted_here == 0 and rows:
                # Nothing new here: keep the store's watermark exactly as it was.
                slot["after"] = after
        if batch.items:
            batch.next_cursor = {"stores": cursors}
        else:
            batch.next_cursor = cur
        batch.note = "; ".join(notes)[:400]
        return batch

    # ------------------------------------------------------------------ item building
    def _item(self, row: sqlite3.Row, schema: _Schema, store_name: str) -> dict[str, Any] | None:
        if _truthy(cd.cell(row, schema.col("deleted"))):
            return None
        pk = int(row["pk"])
        title = str(cd.cell(row, schema.col("title")) or "").strip() or "(untitled reminder)"
        raw_notes = cd.cell(row, schema.col("notes"))
        notes = str(raw_notes).strip() if isinstance(raw_notes, str) else ""
        due = cd.to_epoch(cd.cell(row, schema.col("due")), core_data=schema.core_data)
        completed = cd.to_epoch(cd.cell(row, schema.col("completed")), core_data=schema.core_data)
        ts = (
            cd.to_epoch(cd.cell(row, schema.col("modified")), core_data=schema.core_data)
            or cd.to_epoch(cd.cell(row, schema.col("created")), core_data=schema.core_data)
            or due
            or completed
        )
        priority = cd.cell(row, schema.col("priority"))
        lines = [title]
        if notes:
            lines.append(notes)
        if due:
            lines.append(f"Due: {_iso(due)}")
        if completed:
            lines.append(f"Completed: {_iso(completed)}")
        if isinstance(priority, (int, float)) and priority:
            lines.append(f"Priority: {int(priority)}")
        identifier = str(cd.cell(row, schema.col("identifier")) or "")
        source_id = identifier or f"{store_name}:pk:{pk}"
        link = f"reminders://reminder/{identifier}" if identifier else f"reminders://reminder/{store_name}/pk/{pk}"
        item = make_item(
            source=self.source,
            source_id=source_id,
            text="\n".join(lines),
            title=title,
            ts=ts,
            thread_id=store_name,
            link=link,
            people=[],
            lane="live",
        )
        item["attachments"] = [{"store": store_name, "due": due or None, "completed": completed or None}]
        return item


def _truthy(value: Any) -> bool:
    return value not in (None, "", 0, 0.0, "0", "false", "False")


def _iso(ts: float) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.gmtime(float(ts))).strip()
    except (OverflowError, OSError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""


__all__ = ["DEFAULT_ROOT", "STORE_GLOB", "RemindersReader", "default_reminders_root"]

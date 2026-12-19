"""Read-only Notes reader over ``NoteStore.sqlite`` (schema-tolerant).

Apple Notes is a Core Data store: one ``ZICCLOUDSYNCINGOBJECT`` row per note
(``ZTITLE1``, creation/modification dates in the Core Data epoch, a
``ZIDENTIFIER`` uuid, a tombstone flag) whose body lives in a
``ZNOTEDATA.ZDATA`` blob: a gzip-compressed protobuf carrying the note's text
runs.  The reader copies the store (WAL sidecars included) before opening it,
maps the columns it recognises (``Z``-prefixed or plain names), inflates the
blob and pulls the readable strings out of the protobuf wire format without
needing a schema definition.  A store that cannot be mapped is reported
``unavailable`` with a note; nothing here writes to it.
"""

from __future__ import annotations

import contextlib
import gzip
import os
import sqlite3
import zlib
from pathlib import Path
from typing import Any, Iterator

from . import _coredata as cd
from .base import Batch, connect_readonly, copy_with_wal, make_item, probe_path

DEFAULT_ROOT = "~/Library/Group Containers/group.com.apple.notes"
#: Largest note blob inflated; a note bigger than this is indexed by title only.
MAX_BODY_BYTES = 8 * 1024 * 1024
#: Deepest protobuf nesting followed before giving up on a blob.
MAX_PROTO_DEPTH = 12

_TABLE_CANDIDATES = ("ziccloudsyncingobject", "znote", "znoteobject", "notes", "note")
_COLUMN_CANDIDATES: dict[str, tuple[str, ...]] = {
    "title": ("ztitle1", "ztitle", "title", "name"),
    "modified": (
        "zmodificationdate", "zmodifieddate", "modificationdate", "modification_date",
        "modified", "lastmodified", "updated_at",
    ),
    "created": ("zcreationdate", "creationdate", "creation_date", "created", "created_at"),
    "identifier": ("zidentifier", "identifier", "zuuid", "uuid", "zguid", "guid"),
    "deleted": ("zmarkedfordeletion", "markedfordeletion", "deleted", "is_deleted"),
    "body": ("zbody", "body", "zcontent", "content", "plaintext", "zplaintext"),
    "data": ("znotedata", "notedata", "zdata_id", "data_id", "bodydata"),
}
_DATA_TABLE_CANDIDATES = ("znotedata", "notedata", "note_blobs", "note_data")
_DATA_COLUMN_CANDIDATES = ("zdata", "data", "blob", "body_blob", "content_blob")


def default_notes_root() -> Path:
    return Path(os.environ.get("JAEGER_NOTES_ROOT") or DEFAULT_ROOT).expanduser()


class _Schema:
    def __init__(self, table: str, cols: dict[str, str], core_data: bool, *, data_table: str = "", data_col: str = "") -> None:
        self.table = table
        self.cols = cols
        self.core_data = core_data
        self.data_table = data_table
        self.data_col = data_col

    @property
    def sort_col(self) -> str:
        return self.cols.get("modified") or self.cols.get("created") or ""

    def col(self, key: str) -> str:
        return self.cols.get(key, "")


class NotesReader:
    """Read-only Notes reader.  One item per note row that is not tombstoned."""

    source = "notes"

    def __init__(self, root: Path | str | None = None, *, db_name: str = "NoteStore.sqlite") -> None:
        self._root = Path(root).expanduser() if root else default_notes_root()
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
    def _resolve_schema(self, conn: sqlite3.Connection) -> _Schema | None:
        if self._schema is not None:
            return self._schema
        table = cd.find_table(conn, _TABLE_CANDIDATES)
        if not table:
            return None
        cols = cd.map_columns(cd.table_columns(conn, table), _COLUMN_CANDIDATES)
        if "title" not in cols and "body" not in cols and "data" not in cols:
            return None
        core_data = cd.is_core_data(table, cd.table_columns(conn, table))
        data_table, data_col = "", ""
        if "data" in cols:
            data_table = cd.find_table(conn, _DATA_TABLE_CANDIDATES)
            if data_table:
                data_cols = cd.map_columns(cd.table_columns(conn, data_table), {"blob": _DATA_COLUMN_CANDIDATES})
                data_col = data_cols.get("blob", "")
        self._schema = _Schema(table, cols, core_data, data_table=data_table, data_col=data_col)
        return self._schema

    @contextlib.contextmanager
    def _open(self) -> Iterator[tuple[sqlite3.Connection, _Schema | None]]:
        copy, stack = copy_with_wal(self._db)
        try:
            with contextlib.closing(connect_readonly(copy)) as conn:
                yield conn, self._resolve_schema(conn)
        finally:
            stack.close()

    # ------------------------------------------------------------------ contract
    def init_cursor(self, lane: str) -> dict[str, Any]:
        if not self._db.exists():
            return {"after": "", "count": 0}
        if lane != "live":
            return {"after": "", "count": 0}
        try:
            with self._open() as (conn, schema):
                if not schema:
                    return {"after": "", "count": 0}
                pk = cd.pk_column(schema.core_data)
                row = conn.execute(
                    f"SELECT {cd.quote_ident(schema.sort_col)} AS sort_val, {pk} AS pk FROM {cd.quote_ident(schema.table)} "
                    f"ORDER BY {cd.quote_ident(schema.sort_col)} DESC, {pk} DESC LIMIT 1"
                ).fetchone()
                if not row or row[0] is None:
                    return {"after": "", "count": 0}
                return {"after": cd.sort_key(cd.to_epoch(row[0], core_data=schema.core_data), int(row[1])), "count": 0}
        except Exception:  # noqa: BLE001 - a bad store is an empty baseline, never a crash  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            return {"after": "", "count": 0}

    def total_estimate(self) -> int:
        if not self._db.exists():
            return 0
        try:
            with self._open() as (conn, schema):
                if not schema:
                    return 0
                row = conn.execute(f"SELECT COUNT(*) FROM {cd.quote_ident(schema.table)}").fetchone()
                return int(row[0]) if row else 0
        except Exception:  # noqa: BLE001  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return 0

    def read(self, *, cursor: Any = None, lane: str = "live", limit: int = 200) -> Batch:
        if not self._db.exists():
            return Batch(self.source, status="unavailable", note=f"missing {self._db}")
        cur = dict(cursor) if isinstance(cursor, dict) else (self.init_cursor(lane) if cursor is None else None)
        if cur is None:
            return Batch(self.source, status="error", note="bad notes cursor")
        after = str(cur.get("after") or "")
        try:
            with self._open() as (conn, schema):
                if not schema:
                    return Batch(self.source, status="unavailable", note="notes store schema not recognised (no note table)")
                pk = cd.pk_column(schema.core_data)
                rows = conn.execute(
                    f"SELECT {pk} AS pk, * FROM {cd.quote_ident(schema.table)} ORDER BY {pk}"
                ).fetchall()
                batch = Batch(self.source, status="ok")
                last: Any = None
                for row in rows:
                    item = self._item(conn, row, schema)
                    if item is None:
                        continue
                    row_key = cd.sort_key(item["ts"], int(row["pk"]))
                    if after and row_key <= after:
                        continue
                    batch.items.append(item)
                    last = (row, item)
                    if len(batch.items) >= int(limit):
                        batch.has_more = True
                        break
                if batch.items and last is not None:
                    batch.next_cursor = {
                        "after": cd.sort_key(last[1]["ts"], int(last[0]["pk"])),
                        "count": int(cur.get("count") or 0) + len(batch.items),
                    }
                else:
                    batch.next_cursor = cur
                return batch
        except Exception as exc:  # noqa: BLE001  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            return Batch(self.source, status="error", note=f"notes read failed: {type(exc).__name__}")

    # ------------------------------------------------------------------ item building
    def _item(self, conn: sqlite3.Connection, row: sqlite3.Row, schema: _Schema) -> dict[str, Any] | None:
        if _truthy(cd.cell(row, schema.col("deleted"))):
            return None  # tombstoned note: still in the store, no longer a note
        pk = int(row["pk"])
        title = str(cd.cell(row, schema.col("title")) or "").strip()
        body = ""
        data_ref = cd.cell(row, schema.col("data"))
        if schema.data_table and schema.data_col and data_ref not in (None, ""):
            blob = conn.execute(
                f"SELECT {cd.quote_ident(schema.data_col)} FROM {cd.quote_ident(schema.data_table)} WHERE {cd.pk_column(schema.core_data)}=?",
                (int(data_ref),),
            ).fetchone()
            if blob and blob[0] is not None:
                body = body_text(bytes(blob[0]))
        elif schema.col("body"):
            body = str(cd.cell(row, schema.col("body")) or "")
        if not title:
            title = body.split("\n", 1)[0].strip()[:300] if body else ""
        title = title or "(untitled note)"
        text = "\n".join(part for part in (title, body) if part) if body and body.strip() != title.strip() else title
        identifier = str(cd.cell(row, schema.col("identifier")) or "")
        ts = cd.to_epoch(cd.cell(row, schema.col("modified")), core_data=schema.core_data) or cd.to_epoch(
            cd.cell(row, schema.col("created")), core_data=schema.core_data
        )
        return make_item(
            source=self.source,
            source_id=identifier or f"pk:{pk}",
            text=text,
            title=title,
            ts=ts,
            thread_id=identifier,
            link=f"notes://note/{identifier or pk}",
            people=[],
            lane="live",
        )


def _truthy(value: Any) -> bool:
    return value not in (None, "", 0, 0.0, "0", "false", "False")


# ------------------------------------------------------------------ body decoding
def body_text(blob: bytes) -> str:
    """Inflate a note blob (gzip/zlib/raw) and pull its readable text runs out."""
    if not blob or len(blob) > MAX_BODY_BYTES:
        return ""
    return protobuf_text(_inflate(blob))


def _inflate(blob: bytes) -> bytes:
    for opener in (gzip.decompress, zlib.decompress, lambda data: zlib.decompress(data, -15)):
        try:
            out = opener(blob)
        except Exception:  # noqa: BLE001 - wrong container, try the next one  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            continue
        if out:
            return out
    return blob


def printable_utf8(data: bytes) -> str:
    """Decode ``data`` as UTF-8 only when every character is readable text."""
    if not data:
        return ""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""
    if not text.strip():
        return ""
    for ch in text:
        if not (ch.isprintable() or ch in " \n\t\r"):
            return ""
    return text


def protobuf_text(data: bytes, *, depth: int = 0, out: list[str] | None = None) -> str:
    """Collect the text runs of a protobuf message without a schema.

    Walks the wire format recursively.  A length-delimited field that decodes to
    readable UTF-8 is kept as a run (and is not descended into, because a
    readable run only accidentally parses as a message); other
    length-delimited fields are parsed as nested messages when they consume
    exactly their bytes.  Attribute runs, uuids and font metadata are binary and
    never decode, so they never reach the item text.  Runs are joined with
    newlines, which is how the note's paragraphs are separated in the store.
    """
    runs: list[str] = [] if out is None else out
    if depth > MAX_PROTO_DEPTH:
        return "\n".join(runs)
    if len(data) > MAX_BODY_BYTES:
        return "\n".join(runs)
    whole = printable_utf8(data)
    if whole:
        _push(runs, whole)
    else:
        try:
            fields = _fields(data)
        except ValueError:
            fields = []
        for _field, wire, value in fields:
            if wire == 2:
                protobuf_text(value, depth=depth + 1, out=runs)
    return "\n".join(runs)


def _push(runs: list[str], text: str) -> None:
    clean = text.strip("\r\n")
    if clean and (not runs or runs[-1] != clean):
        runs.append(clean)


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(data) and shift < 64:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
    raise ValueError("unterminated varint")


def _fields(data: bytes) -> list[tuple[int, int, Any]]:
    """Strict parse of one protobuf message: every byte consumed, valid wire types only."""
    fields: list[tuple[int, int, Any]] = []
    pos = 0
    size = len(data)
    while pos < size:
        tag, pos = _varint(data, pos)
        field, wire = tag >> 3, tag & 7
        if field < 1 or wire not in (0, 1, 2, 5):
            raise ValueError("bad wire tag")
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire == 1:
            if pos + 8 > size:
                raise ValueError("truncated 64-bit field")
            value, pos = data[pos : pos + 8], pos + 8
        elif wire == 5:
            if pos + 4 > size:
                raise ValueError("truncated 32-bit field")
            value, pos = data[pos : pos + 4], pos + 4
        else:
            length, pos = _varint(data, pos)
            if pos + length > size:
                raise ValueError("truncated length-delimited field")
            value, pos = data[pos : pos + length], pos + length
        fields.append((field, wire, value))
    return fields


__all__ = ["MAX_BODY_BYTES", "NotesReader", "body_text", "default_notes_root", "protobuf_text"]

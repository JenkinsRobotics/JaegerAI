"""Small helpers shared by the Core Data store readers (Calendar, Notes, Reminders).

Apple's on-disk PIM stores are Core Data databases: ``Z``-prefixed entity tables
and attribute columns, integer primary keys named ``Z_PK`` and timestamps
counted from the 2001-01-01 epoch.  Nothing in here opens a database; the
readers hand it an already read-only connection to a private copy.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable

APPLE_EPOCH_OFFSET_S = 978_307_200.0


def to_epoch(value: Any, *, core_data: bool) -> float:
    """Normalise a Core Data / Unix / millisecond / nanosecond stamp to Unix seconds."""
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


def sort_key(ts: float, pk: int) -> str:
    """Fixed-width key so lexicographic order equals (time, row) order."""
    return f"{int(float(ts or 0) * 1e6):020d}|{int(pk):012d}"


def quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def is_core_data(table: str, columns: dict[str, str]) -> bool:
    """A ``Z``-prefixed entity with ``Z``-prefixed attribute columns is Core Data."""
    return table.startswith("Z") and any(orig.startswith("Z") for orig in columns.values())


def table_columns(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    """Lower-cased name → real name for every column of ``table`` (empty when missing)."""
    try:
        rows = conn.execute(f"PRAGMA table_info({quote_ident(table)})").fetchall()
    except sqlite3.DatabaseError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return {}
    return {str(r[1]).lower(): str(r[1]) for r in rows}


def map_columns(columns: dict[str, str], candidates: dict[str, tuple[str, ...]]) -> dict[str, str]:
    """First matching real column name per logical key; absent keys are left out."""
    mapped: dict[str, str] = {}
    for key, names in candidates.items():
        for name in names:
            if name in columns:
                mapped[key] = columns[name]
                break
    return mapped


def find_table(conn: sqlite3.Connection, candidates: Iterable[str]) -> str:
    tables = {str(r[0]).lower(): str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for candidate in candidates:
        if candidate in tables:
            return tables[candidate]
    return ""


def pk_column(core_data: bool) -> str:
    return "Z_PK" if core_data else "ROWID"


def cell(row: sqlite3.Row, column: str) -> Any:
    """Read a column that may be missing from the row mapping without raising."""
    if not column:
        return None
    try:
        return row[column]
    except (IndexError, KeyError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return None


__all__ = [
    "APPLE_EPOCH_OFFSET_S",
    "cell",
    "find_table",
    "is_core_data",
    "map_columns",
    "pk_column",
    "quote_ident",
    "sort_key",
    "table_columns",
    "to_epoch",
]

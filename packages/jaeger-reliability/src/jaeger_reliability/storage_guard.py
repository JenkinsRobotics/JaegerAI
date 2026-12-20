"""Disk-space guard, SQLite WAL maintenance, and corrupt-session rescue.

Ported from Hermes Agent's storage_space / session_retention / session_rescue patterns
to protect 32 GB Mac Studios running large 360-degree video pipelines and 15+ SQLite DBs.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DiskGuardStatus:
    path: str
    free_gb: float
    total_gb: float
    used_pct: float
    min_free_gb: float
    ok: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_disk_space(path: Path, *, min_free_gb: float = 10.0) -> DiskGuardStatus:
    target = path if path.exists() else Path.home()
    usage = shutil.disk_usage(str(target))
    free_gb = round(usage.free / (1024 ** 3), 2)
    total_gb = round(usage.total / (1024 ** 3), 2)
    used_pct = round((usage.used / usage.total) * 100.0, 1) if usage.total else 0.0
    return DiskGuardStatus(
        path=str(target),
        free_gb=free_gb,
        total_gb=total_gb,
        used_pct=used_pct,
        min_free_gb=float(min_free_gb),
        ok=free_gb >= float(min_free_gb),
    )


def checkpoint_sqlite_databases(state_dir: Path, *, max_dbs: int = 30) -> dict[str, Any]:
    """Run non-destructive PASSIVE WAL checkpoints across Jaeger's SQLite databases."""
    checked: list[str] = []
    errors: dict[str, str] = {}
    if not state_dir.is_dir():
        return {"checked": checked, "errors": errors}
    candidates = sorted(
        p for p in state_dir.iterdir()
        if p.is_file() and p.suffix in (".sqlite3", ".db")
    )[:max_dbs]
    for db in candidates:
        try:
            conn = sqlite3.connect(str(db), timeout=2.0)
            try:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                checked.append(db.name)
            finally:
                conn.close()
        except (sqlite3.Error, OSError) as exc:
            errors[db.name] = str(exc)
    return {"checked": checked, "errors": errors}


def rescue_corrupt_json_files(directory: Path, *, quarantine_dir: Path | None = None) -> list[str]:
    """Move any truncated/corrupt JSON files into a quarantine folder so boot never crashes."""
    rescued: list[str] = []
    if not directory.is_dir():
        return rescued
    qdir = quarantine_dir or (directory / ".quarantine")
    for p in sorted(directory.glob("*.json")):
        if not p.is_file():
            continue
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            qdir.mkdir(parents=True, exist_ok=True)
            dest = qdir / f"{p.stem}.{int(time.time())}{p.suffix}"
            shutil.move(str(p), str(dest))
            rescued.append(p.name)
    return rescued

"""Unit tests for atomic SQLite online backup, verification, pruning, and restore."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

from jaeger_memory import (
    BackupError,
    BackupManifest,
    SqliteBackupManager,
    atomic_write_json,
    backup_sqlite_file,
    is_sqlite_file,
    sha256_file,
    verify_sqlite_integrity,
)


def _make_wal_db(path: Path, rows: list[tuple[int, str]]) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, val TEXT NOT NULL)")
    conn.executemany("INSERT OR REPLACE INTO items (id, val) VALUES (?, ?)", rows)
    conn.commit()
    return conn


def _read_rows(path: Path) -> list[tuple[int, str]]:
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("SELECT id, val FROM items ORDER BY id").fetchall()
    finally:
        conn.close()


def test_online_wal_backup_and_integrity_verification(tmp_path: Path) -> None:
    src = tmp_path / "live.db"
    dst = tmp_path / "snap.db"
    conn = _make_wal_db(src, [(1, "alpha"), (2, "beta")])
    try:
        conn.execute("INSERT INTO items (id, val) VALUES (?, ?)", (3, "gamma"))
        conn.commit()
        entry = backup_sqlite_file(src, dst, rel_path="live.db")
    finally:
        conn.close()

    assert entry.rel_path == "live.db"
    assert entry.integrity_ok is True
    assert entry.table_count == 1
    assert entry.size_bytes == dst.stat().st_size
    assert entry.sha256 == sha256_file(dst)
    assert _read_rows(dst) == [(1, "alpha"), (2, "beta"), (3, "gamma")]

    ok, detail, _, table_count = verify_sqlite_integrity(dst, full=True)
    assert ok is True
    assert detail == "ok"
    assert table_count == 1


def test_backup_sqlite_file_rejects_non_sqlite_source(tmp_path: Path) -> None:
    bogus = tmp_path / "not_a_db.db"
    bogus.write_text("hello world", encoding="utf-8")
    assert is_sqlite_file(bogus) is False
    with pytest.raises(BackupError) as exc_info:
        backup_sqlite_file(bogus, tmp_path / "out.db")
    assert exc_info.value.code == "invalid_source"


def test_manager_create_list_verify_and_restore_with_safety_backup(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    db_a = state_dir / "gateway.db"
    db_b = state_dir / "nested" / "memory.sqlite3"
    (state_dir / "notes.db").write_text("not sqlite", encoding="utf-8")

    conn_a = _make_wal_db(db_a, [(1, "v1-a")])
    conn_b = _make_wal_db(db_b, [(10, "v1-b")])
    conn_a.close()
    conn_b.close()

    mgr = SqliteBackupManager(state_dir)
    discovered = mgr.discover_databases()
    assert [p.relative_to(state_dir).as_posix() for p in discovered] == ["gateway.db", "nested/memory.sqlite3"]

    manifest = mgr.create_backup(label="pre-upgrade")
    assert isinstance(manifest, BackupManifest)
    assert manifest.verified is True
    assert manifest.label == "pre-upgrade"
    assert len(manifest.databases) == 2

    listed = mgr.list_backups()
    assert [m.backup_id for m in listed] == [manifest.backup_id]

    verify_report = mgr.verify_backup(manifest.backup_id)
    assert verify_report.ok is True
    assert verify_report.checked_count == 2
    assert verify_report.errors == ()

    conn_a = _make_wal_db(db_a, [(1, "v2-mutated"), (2, "extra")])
    conn_a.close()
    assert _read_rows(db_a) == [(1, "v2-mutated"), (2, "extra")]

    restore_report = mgr.restore_backup(manifest.backup_id)
    assert restore_report.verified is True
    assert restore_report.safety_backup_id is not None
    assert set(restore_report.restored_paths) == {"gateway.db", "nested/memory.sqlite3"}
    assert _read_rows(db_a) == [(1, "v1-a")]
    assert _read_rows(db_b) == [(10, "v1-b")]

    safety_manifest = mgr.get_backup(restore_report.safety_backup_id)
    assert safety_manifest.label == f"pre-restore:{manifest.backup_id}"
    safety_db_a = mgr.backup_root / safety_manifest.backup_id / "databases" / "gateway.db"
    assert _read_rows(safety_db_a) == [(1, "v2-mutated"), (2, "extra")]


def test_verify_detects_tampering_and_blocks_restore(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    conn = _make_wal_db(state_dir / "app.db", [(1, "clean")])
    conn.close()

    mgr = SqliteBackupManager(state_dir)
    manifest = mgr.create_backup(label="baseline")

    backed_db = mgr.backup_root / manifest.backup_id / "databases" / "app.db"
    raw = bytearray(backed_db.read_bytes())
    raw[-64:] = b"\xff" * 64
    backed_db.write_bytes(bytes(raw))

    report = mgr.verify_backup(manifest.backup_id)
    assert report.ok is False
    assert any("sha256 mismatch" in err for err in report.errors)

    with pytest.raises(BackupError) as exc_info:
        mgr.restore_backup(manifest.backup_id)
    assert exc_info.value.code == "corrupt_backup"


def test_prune_backups_respects_keep_last_and_pinned_labels(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    conn = _make_wal_db(state_dir / "app.db", [(1, "ok")])
    conn.close()

    mgr = SqliteBackupManager(state_dir)
    b1 = mgr.create_backup(label="golden")
    time.sleep(0.01)
    b2 = mgr.create_backup(label="daily")
    time.sleep(0.01)
    b3 = mgr.create_backup(label="daily")
    time.sleep(0.01)
    b4 = mgr.create_backup(label="daily")

    prune = mgr.prune_backups(keep_last=2, keep_labels=["golden"])
    assert b1.backup_id in prune.kept_ids
    assert b4.backup_id in prune.kept_ids
    assert b3.backup_id in prune.kept_ids
    assert prune.removed_ids == (b2.backup_id,)
    assert prune.freed_bytes > 0
    assert not (mgr.backup_root / b2.backup_id).exists()


def test_path_traversal_and_invalid_ids_rejected(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    conn = _make_wal_db(state_dir / "app.db", [(1, "ok")])
    conn.close()
    mgr = SqliteBackupManager(state_dir)

    for bad_id in ("../escape", "a/b", "", "..", ".hidden"):
        with pytest.raises(BackupError) as exc_info:
            mgr.get_backup(bad_id)
        assert exc_info.value.code == "invalid_backup_id"

    with pytest.raises(BackupError) as exc_info:
        mgr.create_backup(include_paths=["../outside.db"])
    assert exc_info.value.code == "invalid_path"

    m = mgr.create_backup()
    manifest_path = mgr.backup_root / m.backup_id / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["databases"][0]["rel_path"] = "../../evil.db"
    atomic_write_json(manifest_path, data)
    report = mgr.verify_backup(m.backup_id)
    assert report.ok is False
    assert any("escapes base directory" in err for err in report.errors)

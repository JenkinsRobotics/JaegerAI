"""Tests for online WAL-safe SQLite portable backup exporter, verifier, and dry-run restore."""

from __future__ import annotations

import json
import sqlite3
import tarfile
import zipfile
from pathlib import Path

import pytest
from jaeger_gateway.portable_backup import (
    PORTABLE_MANIFEST_NAME,
    PortableBackupError,
    PortableBackupPolicy,
    PortableBackupService,
    restore_portable_archive,
    verify_portable_archive,
)


def _create_wal_db(db_path: Path, rows: list[tuple[str, str]]) -> sqlite3.Connection:
    """Create a WAL-mode SQLite DB and return an open connection holding live WAL frames."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA wal_autocheckpoint=0;")  # keep committed rows in WAL to prove online backup captures WAL!
    conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    conn.executemany("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", rows)
    conn.commit()
    return conn


def _read_kv(db_path: Path) -> dict[str, str]:
    conn = sqlite3.connect(str(db_path))
    try:
        return {str(k): str(v) for k, v in conn.execute("SELECT k, v FROM kv ORDER BY k").fetchall()}
    finally:
        conn.close()


def test_manual_only_policy_blocks_automatic_schedule_and_pruning(tmp_path: Path) -> None:
    policy = PortableBackupPolicy()
    assert policy.automatic_nightly_enabled is False
    assert policy.retention_pruning_enabled is False

    with pytest.raises(PortableBackupError) as exc1:
        PortableBackupService(tmp_path, policy=PortableBackupPolicy(automatic_nightly_enabled=True))
    assert exc1.value.code == "automation_disabled"

    with pytest.raises(PortableBackupError) as exc2:
        PortableBackupService(tmp_path, policy=PortableBackupPolicy(retention_pruning_enabled=True))
    assert exc2.value.code == "automation_disabled"


@pytest.mark.parametrize("archive_format,ext", [("tar.gz", ".tar.gz"), ("zip", ".zip")])
def test_online_wal_backup_verify_and_dry_run_restore(tmp_path: Path, archive_format: str, ext: str) -> None:
    state_dir = tmp_path / "state"
    db_path = state_dir / "gateway.sqlite3"
    live_conn = _create_wal_db(db_path, [("k1", "alpha"), ("k2", "beta")])
    try:
        # Also include a safe config file and a secret file (secret must be excluded!)
        (state_dir / "identity.json").write_text('{"owner": "local"}\n', encoding="utf-8")
        (state_dir / ".env").write_text("SECRET_KEY=topsecret\n", encoding="utf-8")

        archive_path = tmp_path / "exports" / f"snapshot{ext}"
        svc = PortableBackupService(state_dir)
        export_res = svc.export_archive(
            archive_path,
            archive_format=archive_format,
            label="manual-pre-upgrade",
            include_extra_paths=["identity.json"],
        )
        assert Path(export_res.archive_path).is_file()
        assert export_res.manifest.archive_format == archive_format
        assert export_res.manifest.automatic_nightly_enabled is False
        assert export_res.manifest.retention_pruning_enabled is False
        rels = {e.rel_path for e in export_res.manifest.entries}
        assert rels == {"gateway.sqlite3", "identity.json"}
        assert ".env" not in rels

        # Verify archive manifest + SHA-256 + SQLite PRAGMA integrity_check
        verify = verify_portable_archive(archive_path)
        assert verify.ok is True
        assert verify.checked_entries == 2
        assert verify.errors == ()

        # Dry-run restore (default dry_run=True) MUST NOT touch restore_dir!
        restore_dir = tmp_path / "restored"
        dry = restore_portable_archive(archive_path, restore_dir)
        assert dry.dry_run is True
        assert dry.ok is True
        assert set(dry.planned_files) == {"gateway.sqlite3", "identity.json"}
        assert dry.would_overwrite == ()
        assert dry.restored_files == ()
        assert not restore_dir.exists()

        # Real restore into fresh directory
        applied = restore_portable_archive(archive_path, restore_dir, dry_run=False)
        assert applied.ok is True
        assert applied.dry_run is False
        assert set(applied.restored_files) == {"gateway.sqlite3", "identity.json"}
        assert _read_kv(restore_dir / "gateway.sqlite3") == {"k1": "alpha", "k2": "beta"}
        assert json.loads((restore_dir / "identity.json").read_text(encoding="utf-8")) == {"owner": "local"}

        # Re-restoring without overwrite=True must refuse cleanly
        refused = restore_portable_archive(archive_path, restore_dir, dry_run=False, overwrite=False)
        assert refused.ok is False
        assert set(refused.would_overwrite) == {"gateway.sqlite3", "identity.json"}

        # Overwrite=True succeeds and produces a pre-restore safety archive
        overwritten = restore_portable_archive(archive_path, restore_dir, dry_run=False, overwrite=True)
        assert overwritten.ok is True
        assert overwritten.safety_archive_path is not None
        assert Path(overwritten.safety_archive_path).is_file()
    finally:
        live_conn.close()


def test_secret_extra_path_rejected_fail_closed(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    conn = _create_wal_db(state_dir / "gateway.sqlite3", [("a", "1")])
    conn.close()
    (state_dir / "api_secret.json").write_text('{"key": "123"}', encoding="utf-8")

    with pytest.raises(PortableBackupError) as exc:
        PortableBackupService(state_dir).export_archive(
            tmp_path / "out.tar.gz", include_extra_paths=["api_secret.json"]
        )
    assert exc.value.code == "secret_excluded"


def test_tampered_archive_and_traversal_rejected_fail_closed(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    conn = _create_wal_db(state_dir / "gateway.sqlite3", [("k", "v")])
    conn.close()
    (state_dir / "notes.md").write_text("original content\n", encoding="utf-8")

    arch = tmp_path / "good.zip"
    PortableBackupService(state_dir).export_archive(arch, archive_format="zip", include_extra_paths=["notes.md"])

    # 1. Tamper with a payload file inside the zip
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(arch, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "payload/notes.md":
                data = b"tampered content\n"
            zout.writestr(info, data)

    v_tampered = verify_portable_archive(tampered)
    assert v_tampered.ok is False
    assert any("SHA-256 mismatch" in e for e in v_tampered.errors)

    r_tampered = restore_portable_archive(tampered, tmp_path / "should_not_exist", dry_run=False)
    assert r_tampered.ok is False
    assert not (tmp_path / "should_not_exist").exists()

    # 2. Malicious tar.gz with path traversal must fail closed
    evil_tar = tmp_path / "evil.tar.gz"
    dummy = tmp_path / "dummy.txt"
    dummy.write_text("evil", encoding="utf-8")
    with tarfile.open(evil_tar, "w:gz") as tf:
        tf.add(dummy, arcname="../escaped.txt")
        tf.add(dummy, arcname=PORTABLE_MANIFEST_NAME)

    v_evil = verify_portable_archive(evil_tar)
    assert v_evil.ok is False
    assert any("Unsafe archive member path" in e for e in v_evil.errors)

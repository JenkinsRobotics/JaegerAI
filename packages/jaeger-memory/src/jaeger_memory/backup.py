"""Atomic online SQLite backup, integrity verification, retention pruning, and safe restore.

Uses sqlite3.Connection.backup() so live WAL-mode databases can be snapshotted
without stopping the gateway or corrupting in-flight transactions. Staging uses
temporary files + fsync + os.replace so partial writes never become visible.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

logger = logging.getLogger(__name__)

SQLITE_MAGIC = b"SQLite format 3\x00"
MANIFEST_FILENAME = "manifest.json"
DEFAULT_EXTENSIONS: tuple[str, ...] = (".db", ".sqlite", ".sqlite3")
_SKIP_DIR_NAMES = frozenset({
    ".git",
    "__pycache__",
    "node_modules",
    "worktrees",
    "venv",
    "venvs",
    ".venv",
    "cache",
    "skill-scan-cache",
    "logs",
    "tmp",
    "media",
    "uploads",
    "attachments",
    "avatars",
    "deck-wallpapers",
    "models",
    "minecraft-server",
    "ide-dist",
    "searxng",
    "apps",
    "releases",
    "shadow_checkpoints",
    "studio-backups",
    "agent-undo-trash",
    "archive",
    "offload",
    "video-intake",
    "scratch",
})
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class BackupError(RuntimeError):
    """Structured error raised for backup, verification, or restore failures."""

    def __init__(self, message: str, *, code: str = "backup_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DatabaseBackupEntry:
    """Metadata and integrity status for one backed-up SQLite database."""

    rel_path: str
    size_bytes: int
    sha256: str
    integrity_ok: bool
    integrity_detail: str
    journal_mode: str
    table_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "integrity_ok": self.integrity_ok,
            "integrity_detail": self.integrity_detail,
            "journal_mode": self.journal_mode,
            "table_count": self.table_count,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DatabaseBackupEntry:
        return cls(
            rel_path=str(data["rel_path"]),
            size_bytes=int(data["size_bytes"]),
            sha256=str(data["sha256"]),
            integrity_ok=bool(data.get("integrity_ok", False)),
            integrity_detail=str(data.get("integrity_detail", "")),
            journal_mode=str(data.get("journal_mode", "")),
            table_count=int(data.get("table_count", 0)),
        )


@dataclass(frozen=True)
class BackupManifest:
    """Self-describing manifest for a state-directory SQLite backup snapshot."""

    backup_id: str
    created_at: str
    label: str
    source_dir: str
    databases: tuple[DatabaseBackupEntry, ...]
    total_bytes: int
    verified: bool
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "backup_id": self.backup_id,
            "created_at": self.created_at,
            "label": self.label,
            "source_dir": self.source_dir,
            "total_bytes": self.total_bytes,
            "verified": self.verified,
            "databases": [entry.to_dict() for entry in self.databases],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BackupManifest:
        entries = tuple(DatabaseBackupEntry.from_dict(item) for item in data.get("databases", []))
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            backup_id=str(data["backup_id"]),
            created_at=str(data["created_at"]),
            label=str(data.get("label", "")),
            source_dir=str(data.get("source_dir", "")),
            databases=entries,
            total_bytes=int(data.get("total_bytes", sum(e.size_bytes for e in entries))),
            verified=bool(data.get("verified", False)),
        )


@dataclass(frozen=True)
class VerifyReport:
    """Result of verifying a backup SHA-256 digest set and SQLite integrity."""

    backup_id: str
    backup_dir: str
    ok: bool
    checked_count: int
    errors: tuple[str, ...]
    entries: tuple[DatabaseBackupEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "backup_id": self.backup_id,
            "backup_dir": self.backup_dir,
            "ok": self.ok,
            "checked_count": self.checked_count,
            "errors": list(self.errors),
            "entries": [entry.to_dict() for entry in self.entries],
        }


@dataclass(frozen=True)
class RestoreReport:
    """Result of restoring a verified backup snapshot into a target directory."""

    backup_id: str
    target_dir: str
    restored_paths: tuple[str, ...]
    safety_backup_id: str | None
    verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "backup_id": self.backup_id,
            "target_dir": self.target_dir,
            "restored_paths": list(self.restored_paths),
            "safety_backup_id": self.safety_backup_id,
            "verified": self.verified,
        }


@dataclass(frozen=True)
class PruneReport:
    """Result of pruning old backup snapshots."""

    kept_ids: tuple[str, ...]
    removed_ids: tuple[str, ...]
    freed_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "kept_ids": list(self.kept_ids),
            "removed_ids": list(self.removed_ids),
            "freed_bytes": self.freed_bytes,
        }


def _restrict_file_mode(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(path, 0o600)
    except OSError as exc:
        logger.debug("Could not chmod %s to 0600: %s", path, exc)


def _fsync_file(path: Path) -> None:
    with open(path, "rb") as handle:
        os.fsync(handle.fileno())


def _safe_resolve_under(base: Path, rel_path: str) -> Path:
    if not rel_path or rel_path.startswith(("/", "\\")):
        raise BackupError(f"Unsafe relative path: {rel_path!r}", code="invalid_path")
    base_resolved = base.resolve()
    candidate = (base_resolved / rel_path).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise BackupError(f"Path escapes base directory: {rel_path!r}", code="invalid_path") from exc
    return candidate


def _validate_backup_id(backup_id: str) -> str:
    cleaned = str(backup_id or "").strip()
    if not cleaned or not _SAFE_ID_RE.match(cleaned) or ".." in cleaned:
        raise BackupError(f"Invalid backup_id: {backup_id!r}", code="invalid_backup_id")
    return cleaned


def is_sqlite_file(path: Path) -> bool:
    """Return True if path is an existing regular file with the SQLite 3 header."""
    if not path.is_file():
        return False
    try:
        with open(path, "rb") as handle:
            return handle.read(len(SQLITE_MAGIC)) == SQLITE_MAGIC
    except OSError as exc:
        logger.debug("Unable to read header of %s: %s", path, exc)
        return False


def sha256_file(path: Path) -> str:
    """Compute the lowercase hex SHA-256 digest of path."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write payload as UTF-8 JSON to path using temp + fsync + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        with open(tmp_path, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        _restrict_file_mode(tmp_path)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def verify_sqlite_integrity(
    db_path: Path | str,
    *,
    full: bool = True,
    timeout_s: float = 30.0,
) -> tuple[bool, str, str, int]:
    """Verify SQLite integrity on db_path.

    Returns (ok, detail, journal_mode, table_count).
    """
    target = Path(db_path)
    if not target.is_file():
        return False, f"file not found: {target}", "", 0
    if not is_sqlite_file(target):
        return False, "not a valid SQLite 3 database header", "", 0

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True, timeout=timeout_s)
        pragma = "PRAGMA integrity_check" if full else "PRAGMA quick_check"
        rows = [str(row[0]) for row in conn.execute(pragma).fetchall()]
        ok = len(rows) == 1 and rows[0].lower() == "ok"
        detail = rows[0] if rows else "empty integrity_check result"
        if not ok and len(rows) > 1:
            detail = "; ".join(rows[:5])
        jm_row = conn.execute("PRAGMA journal_mode").fetchone()
        journal_mode = str(jm_row[0]).lower() if jm_row else ""
        tc_row = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()
        table_count = int(tc_row[0]) if tc_row else 0
        return ok, detail, journal_mode, table_count
    except sqlite3.DatabaseError as exc:
        return False, f"sqlite error: {exc}", "", 0
    finally:
        if conn is not None:
            conn.close()


def backup_sqlite_file(
    src_db: Path | str,
    dst_db: Path | str,
    *,
    rel_path: str | None = None,
    pages_per_step: int = 250,
    timeout_s: float = 30.0,
    verify: bool = True,
) -> DatabaseBackupEntry:
    """Create an atomic, WAL-safe online SQLite backup from src_db to dst_db."""
    src = Path(src_db)
    dst = Path(dst_db)
    if not is_sqlite_file(src):
        raise BackupError(f"Source is not a valid SQLite database: {src}", code="invalid_source")

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.parent / f".{dst.name}.{uuid.uuid4().hex}.tmp"
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(str(src), timeout=timeout_s)
        dst_conn = sqlite3.connect(str(tmp_dst), timeout=timeout_s)
        src_conn.backup(dst_conn, pages=pages_per_step)
        dst_conn.commit()
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None

        _fsync_file(tmp_dst)
        _restrict_file_mode(tmp_dst)

        if verify:
            ok, detail, journal_mode, table_count = verify_sqlite_integrity(tmp_dst, full=True, timeout_s=timeout_s)
            if not ok:
                raise BackupError(
                    f"Backed-up SQLite file failed integrity check ({src.name}): {detail}",
                    code="integrity_failed",
                )
        else:
            ok, detail, journal_mode, table_count = True, "skipped", "", 0

        digest = sha256_file(tmp_dst)
        size_bytes = tmp_dst.stat().st_size
        os.replace(tmp_dst, dst)
        return DatabaseBackupEntry(
            rel_path=rel_path or dst.name,
            size_bytes=size_bytes,
            sha256=digest,
            integrity_ok=ok,
            integrity_detail=detail,
            journal_mode=journal_mode,
            table_count=table_count,
        )
    except Exception:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()
        tmp_dst.unlink(missing_ok=True)
        for sidecar in (f"{tmp_dst}-wal", f"{tmp_dst}-shm"):
            Path(sidecar).unlink(missing_ok=True)
        raise


def _remove_sqlite_sidecars(db_path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError as exc:
                logger.debug("Skipping stat for %s: %s", name, exc)
    return total


class SqliteBackupManager:
    """Manage atomic multi-DB SQLite snapshots under a Jaeger state directory."""

    def __init__(
        self,
        state_dir: Path | str,
        backup_root: Path | str | None = None,
        *,
        extensions: tuple[str, ...] = DEFAULT_EXTENSIONS,
    ) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.backup_root = (
            Path(backup_root).resolve()
            if backup_root is not None
            else (self.state_dir / "backups").resolve()
        )
        self.extensions = tuple(ext.lower() for ext in extensions)

    def discover_databases(self, include_paths: Sequence[str] | None = None) -> list[Path]:
        """Discover valid SQLite database files inside self.state_dir."""
        if include_paths is not None:
            selected: list[Path] = []
            for rel in include_paths:
                candidate = _safe_resolve_under(self.state_dir, rel)
                if not is_sqlite_file(candidate):
                    raise BackupError(f"Requested path is not a SQLite database: {rel}", code="invalid_source")
                selected.append(candidate)
            return sorted(set(selected))

        if not self.state_dir.exists():
            return []

        found: list[Path] = []
        for root, dirnames, filenames in os.walk(self.state_dir):
            root_path = Path(root).resolve()
            dirnames[:] = [
                d
                for d in dirnames
                if d not in _SKIP_DIR_NAMES
                and not d.startswith(".staging-")
                and (root_path / d).resolve() != self.backup_root
            ]
            for fname in filenames:
                if fname.startswith(".") or fname.endswith(("-wal", "-shm", "-journal", ".tmp")):
                    continue
                if not fname.lower().endswith(self.extensions):
                    continue
                candidate = root_path / fname
                if is_sqlite_file(candidate):
                    found.append(candidate)
        return sorted(found)

    def create_backup(
        self,
        *,
        label: str = "",
        include_paths: Sequence[str] | None = None,
        verify: bool = True,
    ) -> BackupManifest:
        """Snapshot all discovered SQLite databases into a new verified backup directory."""
        databases = self.discover_databases(include_paths=include_paths)
        if not databases:
            raise BackupError(f"No SQLite databases found under {self.state_dir}", code="no_databases")

        self.backup_root.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        backup_id = f"bkp-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        staging_dir = self.backup_root / f".staging-{backup_id}"
        final_dir = self.backup_root / backup_id
        db_root = staging_dir / "databases"

        try:
            db_root.mkdir(parents=True, exist_ok=True)
            entries: list[DatabaseBackupEntry] = []
            for src_db in databases:
                rel_posix = src_db.resolve().relative_to(self.state_dir).as_posix()
                dst_db = _safe_resolve_under(db_root, rel_posix)
                entry = backup_sqlite_file(src_db, dst_db, rel_path=rel_posix, verify=verify)
                entries.append(entry)

            manifest = BackupManifest(
                backup_id=backup_id,
                created_at=now.isoformat().replace("+00:00", "Z"),
                label=str(label or "").strip(),
                source_dir=str(self.state_dir),
                databases=tuple(entries),
                total_bytes=sum(e.size_bytes for e in entries),
                verified=verify and all(e.integrity_ok for e in entries),
            )
            atomic_write_json(staging_dir / MANIFEST_FILENAME, manifest.to_dict())
            os.replace(staging_dir, final_dir)
            return manifest
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise

    def list_backups(self) -> list[BackupManifest]:
        """List all backup snapshots under self.backup_root, newest first."""
        if not self.backup_root.is_dir():
            return []
        manifests: list[BackupManifest] = []
        for child in self.backup_root.iterdir():
            if not child.is_dir() or child.name.startswith("."):
                continue
            manifest_path = child / MANIFEST_FILENAME
            if not manifest_path.is_file():
                continue
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifests.append(BackupManifest.from_dict(raw))
            except (OSError, ValueError, KeyError) as exc:
                logger.warning("Skipping unreadable backup manifest %s: %s", manifest_path, exc)
        manifests.sort(key=lambda m: (m.created_at, m.backup_id), reverse=True)
        return manifests

    def get_backup(self, backup_id: str) -> BackupManifest:
        """Load the manifest for backup_id."""
        bid = _validate_backup_id(backup_id)
        manifest_path = _safe_resolve_under(self.backup_root, f"{bid}/{MANIFEST_FILENAME}")
        if not manifest_path.is_file():
            raise BackupError(f"Backup not found: {bid}", code="not_found")
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            return BackupManifest.from_dict(raw)
        except (OSError, ValueError, KeyError) as exc:
            raise BackupError(f"Corrupt manifest for {bid}: {exc}", code="corrupt_manifest") from exc

    def verify_backup(self, backup_id: str, *, full: bool = True) -> VerifyReport:
        """Verify every database in backup_id against its manifest SHA-256 and SQLite integrity."""
        bid = _validate_backup_id(backup_id)
        manifest = self.get_backup(bid)
        backup_dir = _safe_resolve_under(self.backup_root, bid)
        db_root = backup_dir / "databases"

        errors: list[str] = []
        checked_entries: list[DatabaseBackupEntry] = []
        for expected in manifest.databases:
            try:
                db_file = _safe_resolve_under(db_root, expected.rel_path)
            except BackupError as exc:
                errors.append(f"{expected.rel_path}: {exc}")
                continue
            if not db_file.is_file():
                errors.append(f"{expected.rel_path}: missing database file")
                continue
            actual_size = db_file.stat().st_size
            actual_sha = sha256_file(db_file)
            if actual_size != expected.size_bytes:
                errors.append(
                    f"{expected.rel_path}: size mismatch (expected {expected.size_bytes}, got {actual_size})"
                )
            if actual_sha != expected.sha256:
                errors.append(f"{expected.rel_path}: sha256 mismatch")
            ok, detail, journal_mode, table_count = verify_sqlite_integrity(db_file, full=full)
            if not ok:
                errors.append(f"{expected.rel_path}: integrity failed ({detail})")
            checked_entries.append(
                DatabaseBackupEntry(
                    rel_path=expected.rel_path,
                    size_bytes=actual_size,
                    sha256=actual_sha,
                    integrity_ok=ok,
                    integrity_detail=detail,
                    journal_mode=journal_mode,
                    table_count=table_count,
                )
            )

        return VerifyReport(
            backup_id=bid,
            backup_dir=str(backup_dir),
            ok=len(errors) == 0 and len(checked_entries) == len(manifest.databases),
            checked_count=len(checked_entries),
            errors=tuple(errors),
            entries=tuple(checked_entries),
        )

    def restore_backup(
        self,
        backup_id: str,
        *,
        target_dir: Path | str | None = None,
        create_safety_backup: bool = True,
        verify_first: bool = True,
    ) -> RestoreReport:
        """Atomically restore backup_id into target_dir (default: self.state_dir)."""
        bid = _validate_backup_id(backup_id)
        manifest = self.get_backup(bid)
        if verify_first:
            report = self.verify_backup(bid, full=True)
            if not report.ok:
                raise BackupError(
                    f"Backup {bid} failed verification: {'; '.join(report.errors)}",
                    code="corrupt_backup",
                )

        dest_root = Path(target_dir).resolve() if target_dir is not None else self.state_dir
        dest_root.mkdir(parents=True, exist_ok=True)

        safety_backup_id: str | None = None
        if create_safety_backup:
            safety_mgr = (
                self
                if dest_root == self.state_dir
                else SqliteBackupManager(dest_root, self.backup_root, extensions=self.extensions)
            )
            if safety_mgr.discover_databases():
                safety_manifest = safety_mgr.create_backup(label=f"pre-restore:{bid}", verify=True)
                safety_backup_id = safety_manifest.backup_id

        db_root = _safe_resolve_under(self.backup_root, f"{bid}/databases")
        restored: list[str] = []
        for entry in manifest.databases:
            src_db = _safe_resolve_under(db_root, entry.rel_path)
            dst_db = _safe_resolve_under(dest_root, entry.rel_path)
            dst_db.parent.mkdir(parents=True, exist_ok=True)
            _remove_sqlite_sidecars(dst_db)
            backup_sqlite_file(src_db, dst_db, rel_path=entry.rel_path, verify=True)
            _remove_sqlite_sidecars(dst_db)
            restored.append(entry.rel_path)

        return RestoreReport(
            backup_id=bid,
            target_dir=str(dest_root),
            restored_paths=tuple(restored),
            safety_backup_id=safety_backup_id,
            verified=True,
        )

    def prune_backups(
        self,
        *,
        keep_last: int = 10,
        keep_labels: Sequence[str] = (),
    ) -> PruneReport:
        """Delete older backup snapshots while retaining the newest keep_last and pinned labels."""
        if keep_last < 0:
            raise BackupError("keep_last must be >= 0", code="invalid_argument")
        pinned = {lbl.strip() for lbl in keep_labels if lbl and lbl.strip()}
        manifests = self.list_backups()

        kept: list[str] = []
        removed: list[str] = []
        freed = 0
        for idx, manifest in enumerate(manifests):
            if idx < keep_last or (manifest.label and manifest.label in pinned):
                kept.append(manifest.backup_id)
                continue
            target = _safe_resolve_under(self.backup_root, manifest.backup_id)
            if target.is_dir():
                freed += _dir_size_bytes(target)
                shutil.rmtree(target)
                removed.append(manifest.backup_id)

        return PruneReport(
            kept_ids=tuple(kept),
            removed_ids=tuple(removed),
            freed_bytes=freed,
        )

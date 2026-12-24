"""Online WAL-safe SQLite backup & portable tar.gz/zip archive exporter and restore verifier.

Guarantees:
- Uses `sqlite3.Connection.backup()` via `jaeger_memory.backup.backup_sqlite_file` for
  online WAL-safe snapshots without stopping the Gateway.
- Exports self-contained `.tar.gz` or `.zip` archives with a SHA-256 manifest.
- Rejects path traversal/symlinks, verifies SHA-256 digests, and runs SQLite
  `PRAGMA integrity_check` on every database inside the archive.
- Supports dry-run restore (`dry_run=True` default) with zero mutations to `target_dir`.
- Strictly opt-in manual trigger: automatic nightly scheduling and retention pruning are
  disabled by default.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tarfile
import tempfile
import uuid
import zipfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jaeger_memory.backup import (
    BackupError,
    backup_sqlite_file,
    is_sqlite_file,
    sha256_file,
    verify_sqlite_integrity,
)

logger = logging.getLogger(__name__)

PORTABLE_MANIFEST_NAME = "portable_manifest.json"
SUPPORTED_ARCHIVE_FORMATS = frozenset({"tar.gz", "zip"})
_DEFAULT_SQLITE_EXTS = (".db", ".sqlite", ".sqlite3")
_SKIP_DIRS = frozenset({
    ".git", "__pycache__", "node_modules", "venv", ".venv", "worktrees",
    "backups", "cache", "logs", "tmp", "models", "media", "uploads", "scratch",
})
_SECRET_FILE_RE = re.compile(
    r"(?:^\.env(?:\..+)?$|token|secret|key|credential|password|passwd|oauth|\.pem$|\.p12$|\.pfx$)",
    re.IGNORECASE,
)


class PortableBackupError(RuntimeError):
    """Structured error for portable backup export, verification, or restore."""

    def __init__(self, message: str, *, code: str = "portable_backup_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PortableBackupPolicy:
    """Explicit opt-in policy. Automatic nightly schedules and pruning default to OFF."""

    automatic_nightly_enabled: bool = False
    retention_pruning_enabled: bool = False
    exclude_secrets: bool = True

    def assert_manual_only(self) -> None:
        if self.automatic_nightly_enabled or self.retention_pruning_enabled:
            raise PortableBackupError(
                "Automatic nightly backups and retention pruning are disabled by policy; use explicit manual trigger.",
                code="automation_disabled",
            )


@dataclass(frozen=True)
class ArchiveEntry:
    """One file or SQLite snapshot recorded inside a portable archive manifest."""

    rel_path: str
    kind: str
    size_bytes: int
    sha256: str
    integrity_ok: bool
    table_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArchiveEntry:
        return cls(
            rel_path=str(data["rel_path"]), kind=str(data["kind"]), size_bytes=int(data["size_bytes"]),
            sha256=str(data["sha256"]), integrity_ok=bool(data.get("integrity_ok", False)),
            table_count=int(data.get("table_count", 0)),
        )


@dataclass(frozen=True)
class PortableBackupManifest:
    """Manifest embedded in every portable `.tar.gz` or `.zip` backup archive."""

    backup_id: str
    created_at: str
    archive_format: str
    label: str
    entries: tuple[ArchiveEntry, ...]
    total_bytes: int
    automatic_nightly_enabled: bool = False
    retention_pruning_enabled: bool = False
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["entries"] = [e.to_dict() for e in self.entries]
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PortableBackupManifest:
        entries = tuple(ArchiveEntry.from_dict(item) for item in data.get("entries", []))
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            backup_id=str(data["backup_id"]), created_at=str(data["created_at"]),
            archive_format=str(data.get("archive_format", "tar.gz")), label=str(data.get("label", "")),
            entries=entries, total_bytes=int(data.get("total_bytes", sum(e.size_bytes for e in entries))),
            automatic_nightly_enabled=bool(data.get("automatic_nightly_enabled", False)),
            retention_pruning_enabled=bool(data.get("retention_pruning_enabled", False)),
        )


@dataclass(frozen=True)
class ExportResult:
    """Result returned by exporting a portable backup archive."""

    archive_path: str
    archive_sha256: str
    archive_bytes: int
    manifest: PortableBackupManifest

    def to_dict(self) -> dict[str, Any]:
        return {
            "archive_path": self.archive_path, "archive_sha256": self.archive_sha256,
            "archive_bytes": self.archive_bytes, "manifest": self.manifest.to_dict(),
        }


@dataclass(frozen=True)
class ArchiveVerificationReport:
    """Result of verifying a portable backup archive's manifest, SHA-256 digests, and SQLite DBs."""

    archive_path: str
    ok: bool
    checked_entries: int
    errors: tuple[str, ...]
    manifest: PortableBackupManifest | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "archive_path": self.archive_path, "ok": self.ok, "checked_entries": self.checked_entries,
            "errors": list(self.errors), "manifest": self.manifest.to_dict() if self.manifest else None,
        }


@dataclass(frozen=True)
class PortableRestoreReport:
    """Result of a dry-run or applied restore from a portable archive."""

    archive_path: str
    target_dir: str
    dry_run: bool
    ok: bool
    planned_files: tuple[str, ...]
    would_overwrite: tuple[str, ...]
    restored_files: tuple[str, ...]
    safety_archive_path: str | None = None
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("planned_files", "would_overwrite", "restored_files", "errors"):
            d[k] = list(d[k])
        return d


def _safe_rel(base: Path, rel: str) -> Path:
    if not rel or rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
        raise PortableBackupError(f"Unsafe archive member path: {rel!r}", code="unsafe_path")
    base_res = base.resolve()
    target = (base_res / rel).resolve()
    try:
        target.relative_to(base_res)
    except ValueError as exc:
        raise PortableBackupError(f"Archive path escapes root: {rel!r}", code="unsafe_path") from exc
    return target


def _is_secret_rel(rel: str) -> bool:
    return any(_SECRET_FILE_RE.search(part) for part in Path(rel).parts)


def _detect_archive_format(path: Path) -> str:
    low = path.name.lower()
    if low.endswith(".zip"):
        return "zip"
    if low.endswith((".tar.gz", ".tgz")):
        return "tar.gz"
    raise PortableBackupError(f"Unsupported archive extension: {path.name}", code="invalid_format")


def _discover_state_files(
    state_dir: Path, *, include_extra_paths: Sequence[str] | None, exclude_secrets: bool,
) -> tuple[list[Path], list[Path]]:
    dbs, extras = [], []
    for root, dirnames, filenames in os.walk(state_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".staging-"))
        root_p = Path(root)
        for fname in sorted(filenames):
            if fname.startswith(".") or fname.endswith(("-wal", "-shm", "-journal", ".tmp")):
                continue
            cand = root_p / fname
            rel = cand.relative_to(state_dir).as_posix()
            if exclude_secrets and _is_secret_rel(rel):
                continue
            if fname.lower().endswith(_DEFAULT_SQLITE_EXTS) and is_sqlite_file(cand):
                dbs.append(cand)
    for rel in include_extra_paths or ():
        cand = _safe_rel(state_dir, rel)
        if not cand.is_file():
            raise PortableBackupError(f"Requested extra file not found: {rel}", code="missing_file")
        if exclude_secrets and _is_secret_rel(rel):
            raise PortableBackupError(f"Refusing to include secret file in backup: {rel}", code="secret_excluded")
        if cand not in dbs and cand not in extras:
            extras.append(cand)
    return sorted(set(dbs)), sorted(set(extras))


def _write_archive(
    staging_dir: Path,
    output_path: Path,
    archive_format: str,
    rel_members: Sequence[str],
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = output_path.parent / f".{output_path.name}.{uuid.uuid4().hex}.tmp"
    files = [(_safe_rel(staging_dir, rel), rel) for rel in sorted(rel_members)]
    try:
        if archive_format == "tar.gz":
            with tarfile.open(tmp_out, mode="w:gz") as tf:
                for fpath, arcname in files:
                    tf.add(fpath, arcname=arcname, recursive=False)
        else:
            with zipfile.ZipFile(tmp_out, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                for fpath, arcname in files:
                    zf.write(fpath, arcname=arcname)
        with open(tmp_out, "rb") as handle:
            os.fsync(handle.fileno())
        if os.name != "nt":
            os.chmod(tmp_out, 0o600)
        os.replace(tmp_out, output_path)
    except Exception:
        tmp_out.unlink(missing_ok=True)
        raise


def _extract_tar(archive_path: Path, dest_dir: Path) -> None:
    try:
        with tarfile.open(archive_path, mode="r:gz") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk() or member.isdev():
                    raise PortableBackupError(f"Forbidden link/device in archive: {member.name}", code="unsafe_member")
                if not member.isfile():
                    continue
                target = _safe_rel(dest_dir, member.name)
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    with src, open(target, "wb") as out:
                        shutil.copyfileobj(src, out)
    except (tarfile.TarError, OSError) as exc:
        raise PortableBackupError(f"Corrupt tar.gz archive: {exc}", code="corrupt_archive") from exc


def _extract_zip(archive_path: Path, dest_dir: Path) -> None:
    try:
        with zipfile.ZipFile(archive_path, mode="r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    raise PortableBackupError(f"Forbidden symlink in zip archive: {info.filename}", code="unsafe_member")
                target = _safe_rel(dest_dir, info.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
    except (zipfile.BadZipFile, OSError) as exc:
        raise PortableBackupError(f"Corrupt zip archive: {exc}", code="corrupt_archive") from exc


def _safe_extract_archive(archive_path: Path, dest_dir: Path) -> str:
    fmt = _detect_archive_format(archive_path)
    (_extract_tar if fmt == "tar.gz" else _extract_zip)(archive_path, dest_dir)
    return fmt


def _verify_extracted_dir(archive_path: Path, extract_dir: Path) -> ArchiveVerificationReport:
    manifest_file = extract_dir / PORTABLE_MANIFEST_NAME
    if not manifest_file.is_file():
        return ArchiveVerificationReport(str(archive_path), False, 0, ("Missing portable_manifest.json",), None)
    try:
        manifest = PortableBackupManifest.from_dict(json.loads(manifest_file.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return ArchiveVerificationReport(str(archive_path), False, 0, (f"Invalid manifest JSON: {exc}",), None)
    # Snapshot extracted file list BEFORE opening SQLite DBs (WAL-mode DBs may materialize -shm/-wal on open).
    actual_rels = {p.relative_to(extract_dir).as_posix() for p in extract_dir.rglob("*") if p.is_file()}
    errors: list[str] = []
    expected_rels: set[str] = {PORTABLE_MANIFEST_NAME}
    for entry in manifest.entries:
        rel_payload = f"payload/{entry.rel_path}"
        expected_rels.add(rel_payload)
        fpath = _safe_rel(extract_dir, rel_payload)
        if not fpath.is_file():
            errors.append(f"Missing payload file: {entry.rel_path}")
            continue
        if fpath.stat().st_size != entry.size_bytes:
            errors.append(f"Size mismatch for {entry.rel_path}")
        if sha256_file(fpath) != entry.sha256:
            errors.append(f"SHA-256 mismatch for {entry.rel_path}")
        if entry.kind == "sqlite":
            ok, detail, _, _ = verify_sqlite_integrity(fpath, full=True)
            if not ok:
                errors.append(f"SQLite integrity failed for {entry.rel_path}: {detail}")
    for extra in sorted(actual_rels - expected_rels):
        errors.append(f"Unexpected unmanifested file in archive: {extra}")
    return ArchiveVerificationReport(str(archive_path), len(errors) == 0, len(manifest.entries), tuple(errors), manifest)


class PortableBackupService:
    """Manual-trigger online WAL-safe backup archive exporter, verifier, and restorer."""

    def __init__(self, state_dir: Path | str, *, policy: PortableBackupPolicy | None = None) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.policy = policy or PortableBackupPolicy()
        self.policy.assert_manual_only()

    def export_archive(
        self, output_path: Path | str, *, archive_format: str = "tar.gz",
        label: str = "", include_extra_paths: Sequence[str] | None = None,
    ) -> ExportResult:
        """Create an online WAL-safe portable backup archive (`.tar.gz` or `.zip`)."""
        self.policy.assert_manual_only()
        if archive_format not in SUPPORTED_ARCHIVE_FORMATS:
            raise PortableBackupError(f"Unsupported format {archive_format!r}; use 'tar.gz' or 'zip'", code="invalid_format")
        if not self.state_dir.is_dir():
            raise PortableBackupError(f"State directory does not exist: {self.state_dir}", code="missing_state_dir")
        dbs, extras = _discover_state_files(
            self.state_dir, include_extra_paths=include_extra_paths, exclude_secrets=self.policy.exclude_secrets
        )
        if not dbs and not extras:
            raise PortableBackupError(f"No SQLite databases or eligible files found in {self.state_dir}", code="empty_backup")

        now = datetime.now(UTC)
        backup_id = f"pbkp-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        out_path = Path(output_path).resolve()
        with tempfile.TemporaryDirectory(prefix="jaeger_portable_export_") as tmp:
            staging = Path(tmp)
            payload_root = staging / "payload"
            payload_root.mkdir(parents=True, exist_ok=True)
            entries: list[ArchiveEntry] = []
            for db_path in dbs:
                rel = db_path.resolve().relative_to(self.state_dir).as_posix()
                try:
                    db_entry = backup_sqlite_file(db_path, _safe_rel(payload_root, rel), rel_path=rel, verify=True)
                except BackupError as exc:
                    raise PortableBackupError(str(exc), code=exc.code) from exc
                entries.append(ArchiveEntry(rel, "sqlite", db_entry.size_bytes, db_entry.sha256, db_entry.integrity_ok, db_entry.table_count))
            for extra_path in extras:
                rel = extra_path.resolve().relative_to(self.state_dir).as_posix()
                dst = _safe_rel(payload_root, rel)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(extra_path, dst)
                entries.append(ArchiveEntry(rel, "file", dst.stat().st_size, sha256_file(dst), True))
            manifest = PortableBackupManifest(
                backup_id=backup_id, created_at=now.isoformat().replace("+00:00", "Z"),
                archive_format=archive_format, label=str(label or "").strip(), entries=tuple(entries),
                total_bytes=sum(e.size_bytes for e in entries),
                automatic_nightly_enabled=False, retention_pruning_enabled=False,
            )
            (staging / PORTABLE_MANIFEST_NAME).write_text(json.dumps(manifest.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
            rel_members = [PORTABLE_MANIFEST_NAME, *(f"payload/{e.rel_path}" for e in entries)]
            _write_archive(staging, out_path, archive_format, rel_members)
        return ExportResult(str(out_path), sha256_file(out_path), out_path.stat().st_size, manifest)


def verify_portable_archive(archive_path: Path | str) -> ArchiveVerificationReport:
    """Verify a `.tar.gz` or `.zip` portable backup archive without mutating any state directory."""
    arch = Path(archive_path).resolve()
    if not arch.is_file():
        return ArchiveVerificationReport(str(arch), False, 0, (f"Archive not found: {arch}",), None)
    with tempfile.TemporaryDirectory(prefix="jaeger_portable_verify_") as tmp:
        try:
            _safe_extract_archive(arch, Path(tmp))
        except PortableBackupError as exc:
            return ArchiveVerificationReport(str(arch), False, 0, (str(exc),), None)
        return _verify_extracted_dir(arch, Path(tmp))


def restore_portable_archive(
    archive_path: Path | str, target_dir: Path | str,
    *, dry_run: bool = True, overwrite: bool = False, create_safety_backup: bool = True,
) -> PortableRestoreReport:
    """Verify and restore a portable backup archive (`dry_run=True` default, zero target writes)."""
    arch, target = Path(archive_path).resolve(), Path(target_dir).resolve()
    if not arch.is_file():
        return PortableRestoreReport(str(arch), str(target), dry_run, False, (), (), (), None, (f"Archive not found: {arch}",))
    with tempfile.TemporaryDirectory(prefix="jaeger_portable_restore_") as tmp:
        extract_dir = Path(tmp)
        try:
            _safe_extract_archive(arch, extract_dir)
        except PortableBackupError as exc:
            return PortableRestoreReport(str(arch), str(target), dry_run, False, (), (), (), None, (str(exc),))
        verify = _verify_extracted_dir(arch, extract_dir)
        if not verify.ok or verify.manifest is None:
            return PortableRestoreReport(str(arch), str(target), dry_run, False, (), (), (), None, verify.errors)
        planned = tuple(e.rel_path for e in verify.manifest.entries)
        would_overwrite = tuple(e.rel_path for e in verify.manifest.entries if (target / e.rel_path).exists())
        if dry_run:
            return PortableRestoreReport(str(arch), str(target), True, True, planned, would_overwrite, (), None, ())
        if would_overwrite and not overwrite:
            return PortableRestoreReport(
                str(arch), str(target), False, False, planned, would_overwrite, (), None,
                ("Target files already exist; pass overwrite=True to replace them.",),
            )
        safety_path: str | None = None
        if would_overwrite and create_safety_backup and target.is_dir():
            try:
                safety_out = target / "backups" / f"pre-restore-{uuid.uuid4().hex[:8]}.tar.gz"
                safety_path = PortableBackupService(target).export_archive(safety_out, label="pre-restore-safety").archive_path
            except PortableBackupError as exc:
                logger.info("Skipping pre-restore safety archive (no prior DBs): %s", exc)
        target.mkdir(parents=True, exist_ok=True)
        restored: list[str] = []
        for entry in verify.manifest.entries:
            src, dst = _safe_rel(extract_dir / "payload", entry.rel_path), _safe_rel(target, entry.rel_path)
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp_dst = dst.parent / f".{dst.name}.{uuid.uuid4().hex}.tmp"
            shutil.copy2(src, tmp_dst)
            if entry.kind == "sqlite":
                for suffix in ("-wal", "-shm", "-journal"):
                    Path(f"{dst}{suffix}").unlink(missing_ok=True)
            os.replace(tmp_dst, dst)
            if entry.kind == "sqlite":
                ok, detail, _, _ = verify_sqlite_integrity(dst, full=True)
                if not ok:
                    return PortableRestoreReport(
                        str(arch), str(target), False, False, planned, would_overwrite, tuple(restored), safety_path,
                        (f"Post-restore integrity check failed for {entry.rel_path}: {detail}",),
                    )
            restored.append(entry.rel_path)
        return PortableRestoreReport(str(arch), str(target), False, True, planned, would_overwrite, tuple(restored), safety_path, ())


__all__ = [
    "PORTABLE_MANIFEST_NAME",
    "ArchiveEntry",
    "ArchiveVerificationReport",
    "ExportResult",
    "PortableBackupError",
    "PortableBackupManifest",
    "PortableBackupPolicy",
    "PortableBackupService",
    "PortableRestoreReport",
    "restore_portable_archive",
    "verify_portable_archive",
]

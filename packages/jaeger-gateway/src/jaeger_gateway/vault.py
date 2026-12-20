# health: allow JH009 -- cohesive G9 vault service and pluggable secret backends
"""Local credential vault and masked secret requests (parity map G9).

Stores credential metadata, masked secret requests, and audit events in SQLite WAL
while keeping secret material out of SQLite, logs, events, and HTTP responses.

Secret storage backends:
- KeychainSecretBackend: macOS Keychain via /usr/bin/security -i (stdin-only so
  secrets never appear in process argv).
- EncryptedFileSecretBackend: AES-256-GCM encrypted local store with a 0o600
  key file (cross-platform fallback and isolated temp/test runtime).
- MemorySecretBackend: in-memory backend for unit tests.
"""

from __future__ import annotations

import json
import os
import secrets as stdlib_secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping, Protocol
from urllib.parse import urlparse

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VALID_KINDS = ("login", "api_key", "token", "note", "custom")
VALID_REQUEST_STATUSES = ("pending", "fulfilled", "denied", "expired")
MASKED_VALUE = "••••••••"
KEYCHAIN_SERVICE = "ai.jaeger.vault"


def _now() -> float:
    return time.time()


def _normalize_kind(kind: str | None) -> str:
    value = str(kind or "login").strip().lower()
    if value not in VALID_KINDS:
        raise ValueError(f"Unsupported vault entry kind {value!r}; expected one of {', '.join(VALID_KINDS)}.")
    return value


def _normalize_domain(site_domain: str | None) -> str:
    raw = str(site_domain or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").strip().lower()
        if not host:
            raise ValueError("Invalid site_domain URL.")
        return host
    host = raw.split("/", 1)[0].split(":", 1)[0].strip()
    if any(ch.isspace() for ch in host):
        raise ValueError("site_domain must not contain whitespace.")
    return host


def _normalize_tags(tags: Any) -> list[str]:
    if not tags:
        return []
    if isinstance(tags, str):
        raw_items = [part.strip() for part in tags.split(",")]
    elif isinstance(tags, (list, tuple, set)):
        raw_items = [str(part).strip() for part in tags]
    else:
        raise ValueError("tags must be a list of strings.")
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in raw_items:
        norm = item.lower()
        if norm and norm not in seen:
            seen.add(norm)
            cleaned.append(norm[:64])
    return cleaned[:32]


def _normalize_secrets_map(secrets_map: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(secrets_map, Mapping):
        raise ValueError("secrets must be a JSON object mapping field names to string values.")
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in secrets_map.items():
        key = str(raw_key or "").strip()
        if not key or len(key) > 64:
            raise ValueError("Each secret field name must be 1..64 characters.")
        if raw_val is None:
            continue
        val = str(raw_val)
        if not val:
            raise ValueError(f"Secret field {key!r} must not be empty.")
        cleaned[key] = val
    if not cleaned:
        raise ValueError("At least one non-empty secret field is required.")
    return cleaned


def _normalize_fields_list(fields: Any) -> list[str]:
    if not fields:
        return ["password"]
    if isinstance(fields, str):
        raw_items = [part.strip() for part in fields.split(",")]
    elif isinstance(fields, (list, tuple, set)):
        raw_items = [str(part).strip() for part in fields]
    else:
        raise ValueError("fields must be a list of field names.")
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in raw_items:
        if item and len(item) <= 64 and item not in seen:
            seen.add(item)
            cleaned.append(item)
    return cleaned[:16] or ["password"]


class SecretBackend(Protocol):
    name: str

    def set_secret(self, entry_id: str, payload: dict[str, str]) -> None: ...

    def get_secret(self, entry_id: str) -> dict[str, str] | None: ...

    def delete_secret(self, entry_id: str) -> bool: ...


class MemorySecretBackend:
    """In-memory secret backend for unit tests (never touches disk or Keychain)."""

    name = "memory"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._store: dict[str, dict[str, str]] = {}

    def set_secret(self, entry_id: str, payload: dict[str, str]) -> None:
        with self._lock:
            self._store[entry_id] = dict(payload)

    def get_secret(self, entry_id: str) -> dict[str, str] | None:
        with self._lock:
            data = self._store.get(entry_id)
            return dict(data) if data is not None else None

    def delete_secret(self, entry_id: str) -> bool:
        with self._lock:
            return self._store.pop(entry_id, None) is not None


class EncryptedFileSecretBackend:
    """AES-256-GCM encrypted local file secret store with a 0o600 key file."""

    name = "encrypted_file"

    def __init__(self, directory: Path) -> None:
        self._dir = Path(directory)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._key_path = self._dir / "vault.key"
        self._blob_path = self._dir / "vault.enc"
        self._lock = threading.RLock()

    def _load_or_create_key(self) -> bytes:
        if self._key_path.exists():
            raw = self._key_path.read_bytes()
            if len(raw) == 32:
                return raw
        key = stdlib_secrets.token_bytes(32)
        fd = os.open(str(self._key_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, key)
        finally:
            os.close(fd)
        try:
            os.chmod(self._key_path, 0o600)
        except OSError:  # health: allow JH001 -- best-effort POSIX chmod on non-POSIX filesystems
            pass
        return key

    def _read_all(self) -> dict[str, dict[str, str]]:
        if not self._blob_path.exists():
            return {}
        raw = self._blob_path.read_bytes()
        if len(raw) < 13:
            return {}
        key = self._load_or_create_key()
        nonce, ciphertext = raw[:12], raw[12:]
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, b"jaeger-vault-v1")
        parsed = json.loads(plaintext.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}

    def _write_all(self, data: dict[str, dict[str, str]]) -> None:
        key = self._load_or_create_key()
        nonce = stdlib_secrets.token_bytes(12)
        plaintext = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ciphertext = AESGCM(key).encrypt(nonce, plaintext, b"jaeger-vault-v1")
        tmp_path = self._blob_path.with_suffix(".enc.tmp")
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, nonce + ciphertext)
        finally:
            os.close(fd)
        os.replace(tmp_path, self._blob_path)
        try:
            os.chmod(self._blob_path, 0o600)
        except OSError:  # health: allow JH001 -- best-effort POSIX chmod on non-POSIX filesystems
            pass

    def set_secret(self, entry_id: str, payload: dict[str, str]) -> None:
        with self._lock:
            data = self._read_all()
            data[entry_id] = dict(payload)
            self._write_all(data)

    def get_secret(self, entry_id: str) -> dict[str, str] | None:
        with self._lock:
            data = self._read_all()
            item = data.get(entry_id)
            return dict(item) if isinstance(item, dict) else None

    def delete_secret(self, entry_id: str) -> bool:
        with self._lock:
            data = self._read_all()
            if entry_id not in data:
                return False
            del data[entry_id]
            self._write_all(data)
            return True


class KeychainSecretBackend:
    """macOS Keychain backend using /usr/bin/security -i (stdin-only secrets)."""

    name = "macos_keychain"

    def __init__(self, *, service: str = KEYCHAIN_SERVICE, runner: Any = None) -> None:
        self._service = service
        self._runner = runner or subprocess.run

    @staticmethod
    def _validate_account(entry_id: str) -> str:
        cleaned = str(entry_id or "").strip()
        if not cleaned or any(ch.isspace() or ch in '"' + "'" for ch in cleaned):
            raise ValueError("Invalid vault entry_id for Keychain account.")
        return cleaned

    def set_secret(self, entry_id: str, payload: dict[str, str]) -> None:
        account = self._validate_account(entry_id)
        encoded_hex = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8").hex()
        stdin_cmd = f'add-generic-password -U -s "{self._service}" -a "{account}" -X "{encoded_hex}"\n'
        proc = self._runner(
            ["/usr/bin/security", "-i"],
            input=stdin_cmd,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"macOS Keychain write failed (exit {proc.returncode}).")

    def get_secret(self, entry_id: str) -> dict[str, str] | None:
        account = self._validate_account(entry_id)
        proc = self._runner(
            ["/usr/bin/security", "find-generic-password", "-s", self._service, "-a", account, "-w"],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        if proc.returncode != 0:
            return None
        raw = (proc.stdout or "").strip()
        if not raw:
            return None
        try:
            decoded = bytes.fromhex(raw).decode("utf-8")
        except ValueError:
            decoded = raw
        parsed = json.loads(decoded)
        return dict(parsed) if isinstance(parsed, dict) else None

    def delete_secret(self, entry_id: str) -> bool:
        account = self._validate_account(entry_id)
        proc = self._runner(
            ["/usr/bin/security", "delete-generic-password", "-s", self._service, "-a", account],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        return proc.returncode == 0


def default_vault_backend(db_path: Path) -> SecretBackend:
    override = (os.environ.get("JAEGER_VAULT_BACKEND") or "").strip().lower()
    if override == "memory":
        return MemorySecretBackend()
    if override in ("file", "encrypted_file"):
        return EncryptedFileSecretBackend(db_path.parent)
    if override in ("keychain", "macos_keychain"):
        return KeychainSecretBackend()

    # Keep tests and temporary directories completely isolated from the user's real Keychain.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return EncryptedFileSecretBackend(db_path.parent)
    resolved = str(Path(db_path).resolve())
    tmp_root = str(Path(tempfile.gettempdir()).resolve())
    if resolved.startswith(("/tmp/", "/private/tmp/", "/var/folders/", tmp_root)):
        return EncryptedFileSecretBackend(db_path.parent)
    if sys.platform == "darwin" and Path("/usr/bin/security").exists():
        return KeychainSecretBackend()
    return EncryptedFileSecretBackend(db_path.parent)


class VaultService:
    """Local credential vault metadata store + masked secret request coordinator."""

    def __init__(self, db_path: Path | str, *, backend: SecretBackend | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.backend: SecretBackend = backend or default_vault_backend(self.db_path)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vault_entries (
                    entry_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    site_domain TEXT NOT NULL DEFAULT '',
                    username TEXT NOT NULL DEFAULT '',
                    field_names_json TEXT NOT NULL DEFAULT '[]',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    notes TEXT NOT NULL DEFAULT '',
                    backend_name TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_used_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_vault_entries_domain ON vault_entries(site_domain);
                CREATE INDEX IF NOT EXISTS idx_vault_entries_kind ON vault_entries(kind);

                CREATE TABLE IF NOT EXISTS vault_requests (
                    request_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    site_domain TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    requested_by TEXT NOT NULL DEFAULT 'agent',
                    session_id TEXT NOT NULL DEFAULT '',
                    fields_json TEXT NOT NULL DEFAULT '["password"]',
                    status TEXT NOT NULL DEFAULT 'pending',
                    entry_id TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    resolved_at REAL,
                    resolution_note TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_vault_requests_status ON vault_requests(status);

                CREATE TABLE IF NOT EXISTS vault_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    entry_id TEXT,
                    request_id TEXT,
                    actor TEXT NOT NULL DEFAULT 'owner',
                    detail TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                """
            )

    def _record_audit(
        self,
        conn: sqlite3.Connection,
        *,
        event_type: str,
        entry_id: str | None = None,
        request_id: str | None = None,
        actor: str = "owner",
        detail: str = "",
    ) -> None:
        conn.execute(
            """
            INSERT INTO vault_audit_log (event_type, entry_id, request_id, actor, detail, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (event_type, entry_id, request_id, str(actor or "owner")[:80], str(detail or "")[:240], _now()),
        )

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
        field_names = json.loads(row["field_names_json"] or "[]")
        tags = json.loads(row["tags_json"] or "[]")
        return {
            "entry_id": row["entry_id"],
            "label": row["label"],
            "kind": row["kind"],
            "site_domain": row["site_domain"],
            "username": row["username"],
            "field_names": field_names,
            "masked_fields": {name: MASKED_VALUE for name in field_names},
            "has_secret": bool(field_names),
            "tags": tags,
            "notes": row["notes"],
            "backend": row["backend_name"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_used_at": row["last_used_at"],
        }

    @staticmethod
    def _row_to_request(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "request_id": row["request_id"],
            "label": row["label"],
            "kind": row["kind"],
            "site_domain": row["site_domain"],
            "reason": row["reason"],
            "requested_by": row["requested_by"],
            "session_id": row["session_id"],
            "fields": json.loads(row["fields_json"] or '["password"]'),
            "status": row["status"],
            "entry_id": row["entry_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "expires_at": row["expires_at"],
            "resolved_at": row["resolved_at"],
            "resolution_note": row["resolution_note"],
        }

    def _expire_stale_requests(self, conn: sqlite3.Connection) -> None:
        now = _now()
        conn.execute(
            """
            UPDATE vault_requests
            SET status = 'expired', updated_at = ?, resolved_at = COALESCE(resolved_at, ?)
            WHERE status = 'pending' AND expires_at <= ?
            """,
            (now, now, now),
        )

    def summary(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            self._expire_stale_requests(conn)
            total_entries = int(conn.execute("SELECT COUNT(*) FROM vault_entries").fetchone()[0])
            kind_rows = conn.execute("SELECT kind, COUNT(*) AS c FROM vault_entries GROUP BY kind").fetchall()
            by_kind = {r["kind"]: int(r["c"]) for r in kind_rows}
            pending_requests = int(
                conn.execute("SELECT COUNT(*) FROM vault_requests WHERE status = 'pending'").fetchone()[0]
            )
            return {
                "backend": self.backend.name,
                "total_entries": total_entries,
                "by_kind": by_kind,
                "pending_requests": pending_requests,
            }

    def create_entry(
        self,
        *,
        label: str,
        secrets: Mapping[str, Any],
        kind: str = "login",
        site_domain: str = "",
        username: str = "",
        tags: Any = (),
        notes: str = "",
        entry_id: str | None = None,
        actor: str = "owner",
    ) -> dict[str, Any]:
        clean_label = str(label or "").strip()
        if not clean_label:
            raise ValueError("label is required.")
        clean_kind = _normalize_kind(kind)
        clean_domain = _normalize_domain(site_domain)
        clean_username = str(username or "").strip()[:160]
        clean_tags = _normalize_tags(tags)
        clean_notes = str(notes or "").strip()[:1000]
        clean_secrets = _normalize_secrets_map(secrets)
        eid = (str(entry_id).strip() if entry_id else f"vlt_{stdlib_secrets.token_hex(8)}")
        now = _now()

        with self._lock:
            self.backend.set_secret(eid, clean_secrets)
            try:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO vault_entries (
                            entry_id, label, kind, site_domain, username,
                            field_names_json, tags_json, notes, backend_name,
                            created_at, updated_at, last_used_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                        """,
                        (
                            eid,
                            clean_label[:160],
                            clean_kind,
                            clean_domain,
                            clean_username,
                            json.dumps(sorted(clean_secrets.keys())),
                            json.dumps(clean_tags),
                            clean_notes,
                            self.backend.name,
                            now,
                            now,
                        ),
                    )
                    self._record_audit(
                        conn,
                        event_type="entry.created",
                        entry_id=eid,
                        actor=actor,
                        detail=f"kind={clean_kind} fields={','.join(sorted(clean_secrets.keys()))}",
                    )
                    row = conn.execute("SELECT * FROM vault_entries WHERE entry_id = ?", (eid,)).fetchone()
                    return self._row_to_entry(row)
            except Exception:
                self.backend.delete_secret(eid)
                raise

    def list_entries(
        self,
        *,
        kind: str | None = None,
        site_domain: str | None = None,
        query: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if kind:
            clauses.append("kind = ?")
            params.append(_normalize_kind(kind))
        if site_domain:
            clauses.append("site_domain = ?")
            params.append(_normalize_domain(site_domain))
        sql = "SELECT * FROM vault_entries"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC, label ASC"

        q = str(query or "").strip().lower()
        t = str(tag or "").strip().lower()
        with self._lock, self._connect() as conn:
            rows = [self._row_to_entry(r) for r in conn.execute(sql, params).fetchall()]
        if t:
            rows = [r for r in rows if t in r["tags"]]
        if q:
            rows = [
                r
                for r in rows
                if q in r["label"].lower()
                or q in r["site_domain"].lower()
                or q in r["username"].lower()
                or q in r["notes"].lower()
                or any(q in tg for tg in r["tags"])
            ]
        return rows

    def get_entry(self, entry_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM vault_entries WHERE entry_id = ?", (entry_id,)).fetchone()
            return self._row_to_entry(row) if row is not None else None

    def update_entry(
        self,
        entry_id: str,
        *,
        label: str | None = None,
        kind: str | None = None,
        secrets: Mapping[str, Any] | None = None,
        site_domain: str | None = None,
        username: str | None = None,
        tags: Any = None,
        notes: str | None = None,
        actor: str = "owner",
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM vault_entries WHERE entry_id = ?", (entry_id,)).fetchone()
            if row is None:
                return None
            new_label = row["label"] if label is None else str(label).strip()[:160]
            if not new_label:
                raise ValueError("label must not be empty.")
            new_kind = row["kind"] if kind is None else _normalize_kind(kind)
            new_domain = row["site_domain"] if site_domain is None else _normalize_domain(site_domain)
            new_username = row["username"] if username is None else str(username).strip()[:160]
            new_tags = json.loads(row["tags_json"] or "[]") if tags is None else _normalize_tags(tags)
            new_notes = row["notes"] if notes is None else str(notes).strip()[:1000]
            new_field_names = json.loads(row["field_names_json"] or "[]")

            if secrets is not None:
                clean_secrets = _normalize_secrets_map(secrets)
                existing_payload = self.backend.get_secret(entry_id) or {}
                merged = {**existing_payload, **clean_secrets}
                self.backend.set_secret(entry_id, merged)
                new_field_names = sorted(merged.keys())

            now = _now()
            conn.execute(
                """
                UPDATE vault_entries
                SET label = ?, kind = ?, site_domain = ?, username = ?,
                    field_names_json = ?, tags_json = ?, notes = ?, updated_at = ?
                WHERE entry_id = ?
                """,
                (
                    new_label,
                    new_kind,
                    new_domain,
                    new_username,
                    json.dumps(new_field_names),
                    json.dumps(new_tags),
                    new_notes,
                    now,
                    entry_id,
                ),
            )
            self._record_audit(
                conn,
                event_type="entry.updated",
                entry_id=entry_id,
                actor=actor,
                detail="secrets_rotated" if secrets is not None else "metadata_updated",
            )
            updated = conn.execute("SELECT * FROM vault_entries WHERE entry_id = ?", (entry_id,)).fetchone()
            return self._row_to_entry(updated)

    def delete_entry(self, entry_id: str, *, actor: str = "owner") -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT entry_id FROM vault_entries WHERE entry_id = ?", (entry_id,)).fetchone()
            if row is None:
                return False
            self.backend.delete_secret(entry_id)
            conn.execute("DELETE FROM vault_entries WHERE entry_id = ?", (entry_id,))
            self._record_audit(conn, event_type="entry.deleted", entry_id=entry_id, actor=actor)
            return True

    def resolve_secret_for_internal_use(
        self,
        entry_id: str,
        field: str,
        *,
        actor: str = "runtime",
    ) -> str | None:
        """Internal-only secret lookup for trusted local runtime callers.

        Never exposed on any HTTP route.
        """
        with self._lock:
            payload = self.backend.get_secret(entry_id)
            if not payload or field not in payload:
                return None
            now = _now()
            with self._connect() as conn:
                conn.execute("UPDATE vault_entries SET last_used_at = ? WHERE entry_id = ?", (now, entry_id))
                self._record_audit(
                    conn,
                    event_type="entry.used",
                    entry_id=entry_id,
                    actor=actor,
                    detail=f"field={field}",
                )
            return payload[field]

    def create_request(
        self,
        *,
        label: str,
        kind: str = "login",
        site_domain: str = "",
        reason: str = "",
        requested_by: str = "agent",
        session_id: str = "",
        fields: Any = ("password",),
        expires_in_seconds: int = 900,
    ) -> dict[str, Any]:
        clean_label = str(label or "").strip()
        if not clean_label:
            raise ValueError("label is required.")
        clean_kind = _normalize_kind(kind)
        clean_domain = _normalize_domain(site_domain)
        clean_fields = _normalize_fields_list(fields)
        ttl = max(30, min(86400, int(expires_in_seconds)))
        rid = f"vreq_{stdlib_secrets.token_hex(8)}"
        now = _now()
        expires_at = now + ttl

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO vault_requests (
                    request_id, label, kind, site_domain, reason, requested_by,
                    session_id, fields_json, status, entry_id,
                    created_at, updated_at, expires_at, resolved_at, resolution_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?, ?, NULL, '')
                """,
                (
                    rid,
                    clean_label[:160],
                    clean_kind,
                    clean_domain,
                    str(reason or "").strip()[:500],
                    str(requested_by or "agent").strip()[:80],
                    str(session_id or "").strip()[:120],
                    json.dumps(clean_fields),
                    now,
                    now,
                    expires_at,
                ),
            )
            self._record_audit(
                conn,
                event_type="request.created",
                request_id=rid,
                actor=str(requested_by or "agent"),
                detail=f"fields={','.join(clean_fields)}",
            )
            row = conn.execute("SELECT * FROM vault_requests WHERE request_id = ?", (rid,)).fetchone()
            return self._row_to_request(row)

    def list_requests(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(500, int(limit)))
        with self._lock, self._connect() as conn:
            self._expire_stale_requests(conn)
            if status:
                st = str(status).strip().lower()
                if st not in VALID_REQUEST_STATUSES:
                    raise ValueError(f"Unsupported request status {st!r}.")
                rows = conn.execute(
                    "SELECT * FROM vault_requests WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (st, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM vault_requests ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            return [self._row_to_request(r) for r in rows]

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            self._expire_stale_requests(conn)
            row = conn.execute("SELECT * FROM vault_requests WHERE request_id = ?", (request_id,)).fetchone()
            return self._row_to_request(row) if row is not None else None

    def fulfill_request(
        self,
        request_id: str,
        *,
        secrets: Mapping[str, Any],
        username: str = "",
        label: str | None = None,
        tags: Any = (),
        notes: str = "",
        actor: str = "owner",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                self._expire_stale_requests(conn)
                row = conn.execute("SELECT * FROM vault_requests WHERE request_id = ?", (request_id,)).fetchone()
                if row is None:
                    raise KeyError("Vault request not found.")
                if row["status"] != "pending":
                    raise ValueError(f"Vault request is already {row['status']}.")
                req_label = str(row["label"])
                req_kind = str(row["kind"])
                req_domain = str(row["site_domain"])
                req_reason = str(row["reason"])

            entry = self.create_entry(
                label=label or req_label,
                secrets=secrets,
                kind=req_kind,
                site_domain=req_domain,
                username=username,
                tags=tags,
                notes=notes or req_reason,
                actor=actor,
            )
            now = _now()
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE vault_requests
                    SET status = 'fulfilled', entry_id = ?, updated_at = ?, resolved_at = ?
                    WHERE request_id = ?
                    """,
                    (entry["entry_id"], now, now, request_id),
                )
                self._record_audit(
                    conn,
                    event_type="request.fulfilled",
                    entry_id=entry["entry_id"],
                    request_id=request_id,
                    actor=actor,
                )
                updated_req = conn.execute("SELECT * FROM vault_requests WHERE request_id = ?", (request_id,)).fetchone()
                return self._row_to_request(updated_req), entry

    def deny_request(
        self,
        request_id: str,
        *,
        note: str = "",
        actor: str = "owner",
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            self._expire_stale_requests(conn)
            row = conn.execute("SELECT * FROM vault_requests WHERE request_id = ?", (request_id,)).fetchone()
            if row is None:
                return None
            if row["status"] != "pending":
                raise ValueError(f"Vault request is already {row['status']}.")
            now = _now()
            conn.execute(
                """
                UPDATE vault_requests
                SET status = 'denied', updated_at = ?, resolved_at = ?, resolution_note = ?
                WHERE request_id = ?
                """,
                (now, now, str(note or "").strip()[:300], request_id),
            )
            self._record_audit(
                conn,
                event_type="request.denied",
                request_id=request_id,
                actor=actor,
                detail=str(note or "").strip()[:160],
            )
            updated = conn.execute("SELECT * FROM vault_requests WHERE request_id = ?", (request_id,)).fetchone()
            return self._row_to_request(updated)

    def list_audit(self, *, limit: int = 50) -> list[dict[str, Any]]:
        lim = max(1, min(500, int(limit)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM vault_audit_log ORDER BY id DESC LIMIT ?",
                (lim,),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "event_type": r["event_type"],
                    "entry_id": r["entry_id"],
                    "request_id": r["request_id"],
                    "actor": r["actor"],
                    "detail": r["detail"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

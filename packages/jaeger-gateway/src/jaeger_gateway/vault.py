"""Local credential vault and masked secret requests (parity map G9)."""

from __future__ import annotations

import json
import secrets as stdlib_secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any, Mapping

from .vault_backends import (
    EncryptedFileSecretBackend,
    KEYCHAIN_SERVICE,
    KeychainSecretBackend,
    MASKED_VALUE,
    MemorySecretBackend,
    SecretBackend,
    VALID_KINDS,
    VALID_REQUEST_STATUSES,
    _normalize_domain,
    _normalize_fields_list,
    _normalize_kind,
    _normalize_secrets_map,
    _normalize_tags,
    _now,
    default_vault_backend,
)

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

__all__ = [
"EncryptedFileSecretBackend", "KEYCHAIN_SERVICE", "KeychainSecretBackend", "MASKED_VALUE", "MemorySecretBackend", "SecretBackend", "VALID_KINDS", "VALID_REQUEST_STATUSES", "VaultService", "default_vault_backend"]

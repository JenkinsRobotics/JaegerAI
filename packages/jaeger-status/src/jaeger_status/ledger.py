"""Append-only SQLite WAL evidence ledger and monotonic ingestion cursors."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from jaeger_contracts import (
    Evidence,
    EvidenceConflictError,
    EvidenceKind,
    EvidenceOutcome,
    canonical_evidence_details_json,
    compute_evidence_id,
)

DEFAULT_LEDGER_PATH: Path = Path.home() / ".jaeger" / "module_status.sqlite3"


def default_ledger_path() -> Path:
    """Resolve the default ledger path: JAEGER_STATE_DIR first, then ~/.jaeger."""
    raw_state = str(os.environ.get("JAEGER_STATE_DIR") or "").strip()
    if raw_state:
        return Path(raw_state).expanduser() / "module_status.sqlite3"
    return Path.home() / ".jaeger" / "module_status.sqlite3"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS evidence (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    evidence_id TEXT NOT NULL UNIQUE,
    module TEXT NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    outcome TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    package_hash TEXT NOT NULL,
    timestamp REAL NOT NULL,
    producer TEXT NOT NULL,
    receipt_ref TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    idempotency_key TEXT NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_evidence_module_ts_seq
    ON evidence (module, timestamp DESC, seq DESC);

CREATE INDEX IF NOT EXISTS idx_evidence_kind_ts
    ON evidence (kind, timestamp DESC);

CREATE TRIGGER IF NOT EXISTS evidence_no_update
BEFORE UPDATE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence ledger is append-only');
END;

CREATE TRIGGER IF NOT EXISTS evidence_no_delete
BEFORE DELETE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence ledger is append-only');
END;

CREATE TABLE IF NOT EXISTS ingestion_cursors (
    bus_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    last_seq INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (bus_id, session_id)
);
"""

_SELECT_COLUMNS = (
    "evidence_id, module, kind, source, outcome, commit_sha, package_hash, "
    "timestamp, producer, receipt_ref, details_json, idempotency_key"
)


def _canonical_details_json(details: Any) -> str:
    return canonical_evidence_details_json(details)


def _compute_idempotency_key(evidence: Evidence, details_json: str) -> str:
    payload = json.dumps(
        [
            evidence.module,
            evidence.kind.value,
            evidence.source,
            evidence.outcome.value,
            evidence.commit_sha,
            evidence.package_hash,
            float(evidence.timestamp),
            evidence.producer,
            evidence.receipt_ref,
            details_json,
        ],
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _canonical_row_tuple(evidence: Evidence, details_json: str) -> tuple[Any, ...]:
    return (
        evidence.module,
        evidence.kind.value,
        evidence.source,
        evidence.outcome.value,
        evidence.commit_sha,
        evidence.package_hash,
        float(evidence.timestamp),
        evidence.producer,
        evidence.receipt_ref,
        details_json,
    )


def _row_to_evidence(row: tuple[Any, ...]) -> Evidence:
    (
        evidence_id,
        module,
        kind,
        source,
        outcome,
        commit_sha,
        package_hash,
        timestamp,
        producer,
        receipt_ref,
        details_json,
        idempotency_key,
    ) = row
    details = json.loads(details_json) if details_json else {}
    return Evidence(
        evidence_id=str(evidence_id),
        module=str(module),
        kind=EvidenceKind(str(kind)),
        source=str(source),
        outcome=EvidenceOutcome(str(outcome)),
        commit_sha=str(commit_sha),
        package_hash=str(package_hash),
        timestamp=float(timestamp),
        producer=str(producer),
        receipt_ref=str(receipt_ref or ""),
        details=details if isinstance(details, dict) else {},
        idempotency_key=str(idempotency_key or ""),
    )


class EvidenceLedger:
    """Thread-safe, append-only SQLite WAL ledger for module verification evidence."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self._lock = threading.RLock()
        self._closed = False

        if db_path is None:
            resolved_path: Path | str = default_ledger_path()
        elif isinstance(db_path, str) and db_path == ":memory:":
            resolved_path = ":memory:"
        else:
            resolved_path = Path(db_path).expanduser()

        if isinstance(resolved_path, Path):
            resolved_path.parent.mkdir(parents=True, exist_ok=True)
            conn_target = str(resolved_path)
            self._db_path: Path | None = resolved_path
        else:
            conn_target = resolved_path
            self._db_path = None

        self._conn = sqlite3.connect(conn_target, check_same_thread=False)
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.commit()

    @property
    def db_path(self) -> Path | None:
        return self._db_path

    def append(self, evidence: Evidence) -> bool:
        """Append an evidence record idempotently; reject conflicting payloads or mismatched ids."""
        if not evidence.module or not evidence.module.strip():
            raise ValueError("evidence.module must be a non-empty string")
        if not evidence.source or not evidence.source.strip():
            raise ValueError("evidence.source must be a non-empty string")
        if not evidence.producer or not evidence.producer.strip():
            raise ValueError("evidence.producer must be a non-empty string")

        details_json = _canonical_details_json(evidence.details)
        content_digest = compute_evidence_id(
            module=evidence.module,
            kind=evidence.kind,
            source=evidence.source,
            outcome=evidence.outcome,
            commit_sha=evidence.commit_sha,
            package_hash=evidence.package_hash,
            timestamp=float(evidence.timestamp),
            producer=evidence.producer,
            receipt_ref=evidence.receipt_ref,
            details=evidence.details,
        )
        evidence_id = (
            evidence.evidence_id.strip()
            if evidence.evidence_id and evidence.evidence_id.strip()
            else content_digest
        )
        incoming_tuple = _canonical_row_tuple(evidence, details_json)

        with self._lock:
            with self._conn:
                existing = self._conn.execute(
                    f"SELECT {_SELECT_COLUMNS} FROM evidence WHERE evidence_id = ?",
                    (evidence_id,),
                ).fetchone()
                if existing is not None:
                    existing_tuple = (
                        str(existing[1]),
                        str(existing[2]),
                        str(existing[3]),
                        str(existing[4]),
                        str(existing[5]),
                        str(existing[6]),
                        float(existing[7]),
                        str(existing[8]),
                        str(existing[9] or ""),
                        str(existing[10] or "{}"),
                    )
                    if existing_tuple == incoming_tuple:
                        return False
                    raise EvidenceConflictError(
                        f"Conflicting payload for existing evidence_id {evidence_id!r}"
                    )

                if evidence_id != content_digest:
                    raise ValueError(
                        f"evidence.evidence_id {evidence_id!r} does not match content digest {content_digest!r}"
                    )
                if evidence.idempotency_key and evidence.idempotency_key.strip() != content_digest:
                    raise ValueError(
                        f"evidence.idempotency_key {evidence.idempotency_key!r} does not match content digest {content_digest!r}"
                    )

                existing_by_key = self._conn.execute(
                    f"SELECT {_SELECT_COLUMNS} FROM evidence WHERE idempotency_key = ?",
                    (content_digest,),
                ).fetchone()
                if existing_by_key is not None:
                    existing_tuple = (
                        str(existing_by_key[1]),
                        str(existing_by_key[2]),
                        str(existing_by_key[3]),
                        str(existing_by_key[4]),
                        str(existing_by_key[5]),
                        str(existing_by_key[6]),
                        float(existing_by_key[7]),
                        str(existing_by_key[8]),
                        str(existing_by_key[9] or ""),
                        str(existing_by_key[10] or "{}"),
                    )
                    if existing_tuple == incoming_tuple:
                        return False
                    raise EvidenceConflictError(
                        f"Conflicting payload for existing idempotency_key {content_digest!r}"
                    )

                self._conn.execute(
                    """
                    INSERT INTO evidence (
                        evidence_id,
                        module,
                        kind,
                        source,
                        outcome,
                        commit_sha,
                        package_hash,
                        timestamp,
                        producer,
                        receipt_ref,
                        details_json,
                        idempotency_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        content_digest,
                        evidence.module,
                        evidence.kind.value,
                        evidence.source,
                        evidence.outcome.value,
                        evidence.commit_sha,
                        evidence.package_hash,
                        float(evidence.timestamp),
                        evidence.producer,
                        evidence.receipt_ref,
                        details_json,
                        content_digest,
                    ),
                )
                return True

    def get(self, evidence_id: str) -> Evidence | None:
        """Fetch a single evidence record by ``evidence_id``."""
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM evidence WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
        return _row_to_evidence(row) if row is not None else None

    def list_for_module(
        self,
        module: str,
        *,
        limit: int | None = None,
    ) -> tuple[Evidence, ...]:
        """List evidence records for ``module``, newest first by ``timestamp DESC, seq DESC``."""
        if limit is not None and limit <= 0:
            return ()
        with self._lock:
            if limit is None:
                rows = self._conn.execute(
                    f"SELECT {_SELECT_COLUMNS} FROM evidence "
                    "WHERE module = ? ORDER BY timestamp DESC, seq DESC",
                    (module,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT {_SELECT_COLUMNS} FROM evidence "
                    "WHERE module = ? ORDER BY timestamp DESC, seq DESC LIMIT ?",
                    (module, int(limit)),
                ).fetchall()
        return tuple(_row_to_evidence(row) for row in rows)

    def list_all(self, *, limit: int | None = None) -> tuple[Evidence, ...]:
        """List all evidence records, newest first by ``timestamp DESC, seq DESC``."""
        if limit is not None and limit <= 0:
            return ()
        with self._lock:
            if limit is None:
                rows = self._conn.execute(
                    f"SELECT {_SELECT_COLUMNS} FROM evidence "
                    "ORDER BY timestamp DESC, seq DESC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT {_SELECT_COLUMNS} FROM evidence "
                    "ORDER BY timestamp DESC, seq DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return tuple(_row_to_evidence(row) for row in rows)

    def count(self) -> int:
        """Return total number of evidence records in the ledger."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM evidence").fetchone()
        return int(row[0]) if row is not None else 0

    def get_cursor(self, bus_id: str, session_id: str) -> int:
        """Return the last ingested sequence number for ``(bus_id, session_id)``, or 0."""
        with self._lock:
            row = self._conn.execute(
                "SELECT last_seq FROM ingestion_cursors WHERE bus_id = ? AND session_id = ?",
                (bus_id, session_id),
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def set_cursor(self, bus_id: str, session_id: str, last_seq: int) -> None:
        """Monotonically advance the cursor for ``(bus_id, session_id)`` to ``MAX(last_seq, new_seq)``."""
        seq_value = max(0, int(last_seq))
        now = time.time()
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO ingestion_cursors (bus_id, session_id, last_seq, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(bus_id, session_id) DO UPDATE SET
                        last_seq = MAX(ingestion_cursors.last_seq, excluded.last_seq),
                        updated_at = CASE
                            WHEN excluded.last_seq > ingestion_cursors.last_seq
                                THEN excluded.updated_at
                            ELSE ingestion_cursors.updated_at
                        END
                    """,
                    (bus_id, session_id, seq_value, now),
                )

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    def __enter__(self) -> EvidenceLedger:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


__all__ = ["DEFAULT_LEDGER_PATH", "EvidenceConflictError", "EvidenceLedger", "compute_evidence_id"]

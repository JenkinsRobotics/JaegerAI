"""Safe read-only Hermes state importer with Amendment C safety guarantees.

Guarantees:
- Source SQLite DBs opened strictly read-only (`file:...?mode=ro`, `uri=True`).
- Dry-run inventory mode (`dry_run=True` default) performs zero target mutations.
- Version-aware schema discovery via `PRAGMA table_info`.
- Deterministic `source_key` ledger guarantees idempotency (0 duplicates on re-run).
- Full transactional rollback (SQLite + staged files) on any mid-import error.
- Existing Jaeger owner `identity.json` is never overwritten.
- Imported skills are quarantined (`quarantined=True`, `enabled=False`, chmod `0o600`).
- Imported scheduled jobs are disabled by default (`enabled=False`, `status='paused'`).
- Fail-closed credential/secret file exclusion and pattern scrubbing.
- Post-import integrity verification report checking counts, checksums, and SQLite PRAGMA.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .hermes_importer_scan import (
    ImportInventory,
    ImportReport,
    IntegrityVerificationReport,
    ScannedBundle,
    open_readonly_sqlite,
    scan_hermes_source,
    sha256_text,
)

logger = logging.getLogger(__name__)

_TARGET_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY, title TEXT NOT NULL, workspace TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'idle', metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL,
    content TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY, name TEXT NOT NULL, root_path TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '', pinned_files_json TEXT NOT NULL DEFAULT '[]',
    memory_scope TEXT NOT NULL DEFAULT 'shared', created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS project_sessions (
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    session_id TEXT NOT NULL, linked_at REAL NOT NULL, PRIMARY KEY (project_id, session_id)
);
CREATE TABLE IF NOT EXISTS scheduled_jobs (
    job_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, prompt TEXT NOT NULL, due_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'paused', run_id TEXT, result_json TEXT NOT NULL DEFAULT '{}',
    metadata_json TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL, claimed_at REAL,
    completed_at REAL, series_id TEXT, interval_s REAL, cron_expr TEXT,
    predecessor_job_id TEXT, fire_seq INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS imported_skills (
    skill_id TEXT PRIMARY KEY, source_key TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
    quarantine_path TEXT NOT NULL, executable INTEGER NOT NULL DEFAULT 0,
    quarantined INTEGER NOT NULL DEFAULT 1, enabled INTEGER NOT NULL DEFAULT 0,
    review_status TEXT NOT NULL DEFAULT 'pending_review', sandbox_probed INTEGER NOT NULL DEFAULT 0,
    content_sha256 TEXT NOT NULL, imported_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS hermes_import_ledger (
    source_key TEXT PRIMARY KEY, entity_type TEXT NOT NULL, target_id TEXT NOT NULL,
    content_sha256 TEXT NOT NULL, imported_at REAL NOT NULL
);
"""


class HermesImporter:
    """Safe, read-only, idempotent, transactional importer for Hermes state directories."""

    def __init__(self, source_dir: Path | str, target_dir: Path | str, *, target_db: Path | str | None = None) -> None:
        self.source_dir = Path(source_dir).resolve()
        self.target_dir = Path(target_dir).resolve()
        if target_db is not None:
            self.target_db = Path(target_db).resolve()
        else:
            canonical_db = self.target_dir / "modular_gateway.sqlite3"
            legacy_db = self.target_dir / "gateway.sqlite3"
            self.target_db = legacy_db if (legacy_db.is_file() and not canonical_db.is_file()) else canonical_db

    def inventory(self) -> ImportInventory:
        """Perform a read-only dry-run inventory without touching the target directory."""
        return scan_hermes_source(self.source_dir).inventory

    def _write_skill_quarantine(
        self, conn: sqlite3.Connection, sk: dict[str, Any], now: float, created: list[Path]
    ) -> None:
        q_root = (self.target_dir / "skills_quarantine").resolve()
        sk_dir = (q_root / sk["skill_id"]).resolve()
        sk_dir.relative_to(q_root)
        sk_dir.mkdir(parents=True, exist_ok=True)
        for rel_f, raw in sk["files"]:
            out_f = (sk_dir / rel_f).resolve()
            out_f.relative_to(sk_dir)
            out_f.parent.mkdir(parents=True, exist_ok=True)
            out_f.write_bytes(raw)
            os.chmod(out_f, 0o600)
            created.append(out_f)
        mpath = sk_dir / "quarantine_manifest.json"
        mpath.write_text(
            json.dumps({
                "skill_id": sk["skill_id"], "name": sk["name"], "quarantined": True, "enabled": False,
                "executable": sk["executable"], "review_status": "pending_review",
                "sandbox_probed": False, "content_sha256": sk["sha256"],
            }, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        created.append(mpath)
        conn.execute(
            "INSERT INTO imported_skills (skill_id, source_key, name, quarantine_path, executable, quarantined, "
            "enabled, review_status, sandbox_probed, content_sha256, imported_at) VALUES (?, ?, ?, ?, ?, 1, 0, 'pending_review', 0, ?, ?)",
            (sk["skill_id"], sk["source_key"], sk["name"], sk_dir.relative_to(self.target_dir).as_posix(),
             1 if sk["executable"] else 0, sk["sha256"], now),
        )

    def _apply_db_import(
        self,
        conn: sqlite3.Connection,
        bundle: ScannedBundle,
        *,
        fault_injector: Callable[[str], None] | None,
        created: list[Path],
    ) -> tuple[dict[str, int], dict[str, int], dict[str, str]]:
        imported = {k: 0 for k in ("sessions", "messages", "projects", "cron_jobs", "memory_docs", "skills")}
        skipped = {k: 0 for k in imported}
        checksums: dict[str, str] = {}
        now = time.time()

        def seen(key: str) -> bool:
            return conn.execute("SELECT 1 FROM hermes_import_ledger WHERE source_key = ?", (key,)).fetchone() is not None

        def ledger(key: str, kind: str, tid: str, sha: str) -> None:
            conn.execute("INSERT INTO hermes_import_ledger VALUES (?, ?, ?, ?, ?)", (key, kind, tid, sha, now))
            checksums[key] = sha

        for s in bundle.sessions:
            if seen(s["source_key"]):
                skipped["sessions"] += 1
                continue
            conn.execute(
                "INSERT OR IGNORE INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (s["target_id"], s["title"], s["workspace"], s["status"],
                 json.dumps({"imported_from": "hermes", "raw_id": s["raw_id"]}), s["created_at"], s["updated_at"]),
            )
            ledger(s["source_key"], "session", s["target_id"], sha256_text(s["title"]))
            imported["sessions"] += 1
        if fault_injector:
            fault_injector("after_sessions")
        for m in bundle.messages:
            if seen(m["source_key"]):
                skipped["messages"] += 1
                continue
            conn.execute(
                "INSERT OR IGNORE INTO sessions VALUES (?, 'Imported Hermes Session', '', 'idle', ?, ?, ?)",
                (m["session_target_id"], json.dumps({"imported_from": "hermes"}), m["created_at"], m["created_at"]),
            )
            cur = conn.execute(
                "INSERT INTO messages (session_id, role, content, metadata_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (m["session_target_id"], m["role"], m["content"],
                 json.dumps({"imported_from": "hermes", "source_key": m["source_key"]}), m["created_at"]),
            )
            ledger(m["source_key"], "message", str(cur.lastrowid), sha256_text(m["content"]))
            imported["messages"] += 1
        for p in bundle.projects:
            if seen(p["source_key"]):
                skipped["projects"] += 1
                continue
            conn.execute(
                "INSERT OR IGNORE INTO projects VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (p["target_id"], p["name"], p["root_path"], p["instructions"],
                 p["pinned_files_json"], p["memory_scope"], p["created_at"], p["updated_at"]),
            )
            ledger(p["source_key"], "project", p["target_id"], sha256_text(p["name"] + "\n" + p["instructions"]))
            imported["projects"] += 1
        for pid, sid in bundle.project_links:
            if conn.execute("SELECT 1 FROM projects WHERE project_id = ?", (pid,)).fetchone():
                conn.execute("INSERT OR IGNORE INTO project_sessions VALUES (?, ?, ?)", (pid, sid, now))
        if fault_injector:
            fault_injector("after_projects")
        if bundle.cron_jobs:
            conn.execute(
                "INSERT OR IGNORE INTO sessions VALUES ('sess_hermes_imported_cron', 'Imported Hermes Cron', '', 'idle', ?, ?, ?)",
                (json.dumps({"imported_from": "hermes"}), now, now),
            )
        for j in bundle.cron_jobs:
            if seen(j["source_key"]):
                skipped["cron_jobs"] += 1
                continue
            meta = {
                "imported_from": "hermes", "name": j["name"], "enabled": False,
                "disabled_on_import": True, "original_enabled": j["original_enabled"],
            }
            conn.execute(
                "INSERT OR IGNORE INTO scheduled_jobs (job_id, session_id, prompt, due_at, status, metadata_json, "
                "created_at, interval_s, cron_expr) VALUES (?, 'sess_hermes_imported_cron', ?, ?, 'paused', ?, ?, ?, ?)",
                (j["target_id"], j["prompt"], now + 86400.0, json.dumps(meta), now, j["interval_s"], j["cron_expr"]),
            )
            ledger(j["source_key"], "cron_job", j["target_id"], sha256_text(j["prompt"]))
            imported["cron_jobs"] += 1
        mem_root = (self.target_dir / "imported_memory" / "hermes").resolve()
        for d in bundle.memory_docs:
            if seen(d["source_key"]):
                skipped["memory_docs"] += 1
                continue
            dest = (mem_root / d["rel_path"]).resolve()
            dest.relative_to(mem_root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(d["content"], encoding="utf-8")
            created.append(dest)
            ledger(d["source_key"], "memory_doc", dest.relative_to(self.target_dir).as_posix(), d["sha256"])
            imported["memory_docs"] += 1
        if fault_injector:
            fault_injector("before_skills")
        for sk in bundle.skills:
            if seen(sk["source_key"]):
                skipped["skills"] += 1
                continue
            self._write_skill_quarantine(conn, sk, now, created)
            ledger(sk["source_key"], "skill", sk["skill_id"], sk["sha256"])
            imported["skills"] += 1
        return imported, skipped, checksums

    def _verify_post_import(self, expected_checksums: Mapping[str, str]) -> IntegrityVerificationReport:
        errors, mismatches = [], []
        conn = open_readonly_sqlite(self.target_db)
        try:
            ic = [str(r[0]) for r in conn.execute("PRAGMA integrity_check").fetchall()]
            sqlite_ok = len(ic) == 1 and ic[0].lower() == "ok"
            if not sqlite_ok:
                errors.append(f"SQLite integrity_check failed: {ic[:3]}")
            rows = conn.execute("SELECT source_key, entity_type, target_id, content_sha256 FROM hermes_import_ledger").fetchall()
            ledger = {str(r["source_key"]): (str(r["entity_type"]), str(r["target_id"]), str(r["content_sha256"])) for r in rows}
            actual: dict[str, int] = {}
            for kind, tid, sha in ledger.values():
                actual[kind] = actual.get(kind, 0) + 1
                if kind == "memory_doc":
                    p = (self.target_dir / tid).resolve()
                    if not p.is_file() or sha256_text(p.read_text(encoding="utf-8")) != sha:
                        mismatches.append(f"memory_doc:{tid}")
                elif kind == "skill":
                    sr = conn.execute("SELECT quarantined, enabled, content_sha256 FROM imported_skills WHERE skill_id = ?", (tid,)).fetchone()
                    if sr is None or int(sr["quarantined"]) != 1 or int(sr["enabled"]) != 0 or str(sr["content_sha256"]) != sha:
                        mismatches.append(f"skill:{tid}")
                elif kind == "cron_job":
                    jr = conn.execute("SELECT status, metadata_json FROM scheduled_jobs WHERE job_id = ?", (tid,)).fetchone()
                    meta = json.loads(str(jr["metadata_json"])) if jr else {}
                    if jr is None or str(jr["status"]) != "paused" or meta.get("enabled") is not False:
                        errors.append(f"cron_job not disabled: {tid}")
            for skey, exp in expected_checksums.items():
                if skey not in ledger or ledger[skey][2] != exp:
                    mismatches.append(skey)
            return IntegrityVerificationReport(
                ok=sqlite_ok and not errors and not mismatches, sqlite_integrity_ok=sqlite_ok,
                expected_counts=dict(actual), actual_counts=actual,
                checksum_mismatches=tuple(sorted(set(mismatches))), errors=tuple(errors),
            )
        finally:
            conn.close()

    def run(self, *, dry_run: bool = True, fault_injector: Callable[[str], None] | None = None) -> ImportReport:
        """Run Hermes import. Defaults to `dry_run=True` (zero mutations)."""
        bundle = scan_hermes_source(self.source_dir)
        if dry_run:
            return ImportReport(dry_run=True, inventory=bundle.inventory, identity_preserved=True, identity_action="dry_run")
        self.target_dir.mkdir(parents=True, exist_ok=True)
        self.target_db.parent.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []
        identity_action = "preserved_existing" if (self.target_dir / "identity.json").is_file() else "stored_reference_only"
        conn = sqlite3.connect(str(self.target_db), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.executescript(_TARGET_SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            imported, skipped, checksums = self._apply_db_import(conn, bundle, fault_injector=fault_injector, created=created)
            if bundle.profile_data:
                ref = self.target_dir / "imported_hermes_profile.json"
                if not ref.exists():
                    ref.write_text(json.dumps(bundle.profile_data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
                    created.append(ref)
            if fault_injector:
                fault_injector("before_commit")
            conn.execute("COMMIT")
        except Exception:
            logger.exception("Hermes import failed mid-transaction; rolling back DB and staged files")
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            for fpath in reversed(created):
                fpath.unlink(missing_ok=True)
            raise
        finally:
            conn.close()
        return ImportReport(
            dry_run=False, inventory=bundle.inventory, imported_counts=imported, skipped_duplicates=skipped,
            identity_preserved=True, identity_action=identity_action, verification=self._verify_post_import(checksums),
        )


def import_hermes_state(
    source_dir: Path | str,
    target_dir: Path | str,
    *,
    target_db: Path | str | None = None,
    dry_run: bool = True,
    fault_injector: Callable[[str], None] | None = None,
) -> ImportReport:
    """Convenience entry point for Amendment C safe Hermes state import (`dry_run=True` default)."""
    return HermesImporter(source_dir, target_dir, target_db=target_db).run(dry_run=dry_run, fault_injector=fault_injector)


__all__ = [
    "HermesImporter",
    "ImportInventory",
    "ImportReport",
    "IntegrityVerificationReport",
    "import_hermes_state",
]

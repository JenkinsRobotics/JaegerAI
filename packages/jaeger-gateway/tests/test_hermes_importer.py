"""Tests for Amendment C safe read-only Hermes state importer (isolated tmp_path fixtures only)."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from pathlib import Path

import pytest
from jaeger_gateway.hermes_importer import (
    HermesImporter,
    ImportInventory,
    import_hermes_state,
)


def _build_hermes_fixture(root: Path, *, schema_variant: str = "v2") -> None:
    root.mkdir(parents=True, exist_ok=True)

    # 1. state.db (v1 vs v2 schema variants for PRAGMA table_info testing)
    sconn = sqlite3.connect(str(root / "state.db"))
    try:
        if schema_variant == "v2":
            sconn.execute(
                "CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT, workspace TEXT, status TEXT, created_at REAL, updated_at REAL)"
            )
            sconn.execute(
                "INSERT INTO sessions VALUES ('s1', 'Plan Q4 with sk-ant-secretvalue1234567890', '/ws/alpha', 'active', 1700000001.0, 1700000010.0)"
            )
            sconn.execute(
                "CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, created_at REAL)"
            )
            sconn.execute(
                "INSERT INTO messages VALUES (1, 's1', 'user', 'Check token ghp_1234567890abcdefghij123456', 1700000002.0)"
            )
            sconn.execute(
                "INSERT INTO messages VALUES (2, 's1', 'assistant', 'Clean response text.', 1700000003.0)"
            )
        else:
            sconn.execute(
                "CREATE TABLE sessions (id TEXT PRIMARY KEY, name TEXT, cwd TEXT, started_at REAL)"
            )
            sconn.execute("INSERT INTO sessions VALUES ('legacy-1', 'Legacy Chat', '/ws/legacy', 1690000000.0)")
            sconn.execute(
                "CREATE TABLE messages (message_id TEXT PRIMARY KEY, conversation_id TEXT, sender TEXT, text TEXT, timestamp REAL)"
            )
            sconn.execute("INSERT INTO messages VALUES ('m1', 'legacy-1', 'user', 'Legacy message body', 1690000005.0)")
        sconn.commit()
    finally:
        sconn.close()

    # 2. projects.db
    pconn = sqlite3.connect(str(root / "projects.db"))
    try:
        pconn.execute(
            "CREATE TABLE projects (project_id TEXT PRIMARY KEY, name TEXT, root_path TEXT, instructions TEXT, pinned_files_json TEXT, memory_scope TEXT, created_at REAL, updated_at REAL)"
        )
        pconn.execute(
            "INSERT INTO projects VALUES ('p1', 'Rocket App', '/ws/rocket', 'Keep API_KEY=supersecret999 out', '[\"README.md\"]', 'project_only', 1700000000.0, 1700000005.0)"
        )
        pconn.execute("CREATE TABLE project_sessions (project_id TEXT, session_id TEXT)")
        pconn.execute("INSERT INTO project_sessions VALUES ('p1', 's1')")
        pconn.commit()
    finally:
        pconn.close()

    # 3. cron/jobs.json (explicitly enabled=True in source -> MUST be disabled on import)
    (root / "cron").mkdir(parents=True, exist_ok=True)
    (root / "cron" / "jobs.json").write_text(
        json.dumps({
            "jobs": [
                {
                    "id": "nightly-summary",
                    "name": "Nightly Summary",
                    "prompt": "Summarize workspace using Bearer abcdefghijklmnopqrstuvwx",
                    "schedule": "0 2 * * *",
                    "enabled": True,
                    "api_token": "should-be-dropped",
                },
                {
                    "id": "inbox-check",
                    "name": "Inbox Check",
                    "prompt": "Check pending notifications",
                    "interval_s": 3600,
                    "enabled": True,
                },
            ]
        }),
        encoding="utf-8",
    )

    # 4. Profile/identity metadata with secret fields that must be stripped
    (root / "profile.json").write_text(
        json.dumps({
            "display_name": "Hermes Persona",
            "timezone": "America/New_York",
            "oauth_token": "ghp_shouldneverbecopied1234567890",
            "api_key": "sk-proj-secret1234567890abcdef",
        }),
        encoding="utf-8",
    )

    # 5. Memory markdown with embedded secret
    (root / "MEMORY.md").write_text(
        "# Memory\nOwner prefers concise diffs.\nAWS key AKIAIOSFODNN7EXAMPLE must be scrubbed.\n",
        encoding="utf-8",
    )
    (root / "USER.md").write_text("# User Notes\nTimezone: EST.\n", encoding="utf-8")

    # 6. Secret files that MUST be skipped fail-closed
    (root / ".env").write_text("OPENAI_API_KEY=sk-1234567890abcdef1234567890\n", encoding="utf-8")
    (root / "auth_tokens.json").write_text('{"access_token": "secret-val"}', encoding="utf-8")
    (root / "signing.key").write_text("-----BEGIN RSA PRIVATE KEY-----\nSECRET\n-----END RSA PRIVATE KEY-----\n", encoding="utf-8")

    # 7. Skills directory (executable Python skill + docs-only skill + secret file inside skill)
    exec_skill = root / "skills" / "deploy-helper"
    exec_skill.mkdir(parents=True, exist_ok=True)
    script = exec_skill / "run.py"
    script.write_text("#!/usr/bin/env python3\nprint('hello')\n# sk-proj-1234567890abcdefghij\n", encoding="utf-8")
    os.chmod(script, 0o755)
    (exec_skill / "secret_token.txt").write_text("do-not-import", encoding="utf-8")

    doc_skill = root / "skills" / "style-guide"
    doc_skill.mkdir(parents=True, exist_ok=True)
    (doc_skill / "SKILL.md").write_text("# Style Guide\nUse short modules.\n", encoding="utf-8")


def test_default_dry_run_inventory_and_readonly_source_access(tmp_path: Path) -> None:
    src = tmp_path / "hermes_src"
    dst = tmp_path / "jaeger_dst"
    _build_hermes_fixture(src, schema_variant="v2")

    before_hashes = {
        p.relative_to(src).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(src.rglob("*"))
        if p.is_file()
    }
    # Lock source SQLite files read-only to prove mode=ro never attempts writes/WAL creation.
    os.chmod(src / "state.db", 0o444)
    os.chmod(src / "projects.db", 0o444)
    try:
        report = import_hermes_state(src, dst)  # dry_run=True default!
        assert report.dry_run is True
        assert isinstance(report.inventory, ImportInventory)
        assert not dst.exists(), "Dry-run must not create or mutate target_dir"
        assert report.inventory.counts["sessions"] == 1
        assert report.inventory.counts["messages"] == 2
        assert report.inventory.counts["projects"] == 1
        assert report.inventory.counts["cron_jobs"] == 2
        assert report.inventory.counts["memory_docs"] == 2
        assert report.inventory.counts["skills"] == 2
        assert "sessions" in report.inventory.discovered_schemas["state.db"]
        assert "session_id" in report.inventory.discovered_schemas["state.db"]["sessions"]
        assert "deploy-helper" in report.inventory.executable_skills
        assert ".env" in report.inventory.excluded_secret_files
        assert "auth_tokens.json" in report.inventory.excluded_secret_files
        assert "signing.key" in report.inventory.excluded_secret_files
        assert "skills/deploy-helper/secret_token.txt" in report.inventory.excluded_secret_files
        assert report.inventory.scrubbed_secret_matches >= 5

        after_hashes = {
            p.relative_to(src).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(src.rglob("*"))
            if p.is_file()
        }
        assert after_hashes == before_hashes
        assert not (src / "state.db-wal").exists()
        assert not (src / "projects.db-wal").exists()
    finally:
        os.chmod(src / "state.db", 0o644)
        os.chmod(src / "projects.db", 0o644)


def test_version_aware_schema_discovery_v1_fixture(tmp_path: Path) -> None:
    src = tmp_path / "hermes_v1"
    dst = tmp_path / "jaeger_v1"
    _build_hermes_fixture(src, schema_variant="v1")

    report = import_hermes_state(src, dst, dry_run=False)
    assert report.dry_run is False
    assert report.inventory.discovered_schemas["state.db"]["sessions"] == ["id", "name", "cwd", "started_at"]
    assert report.imported_counts["sessions"] == 1
    assert report.imported_counts["messages"] == 1
    assert report.verification is not None and report.verification.ok is True

    conn = sqlite3.connect(str(dst / "modular_gateway.sqlite3"))
    try:
        row = conn.execute("SELECT title, workspace FROM sessions WHERE session_id = 'hermes_legacy-1'").fetchone()
        assert row == ("Legacy Chat", "/ws/legacy")
        msg = conn.execute("SELECT role, content FROM messages WHERE session_id = 'hermes_legacy-1'").fetchone()
        assert msg == ("user", "Legacy message body")
    finally:
        conn.close()


def test_full_import_safety_idempotency_identity_quarantine_and_verification(tmp_path: Path) -> None:
    src = tmp_path / "hermes_src"
    dst = tmp_path / "jaeger_dst"
    _build_hermes_fixture(src, schema_variant="v2")

    # Pre-create existing Jaeger owner identity.json -> MUST NEVER be overwritten!
    dst.mkdir(parents=True, exist_ok=True)
    owner_identity = dst / "identity.json"
    owner_payload = json.dumps({"owner_name": "Jaeger Owner", "authority": "local"}, indent=2) + "\n"
    owner_identity.write_text(owner_payload, encoding="utf-8")
    owner_sha_before = hashlib.sha256(owner_identity.read_bytes()).hexdigest()

    # First real import
    r1 = import_hermes_state(src, dst, dry_run=False)
    assert r1.dry_run is False
    assert r1.identity_preserved is True
    assert r1.identity_action == "preserved_existing"
    assert hashlib.sha256(owner_identity.read_bytes()).hexdigest() == owner_sha_before
    assert r1.imported_counts == {
        "sessions": 1, "messages": 2, "projects": 1, "cron_jobs": 2, "memory_docs": 2, "skills": 2,
    }
    assert r1.verification is not None
    assert r1.verification.ok is True
    assert r1.verification.sqlite_integrity_ok is True
    assert r1.verification.checksum_mismatches == ()
    assert r1.verification.errors == ()

    # Verify imported profile reference excluded secret keys
    ref_profile = json.loads((dst / "imported_hermes_profile.json").read_text(encoding="utf-8"))
    assert ref_profile["display_name"] == "Hermes Persona"
    assert "oauth_token" not in ref_profile and "api_key" not in ref_profile

    # Verify DB contents: cron disabled, skills quarantined & non-executable, secrets scrubbed
    conn = sqlite3.connect(str(dst / "modular_gateway.sqlite3"))
    conn.row_factory = sqlite3.Row
    try:
        jobs = conn.execute("SELECT job_id, status, prompt, metadata_json FROM scheduled_jobs").fetchall()
        assert len(jobs) == 2
        for job in jobs:
            assert job["status"] == "paused"
            meta = json.loads(job["metadata_json"])
            assert meta["enabled"] is False
            assert meta["disabled_on_import"] is True
            assert "abcdefghijklmnopqrstuvwx" not in job["prompt"]

        skills = conn.execute("SELECT * FROM imported_skills").fetchall()
        assert len(skills) == 2
        for sk in skills:
            assert sk["quarantined"] == 1
            assert sk["enabled"] == 0
            assert sk["review_status"] == "pending_review"
            assert sk["sandbox_probed"] == 0
            q_dir = dst / sk["quarantine_path"]
            assert (q_dir / "quarantine_manifest.json").is_file()
            for child in q_dir.rglob("*"):
                if child.is_file():
                    assert (stat.S_IMODE(child.stat().st_mode) & 0o111) == 0
                    assert "secret_token" not in child.name
        exec_rows = [sk for sk in skills if sk["executable"] == 1]
        assert len(exec_rows) == 1 and exec_rows[0]["name"] == "deploy-helper"

        # Ensure ZERO raw secrets landed anywhere in target directory or SQLite
        all_texts = [
            p.read_text(encoding="utf-8", errors="ignore")
            for p in dst.rglob("*")
            if p.is_file() and p.suffix != ".sqlite3"
        ]
        all_texts.extend(str(r["content"]) for r in conn.execute("SELECT content FROM messages").fetchall())
        all_texts.extend(str(r["title"]) for r in conn.execute("SELECT title FROM sessions").fetchall())
        all_texts.extend(str(r["instructions"]) for r in conn.execute("SELECT instructions FROM projects").fetchall())
        joined = "\n".join(all_texts)
        for forbidden in (
            "sk-ant-secretvalue1234567890",
            "ghp_1234567890abcdefghij123456",
            "AKIAIOSFODNN7EXAMPLE",
            "sk-proj-1234567890abcdefghij",
            "supersecret999",
            "OPENAI_API_KEY",
            "do-not-import",
        ):
            assert forbidden not in joined
        assert "[REDACTED_SECRET]" in joined
    finally:
        conn.close()

    # Second run MUST be 100% idempotent (0 duplicates imported!)
    r2 = import_hermes_state(src, dst, dry_run=False)
    assert all(v == 0 for v in r2.imported_counts.values())
    assert r2.skipped_duplicates == {
        "sessions": 1, "messages": 2, "projects": 1, "cron_jobs": 2, "memory_docs": 2, "skills": 2,
    }
    assert r2.verification is not None and r2.verification.ok is True


def test_transactional_rollback_on_mid_import_error(tmp_path: Path) -> None:
    src = tmp_path / "hermes_src"
    dst = tmp_path / "jaeger_dst"
    _build_hermes_fixture(src, schema_variant="v2")

    def _boom(stage: str) -> None:
        if stage == "before_commit":
            raise RuntimeError("Simulated mid-import crash")

    importer = HermesImporter(src, dst)
    with pytest.raises(RuntimeError, match="Simulated mid-import crash"):
        importer.run(dry_run=False, fault_injector=_boom)

    # SQLite transaction MUST have rolled back cleanly (0 rows in all tables)
    conn = sqlite3.connect(str(dst / "modular_gateway.sqlite3"))
    try:
        for table in ("sessions", "messages", "projects", "scheduled_jobs", "imported_skills", "hermes_import_ledger"):
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            assert count == 0, f"Table {table} was not rolled back!"
    finally:
        conn.close()

    # Staged files MUST have been cleaned up on rollback
    assert not (dst / "imported_memory" / "hermes" / "MEMORY.md").exists()
    assert not (dst / "imported_hermes_profile.json").exists()
    quarantined_files = [p for p in (dst / "skills_quarantine").rglob("*") if p.is_file()] if (dst / "skills_quarantine").exists() else []
    assert quarantined_files == []

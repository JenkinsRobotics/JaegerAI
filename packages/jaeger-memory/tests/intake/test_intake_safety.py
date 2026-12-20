"""Static and store-level guards for the intake slice: read-only opens only, no network or model calls,
no skipped tests, zero code-health findings (the workforce-push ratchet), sources off by default, and the store's
own contract (idempotent upsert, cited search)."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import pytest

from jaeger_memory.intake import AIChatReader, DesktopCodeReader, IntakeStore
from jaeger_memory.intake.readers import base

INTAKE_SRC = Path(base.__file__).resolve().parent.parent
INTAKE_TESTS = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[4]
_SPEC = importlib.util.spec_from_file_location("jaeger_intake_check_health", REPO_ROOT / "scripts" / "check_health.py")
assert _SPEC is not None and _SPEC.loader is not None
check_health = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = check_health
_SPEC.loader.exec_module(check_health)
FORBIDDEN_MODULES = {"socket", "subprocess", "requests", "httpx", "aiohttp", "urllib", "smtplib", "ftplib", "telnetlib",
                     "openai", "anthropic", "ollama", "paramiko", "websocket", "websockets"}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND | getattr(os, "O_EXCL", 0)


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
    return found


def test_intake_source_has_no_network_subprocess_or_model_paths() -> None:
    # KI-2 loopback-only Ollama clients (index.py, triage.py) and base.py (urllib.parse.quote)
    # have dedicated loopback/no-cloud guards in test_guards.py and test_triage.py.
    loopback_modules = {"index.py", "triage.py"}
    for path in sorted(INTAKE_SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        allowed = ({"urllib", "socket"} if path.name in loopback_modules else ({"urllib"} if path.name == "base.py" else set()))
        forbidden = FORBIDDEN_MODULES - allowed
        assert not _imports(path) & forbidden, f"{path.name}: {_imports(path) & forbidden}"
        if path.name not in loopback_modules:
            assert not re.search(r"https?://|127\.0\.0\.1|localhost|:11434|:cloud\b", text), path.name


def test_intake_opens_files_read_only_and_foreign_databases_read_only() -> None:
    assert base.READ_ONLY_FLAGS & WRITE_FLAGS == 0
    for path in sorted(INTAKE_SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"O_WRONLY|O_RDWR|O_CREAT|O_TRUNC|O_APPEND", text), path.name
        check_text = re.sub(r"def _copy_into_snapshot[\s\S]*?shutil\.copyfileobj\(handle, out\)", "", text) if path.name == "base.py" else text
        assert not re.search(r"open\([^)]*['\"]w", check_text), path.name
        if path.name not in ("base.py", "store.py"):
            assert "sqlite3.connect" not in text, f"{path.name} must open SQLite only through base.open_sqlite_readonly"
    bases = (INTAKE_SRC / "readers/base.py").read_text(encoding="utf-8")
    assert "mode=ro" in bases and "query_only=ON" in bases
    desktop = (INTAKE_SRC / "readers/desktop_code.py").read_text(encoding="utf-8")
    assert not re.search(r"\.read_text\(|\.read_bytes\(|\bopen\(", desktop), \
        "desktop_code must read docs and sources only through base.read_bytes (lstat cap, O_RDONLY|O_NOFOLLOW, bounded read)"


def test_intake_source_files_have_zero_code_health_findings() -> None:
    """workforce-push runs scripts/check_health.py as a blocking ratchet: a new file must have 0 findings, and any
    intentional boundary must carry an explicit `# health: allow <RULE> -- <why>` so it stays reviewable."""
    ki4_files = [INTAKE_SRC / "readers" / n for n in ("ai_chat_dbs.py", "ai_chat_model.py", "ai_chat_tools.py", "ai_chats.py", "desktop_code.py")]
    findings = [finding for path in ki4_files
                for finding in check_health.analyze_source(path.read_text(encoding="utf-8"), path.name)]
    assert findings == []


def test_readonly_sqlite_open_refused_falls_back_to_a_private_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When a store refuses mode=ro, the reader copies db (+wal) to a private temp dir, reads that, and removes it;
    the foreign store directory never gains -wal/-shm/journal files."""
    home = tmp_path / "home"
    (home / "store").mkdir(parents=True)
    db = home / "store/chat.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE t(x TEXT)")
        conn.execute("INSERT INTO t VALUES ('snapshot fallback works')")
    real_connect = sqlite3.connect
    attempts: list[str] = []

    def refuse_readonly(database, *args, **kwargs):
        attempts.append(str(database))
        if "mode=ro" in str(database):
            raise sqlite3.OperationalError("unable to open database file")
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", refuse_readonly)
    with base.open_sqlite_readonly(db) as conn:
        assert conn.execute("SELECT x FROM t").fetchone()[0] == "snapshot fallback works"
    assert len(attempts) == 2 and "mode=ro" in attempts[0]
    assert not Path(attempts[1]).is_relative_to(home), "the fallback must read a private temp copy, not the store"
    assert not Path(attempts[1]).parent.exists(), "the private copy is removed afterwards"
    assert sorted(p.name for p in (home / "store").iterdir()) == ["chat.db"]


def test_reader_body_errors_propagate_from_the_readonly_connection(tmp_path: Path) -> None:
    """A sqlite error raised by the reader's own query on the direct mode=ro connection surfaces as that error
    (with the connection closed), never masked by a second yield or a snapshot copy."""
    db = tmp_path / "store.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE t(x TEXT)")
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        with base.open_sqlite_readonly(db) as conn:
            conn.execute("SELECT * FROM missing")
    assert not db.with_name(db.name + "-wal").exists() and not db.with_name(db.name + "-shm").exists()


def test_intake_tests_never_skip_or_xfail() -> None:
    for path in sorted(INTAKE_TESTS.glob("*.py")):
        assert not re.search(r"pytest\.(skip|xfail|skipif|importorskip)|@pytest\.mark\.skip", path.read_text(encoding="utf-8")), path.name


def test_sources_are_listed_and_disabled_until_the_owner_enables_them(tmp_path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    reader = AIChatReader(tmp_path / "home")
    for tool in reader.SOURCES:
        assert reader.ingest(store, tool)["status"] == "ok"
    DesktopCodeReader(tmp_path / "home").ingest(store)
    names = {row["name"]: row for row in store.sources()}
    assert set(names) == {f"ai_{tool}" for tool in reader.SOURCES} | {"desktop_code"}
    assert all(row["enabled"] == 0 for row in names.values())
    table_keys = {"sources", "items", "watermarks", "identities", "actions", "drafts", "knowledge_writes", "backfill_progress"}
    assert (set(store.counts()) - table_keys) <= set(names)


def test_store_upsert_search_and_watermark_round_trip(tmp_path) -> None:
    from jaeger_memory.intake.readers.base import Item

    store = IntakeStore(tmp_path / "intake.sqlite3")
    first = Item("mail", "m1", title="Servo parts order", text="Order the  servo  parts\nfrom the vendor", ts=10.0, link="message://a")
    twin = Item("notes", "n1", title="Copy", text="Order the servo parts\nfrom the vendor", ts=11.0, link="notes://b")
    assert store.upsert([first, twin]) == {"added": 2, "revised": 0, "unchanged": 0}
    rows = {row["source"]: store.item(row["item_id"]) for row in store.search("servo parts")}
    assert set(rows) == {"mail", "notes"} and rows["mail"]["content_hash"] == rows["notes"]["content_hash"]
    assert store.upsert([first, twin]) == {"added": 0, "revised": 0, "unchanged": 2}
    first.text = "Order the servo parts from the vendor, plus a spare"
    assert store.upsert([first]) == {"added": 0, "revised": 1, "unchanged": 0}
    assert store.search("spare")[0]["source"] == "mail" and len(store.search("servo parts")) == 2
    assert [row["source"] for row in store.search("", limit=10)] == ["notes", "mail"], "empty query lists newest first"
    assert store.search("servo", source="mail")[0]["source"] == "mail" and store.search("servo", source="codex") == []
    store.set_watermark("mail", {"a": [1, 2]})
    assert store.watermark("mail") == {"a": [1, 2]} and store.watermark("nothing") == {}
    store.set_source("mail", status="needs_permission", error="Full Disk Access missing")
    store.set_source("mail", status="ok", enabled=True)
    row = next(r for r in store.sources() if r["name"] == "mail")
    assert row["status"] == "ok" and row["enabled"] == 1 and row["last_error"] is None
    assert json.loads(store.item(rows["mail"]["item_id"])["extra_json"]) == {}

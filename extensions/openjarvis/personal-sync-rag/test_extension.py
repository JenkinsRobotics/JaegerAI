"""Isolated pytest suite for extensions/openjarvis/personal-sync-rag."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import os
from pathlib import Path
from typing import Any


class _StubContext:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self.tools: dict[str, Any] = {}
        self.slots: dict[str, Any] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def register_slot(self, slot_type: str, impl: Any) -> None:
        self.slots[slot_type] = impl


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("oj_personal_sync_rag_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rrf_fuse_combines_rankings() -> None:
    mod = _load_module()
    bm25 = [("doc-a", 10.0), ("doc-b", 5.0), ("doc-c", 1.0)]
    meta = [("doc-b", 2.0), ("doc-a", 1.5), ("doc-d", 0.5)]
    fused = mod.rrf_fuse([bm25, meta], k=60)
    top_ids = [doc_id for doc_id, _ in fused[:2]]
    assert set(top_ids) == {"doc-a", "doc-b"}
    assert fused[0][1] > fused[2][1]


def test_incremental_sync_watermark_never_misses_concurrent_edit(tmp_path: Path) -> None:
    mod = _load_module()
    vault = tmp_path / "vault"
    vault.mkdir()
    note_a = vault / "architecture.md"
    note_a.write_text("# Jaeger Architecture\nSQLite WAL and #localai notes.\n", encoding="utf-8")

    db_path = tmp_path / "sync.db"
    engine = mod.IncrementalSyncEngine(db_path)

    t0 = datetime.now(timezone.utc)
    os.utime(note_a, (t0.timestamp() - 10, t0.timestamp() - 10))

    # Simulate a concurrent edit happening AFTER sync_started_at (t0) during the first sync.
    note_b = vault / "concurrent.md"

    def _concurrent_edit() -> None:
        note_b.write_text("# Concurrent Note\nAdded while sync was running #sync.\n", encoding="utf-8")
        os.utime(note_b, (t0.timestamp() + 5, t0.timestamp() + 5))

    res1 = engine.sync_markdown_folder(
        vault,
        connector_id="obsidian",
        now_fn=lambda: t0,
        on_before_commit=_concurrent_edit,
    )
    assert res1["ingested"] == 1
    assert res1["watermark"] == t0.isoformat()

    # Second sync must pick up note_b because watermark was captured BEFORE scan.
    t1 = t0 + timedelta(seconds=30)
    res2 = engine.sync_markdown_folder(vault, connector_id="obsidian", now_fn=lambda: t1)
    assert res2["ingested"] == 1
    assert res2["skipped"] == 1

    search_res = engine.search("concurrent sync", top_k=3, connector_id="obsidian")
    assert search_res["count"] >= 1
    assert search_res["hits"][0]["title"] == "Concurrent Note"
    assert search_res["hits"][0]["bm25_rank"] == 1
    engine.close()


def test_register_tools_and_teardown(tmp_path: Path) -> None:
    mod = _load_module()
    vault = tmp_path / "notes"
    vault.mkdir()
    (vault / "omlx.md").write_text("# oMLX Memory Budget\nApple Silicon 32 GB budget #omlx\n", encoding="utf-8")

    ctx = _StubContext({"db_path": str(tmp_path / "rag.db")})
    mod.register(ctx)
    assert "sync_personal_folder" in ctx.tools
    assert "search_personal_knowledge" in ctx.tools
    assert "connector" in ctx.slots

    sync_out = ctx.tools["sync_personal_folder"]({"folder_path": str(vault), "db_path": str(tmp_path / "rag.db")})
    assert sync_out["ingested"] == 1
    search_out = ctx.tools["search_personal_knowledge"](
        {"query": "Apple Silicon oMLX", "top_k": 3, "db_path": str(tmp_path / "rag.db")}
    )
    assert search_out["count"] == 1
    assert search_out["hits"][0]["title"] == "oMLX Memory Budget"
    mod.teardown()

"""Tests for the unified `knowledge_search` Gateway agent tool."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools.tools_knowledge_unified import (
    VALID_KNOWLEDGE_SOURCES,
    build_unified_knowledge_facade,
    register_knowledge_unified_tools,
)
from jaeger_memory import LocalWikiStore, PersistentLearningStore, SqliteStateMemory
from jaeger_tools import ToolRegistry


class _FakeKnowledgeIndex:
    def __init__(self, hits: list[dict[str, Any]] | None = None, *, fail: bool = False) -> None:
        self._hits = hits or []
        self._fail = fail

    def search(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        if self._fail:
            raise RuntimeError("index offline")
        q = query.lower()
        return [h for h in self._hits if q in (h.get("title", "") + " " + h.get("snippet", "")).lower()][:limit]


def _seed_youtube_kb_db(db_path: Path, card_path: Path) -> None:
    card_path.write_text(
        "# Local Rust Quantization Benchmarks\nDetailed Apple Silicon M4 Max quantization benchmarks and memory tips.\n",
        encoding="utf-8",
    )
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """CREATE TABLE playlist_kb_cards (
                video_id TEXT PRIMARY KEY,
                title TEXT,
                channel TEXT,
                card_path TEXT,
                view_count INTEGER,
                like_rate_pct REAL,
                ingested_at REAL
            )"""
        )
        conn.execute(
            """INSERT INTO playlist_kb_cards
               (video_id, title, channel, card_path, view_count, like_rate_pct, ingested_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ("vid_quant_01", "Quantization Deep Dive", "Systems Lab", str(card_path), 14200, 98.4, 1730000000.0),
        )


def _make_runtime(tmp_path: Path, *, fail_index: bool = False) -> SimpleNamespace:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)

    memory = SqliteStateMemory(state_dir)
    memory.remember("quantization_pref", "Prefer 4-bit MLX quantization on Apple Silicon", subject="user")

    learning = PersistentLearningStore(state_dir)
    learning.record(
        kind="learned_knowledge",
        summary="MLX quantization keeps memory under 24 GB on Apple Silicon.",
        tags=["quantization", "mlx"],
        confidence=0.92,
        generalized=True,
    )

    wiki = LocalWikiStore(state_dir / "wiki")
    wiki.write_page(
        section="concepts",
        name="quantization-guide",
        content="# Quantization Guide\nUse 4-bit quantization for local LLM inference on Apple Silicon.\n",
    )

    k_index = _FakeKnowledgeIndex(
        [
            {
                "source": "notes",
                "title": "Quantization Architecture Notes",
                "snippet": "Comparison of GGUF and MLX quantization latency.",
                "score": 9.5,
                "link": "intake://notes/quant-arch",
                "ts": 1730000100.0,
            }
        ],
        fail=fail_index,
    )

    yt_db = state_dir / "youtube_references.sqlite3"
    _seed_youtube_kb_db(yt_db, tmp_path / "yt_card.md")

    from jaeger_gateway import GatewayStore
    from jaeger_gateway.plugin_runtime import PluginRuntime

    plugins = PluginRuntime(GatewayStore(state_dir / "gateway.sqlite3"))
    plugins.install("youtube-director")
    assert plugins.set_enabled("youtube-director", True)["loaded"]
    return SimpleNamespace(
        plugin_runtime=plugins,
        portable_core=True,
        state_dir=state_dir,
        tools=ToolRegistry(workspace=tmp_path),
        memory=memory,
        learning=learning,
        wiki=wiki,
        knowledge_index=k_index,
        youtube_kb=None,
    )


def test_knowledge_search_aggregates_all_five_stores_with_citations(tmp_path: Path) -> None:
    runtime = _make_runtime(tmp_path)
    reg = make_tool_registrar(runtime)
    register_knowledge_unified_tools(runtime, reg)

    spec = runtime.tools.get_spec("knowledge_search")
    assert spec is not None
    assert spec.read_only is True
    assert spec.source == "jaeger-memory"

    res = spec.handler({"query": "quantization", "limit": 20})
    assert res.ok is True
    payload = json.loads(res.output)
    assert payload["ok"] is True
    assert set(payload["available_sources"]) == set(VALID_KNOWLEDGE_SOURCES)
    assert payload["degraded_sources"] == {}

    found_sources = {hit["source"] for hit in payload["hits"]}
    assert found_sources == set(VALID_KNOWLEDGE_SOURCES)
    assert payload["total_hits"] == len(payload["hits"])
    assert len(payload["citations"]) == len(payload["hits"])
    for hit in payload["hits"]:
        assert hit["citation"].startswith(f"[{hit['source']}] ")
        assert hit["provenance"]
        assert 0.0 <= hit["score"] <= 1.0


def test_knowledge_search_source_filter_and_graceful_degradation(tmp_path: Path) -> None:
    runtime = _make_runtime(tmp_path, fail_index=True)
    reg = make_tool_registrar(runtime)
    register_knowledge_unified_tools(runtime, reg)
    spec = runtime.tools.get_spec("knowledge_search")
    assert spec is not None

    # Full search reports degraded knowledge_index while still returning other 4 stores
    res_all = spec.handler({"query": "quantization", "limit": 10})
    assert res_all.ok is True
    data_all = json.loads(res_all.output)
    assert "knowledge_index" in data_all["degraded_sources"]
    assert {"memory", "learning", "wiki", "youtube_kb"} <= {h["source"] for h in data_all["hits"]}

    # Filtered search restricts hits strictly to requested stores
    res_filtered = spec.handler({"query": "quantization", "sources": ["wiki", "youtube_kb"], "limit": 10})
    assert res_filtered.ok is True
    data_filtered = json.loads(res_filtered.output)
    assert {h["source"] for h in data_filtered["hits"]} == {"wiki", "youtube_kb"}
    assert data_filtered["degraded_sources"] == {}


def test_knowledge_search_validation_errors(tmp_path: Path) -> None:
    runtime = _make_runtime(tmp_path)
    reg = make_tool_registrar(runtime)
    register_knowledge_unified_tools(runtime, reg)
    spec = runtime.tools.get_spec("knowledge_search")
    assert spec is not None

    empty_res = spec.handler({"query": "   "})
    assert empty_res.ok is False
    assert "query" in (empty_res.error or "").lower()

    bad_src = spec.handler({"query": "quantization", "sources": ["nonexistent_store"]})
    assert bad_src.ok is False
    assert "unsupported" in (bad_src.error or "").lower()


def test_build_unified_knowledge_facade_reuses_attached_facade(tmp_path: Path) -> None:
    runtime = _make_runtime(tmp_path)
    facade = build_unified_knowledge_facade(runtime)
    runtime.unified_knowledge = facade
    assert build_unified_knowledge_facade(runtime) is facade
    assert set(facade.available_sources()) == set(VALID_KNOWLEDGE_SOURCES)
    with pytest.raises(ValueError):
        # Verify register_knowledge_unified_tools validates bad min_score cleanly via wrapped ToolResult
        res = runtime.tools.get_spec("knowledge_search")
        if res is None:
            register_knowledge_unified_tools(runtime, make_tool_registrar(runtime))
            res = runtime.tools.get_spec("knowledge_search")
        assert res is not None
        out = res.handler({"query": "quantization", "min_score": "not-a-number"})
        assert out.ok is False
        raise ValueError(out.error)


def test_disabled_studio_excludes_cached_youtube_knowledge(tmp_path: Path) -> None:
    from jaeger_gateway.tools.tools_knowledge_unified import (
        build_unified_knowledge_facade,
    )

    runtime = _make_runtime(tmp_path)
    runtime.unified_knowledge = build_unified_knowledge_facade(runtime)
    register_knowledge_unified_tools(runtime, make_tool_registrar(runtime))
    runtime.plugin_runtime.set_enabled("youtube-director", False)
    result = runtime.tools.execute("knowledge_search", {"query": "quantization"})
    assert result.ok
    payload = json.loads(result.output)
    assert "youtube_kb" not in payload["available_sources"]
    assert all(hit["source"] != "youtube_kb" for hit in payload["hits"])

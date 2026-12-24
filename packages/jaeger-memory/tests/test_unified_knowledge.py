"""Unit tests for UnifiedKnowledgeFacade across all JaegerAI knowledge stores."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

from jaeger_memory import (
    KnowledgeHit,
    LocalWikiStore,
    PersistentLearningStore,
    SqliteStateMemory,
    UnifiedKnowledgeFacade,
    WikiStoreProtocol,
)


def _create_youtube_kb_db(tmp_path: Path) -> Path:
    card_path = tmp_path / "yt_hook_card.md"
    card_path.write_text(
        "# 30-Second Retention Hooks\n\n"
        "## Subject Knowledge\n- Visual proof in the opening 15 seconds improves retention pacing.\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "youtube_references.sqlite3"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """CREATE TABLE playlist_kb_cards (
                video_id TEXT PRIMARY KEY,
                playlist_id TEXT NOT NULL,
                playlist_item_id TEXT NOT NULL,
                title TEXT NOT NULL,
                channel TEXT NOT NULL,
                card_path TEXT NOT NULL,
                view_count INTEGER,
                like_rate_pct REAL,
                ingested_at REAL NOT NULL
            )"""
        )
        conn.execute(
            """INSERT INTO playlist_kb_cards
               (video_id, playlist_id, playlist_item_id, title, channel, card_path, view_count, like_rate_pct, ingested_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "vid_hook_99",
                "PL123",
                "ITEM_99",
                "Retention Pacing Masterclass",
                "Creator Lab",
                str(card_path),
                98_000,
                5.4,
                time.time(),
            ),
        )
        conn.commit()
    return db_path


class _StubKnowledgeIndex:
    def search(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        if "retention" not in query.lower():
            return []
        return [
            {
                "item_id": "mail:msg_42",
                "source": "mail",
                "title": "Q4 Retention Pacing Notes",
                "link": "mail://msg_42",
                "snippet": "Keep video opening hook pacing under 15 seconds.",
                "score": 0.032,
                "ts": 1_700_000_500.0,
                "match": "hybrid",
            }
        ][:limit]


class _BrokenStore:
    def search(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        raise RuntimeError(f"backend offline for {query}")


def test_unified_search_combines_all_five_stores_with_normalized_citations(tmp_path: Path) -> None:
    memory_store = SqliteStateMemory(tmp_path / "memory_state")
    memory_store.remember("pacing_rule", "Video retention pacing target is 3-second visual cuts", subject="studio")

    learning_store = PersistentLearningStore(tmp_path / "learning_state")
    learning_store.add(
        scope="global",
        subject="Retention Pacing Playbook",
        content="Use visual proof during the first 15 seconds to sustain retention pacing.",
        tags=["youtube", "retention", "pacing"],
        importance=0.9,
    )

    wiki_store = LocalWikiStore(tmp_path / "wiki")
    assert isinstance(wiki_store, WikiStoreProtocol)
    wiki_store.write_page(
        section="concepts",
        name="retention-pacing",
        content="# Retention Pacing\nStructured B-roll cadence improves retention pacing across tutorials.\n",
    )

    yt_db = _create_youtube_kb_db(tmp_path)

    facade = UnifiedKnowledgeFacade(
        memory_store=memory_store,
        learning_store=learning_store,
        wiki_store=wiki_store,
        knowledge_index=_StubKnowledgeIndex(),
        youtube_kb_db=yt_db,
    )

    assert facade.available_sources() == ["memory", "learning", "wiki", "knowledge_index", "youtube_kb"]

    hits = facade.search("retention pacing", limit=10)
    sources_found = {h.source for h in hits}
    assert sources_found == {"memory", "learning", "wiki", "knowledge_index", "youtube_kb"}
    assert all(isinstance(h, KnowledgeHit) for h in hits)
    assert all(0.0 <= h.score <= 1.0 for h in hits)
    assert all(bool(h.provenance) and bool(h.title) and bool(h.snippet) for h in hits)

    # Sorted descending by score
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)

    # Citation format and dict serialization
    sample = hits[0]
    assert f"[{sample.source}]" in sample.citation()
    assert sample.provenance in sample.citation()
    assert sample.to_dict()["provenance"] == sample.provenance

    # Source filter restricts output cleanly
    only_yt = facade.search("retention pacing", sources={"youtube_kb"})
    assert len(only_yt) == 1
    assert only_yt[0].source == "youtube_kb"
    assert "vid_hook_99" in only_yt[0].provenance


def test_graceful_degradation_when_stores_absent_or_raising(tmp_path: Path) -> None:
    empty = UnifiedKnowledgeFacade()
    assert empty.available_sources() == []
    assert empty.search("anything") == []

    wiki_store = LocalWikiStore(tmp_path / "wiki")
    wiki_store.write_page(
        section="notes",
        name="autonomy-spec",
        content="# Autonomy Spec\nFail-closed approvals protect destructive playlist cleanup.\n",
    )

    facade = UnifiedKnowledgeFacade(
        wiki_store=wiki_store,
        knowledge_index=_BrokenStore(),
        youtube_kb=_BrokenStore(),
    )

    diag = facade.search_with_diagnostics("fail-closed approvals")
    assert diag["total_hits"] == 1
    assert diag["hits"][0]["source"] == "wiki"
    assert "knowledge_index" in diag["degraded_sources"]
    assert "youtube_kb" in diag["degraded_sources"]
    assert "RuntimeError" in facade.last_errors["knowledge_index"]

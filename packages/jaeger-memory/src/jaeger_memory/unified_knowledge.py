"""Unified cited hybrid knowledge search facade across JaegerAI memory stores.

Combines heterogeneous stores through duck-typed protocols with zero cross-package
coupling:
- `MemoryStore` / `SqliteStateMemory` (key-value facts)
- `PersistentLearningStore` (scoped learnings & preferences)
- `LocalWikiStore` (local Markdown knowledge wiki)
- `KnowledgeIndex` (FTS5 + local embedding intake index)
- YouTube Playlist Knowledge Base cards (duck-typed provider or SQLite path)

Returns normalized `KnowledgeHit` entries sorted by relevance and recency,
degrading gracefully whenever any backing store is absent or raises an error.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) >= 2}


def _overlap_score(query_tokens: set[str], text: str) -> float:
    if not query_tokens:
        return 0.5
    doc_tokens = _tokens(text)
    return (len(query_tokens & doc_tokens) / len(query_tokens)) if doc_tokens else 0.0


def _clamp_score(value: float) -> float:
    return round(max(0.0, min(1.0, float(value))), 4)


def _clean_snippet(text: str, *, max_chars: int = 240) -> str:
    collapsed = " ".join(str(text or "").split())
    return collapsed if len(collapsed) <= max_chars else collapsed[: max_chars - 1].rstrip() + "…"


def _field(obj: Any, *keys: str, default: Any = None) -> Any:
    """Read the first present non-None field from either a Mapping or an object."""
    is_map = isinstance(obj, Mapping)
    for key in keys:
        val = obj.get(key) if is_map else getattr(obj, key, None)
        if val is not None and val != "":
            return val
    return default


@dataclass(slots=True)
class KnowledgeHit:
    """Normalized cited search hit returned by `UnifiedKnowledgeFacade`."""

    source: str
    title: str
    snippet: str
    score: float
    provenance: str
    updated_at: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def citation(self) -> str:
        return f"[{self.source}] {self.title} ({self.provenance})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "title": self.title,
            "snippet": self.snippet,
            "score": self.score,
            "provenance": self.provenance,
            "updated_at": self.updated_at,
            "citation": self.citation(),
            "metadata": dict(self.metadata),
        }


@runtime_checkable
class MemoryStoreProtocol(Protocol):
    """Duck-typed contract for fact memory stores (e.g. `SqliteStateMemory`)."""

    def recall(self, key: str, *, subject: str = "user") -> str | None: ...


@runtime_checkable
class LearningStoreProtocol(Protocol):
    """Duck-typed contract for `PersistentLearningStore`."""

    def recall(self, query: str, *, limit: int = 8) -> Sequence[Any]: ...


@runtime_checkable
class WikiStoreProtocol(Protocol):
    """Duck-typed contract for `LocalWikiStore`."""

    def search(self, query: str, *, limit: int = 10) -> Sequence[Mapping[str, Any]]: ...


@runtime_checkable
class KnowledgeIndexProtocol(Protocol):
    """Duck-typed contract for `KnowledgeIndex`."""

    def search(self, query: str, *, limit: int = 10) -> Sequence[Any]: ...


@runtime_checkable
class YouTubeKBProtocol(Protocol):
    """Duck-typed contract for a YouTube Playlist KB search provider."""

    def search(self, query: str, *, limit: int = 10) -> Sequence[Mapping[str, Any]]: ...


class UnifiedKnowledgeFacade:
    """Single cited hybrid search entrypoint across all JaegerAI knowledge stores."""

    def __init__(
        self,
        *,
        memory_store: Any | None = None,
        learning_store: Any | None = None,
        wiki_store: Any | None = None,
        knowledge_index: Any | None = None,
        youtube_kb: Any | None = None,
        youtube_kb_db: Path | str | None = None,
        source_weights: Mapping[str, float] | None = None,
    ) -> None:
        self._memory_store = memory_store
        self._learning_store = learning_store
        self._wiki_store = wiki_store
        self._knowledge_index = knowledge_index
        self._youtube_kb = youtube_kb
        self._youtube_kb_db = Path(youtube_kb_db) if youtube_kb_db is not None else None
        self._weights: dict[str, float] = {
            "memory": 1.0,
            "learning": 1.0,
            "wiki": 1.0,
            "knowledge_index": 1.0,
            "youtube_kb": 1.0,
        }
        if source_weights:
            self._weights.update({str(k): max(0.1, float(v)) for k, v in source_weights.items()})
        self.last_errors: dict[str, str] = {}

    def available_sources(self) -> list[str]:
        """Return the names of currently configured backing stores."""
        present: list[str] = []
        if self._memory_store is not None:
            present.append("memory")
        if self._learning_store is not None:
            present.append("learning")
        if self._wiki_store is not None:
            present.append("wiki")
        if self._knowledge_index is not None:
            present.append("knowledge_index")
        if self._youtube_kb is not None or self._youtube_kb_db is not None:
            present.append("youtube_kb")
        return present

    def _query_memory(self, query: str, q_tokens: set[str], limit: int) -> list[KnowledgeHit]:
        store = self._memory_store
        if store is None:
            return []
        weight = self._weights.get("memory", 1.0)
        hits: list[KnowledgeHit] = []

        if callable(getattr(store, "search", None)):
            for idx, item in enumerate(store.search(query, limit=limit) or ()):
                title = str(_field(item, "title", "key", default="memory"))
                snippet = _clean_snippet(_field(item, "snippet", "value", "content", default=""))
                subj = _field(item, "subject", default="user")
                prov = str(_field(item, "provenance", default=f"memory://{subj}/{_field(item, 'key', default=idx)}"))
                raw_score = float(_field(item, "score", default=_overlap_score(q_tokens, f"{title} {snippet}") or 0.5))
                hits.append(
                    KnowledgeHit(
                        source="memory",
                        title=title,
                        snippet=snippet,
                        score=_clamp_score(min(1.0, raw_score) * weight),
                        provenance=prov,
                        updated_at=float(_field(item, "updated_at", default=0.0)),
                    )
                )
            return hits[:limit]

        db_path = getattr(store, "db_path", None) or getattr(store, "_db_path", None)
        if db_path is not None and Path(db_path).is_file():
            with sqlite3.connect(str(db_path)) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "facts" in tables:
                    rows = conn.execute(
                        "SELECT subject, key, value, category, updated_at FROM facts ORDER BY updated_at DESC"
                    ).fetchall()
                    for subject, key, value, category, updated_at in rows:
                        overlap = _overlap_score(q_tokens, f"{subject} {key} {value} {category or ''}")
                        if q_tokens and overlap <= 0.0:
                            continue
                        key_boost = 0.2 if (q_tokens and q_tokens & _tokens(str(key))) else 0.0
                        hits.append(
                            KnowledgeHit(
                                source="memory",
                                title=f"{subject}:{key}",
                                snippet=_clean_snippet(str(value)),
                                score=_clamp_score(min(1.0, 0.75 * overlap + key_boost) * weight),
                                provenance=f"memory://{subject}/{key}",
                                updated_at=float(updated_at or 0.0),
                                metadata={"subject": str(subject), "key": str(key), "category": category},
                            )
                        )
            hits.sort(key=lambda h: (-h.score, -h.updated_at))
            return hits[:limit]

        if callable(getattr(store, "recall", None)):
            val = store.recall(query.strip())
            if val is not None:
                hits.append(
                    KnowledgeHit(
                        source="memory",
                        title=query.strip(),
                        snippet=_clean_snippet(str(val)),
                        score=_clamp_score(0.9 * weight),
                        provenance=f"memory://user/{query.strip()}",
                    )
                )
        return hits[:limit]

    def _query_learning(self, query: str, q_tokens: set[str], limit: int) -> list[KnowledgeHit]:
        store = self._learning_store
        if store is None or not callable(getattr(store, "recall", None)):
            return []
        weight = self._weights.get("learning", 1.0)
        try:
            entries = list(store.recall(query, limit=limit, stamp_recall=False) or ())
        except TypeError:
            entries = list(store.recall(query, limit=limit) or ())

        hits: list[KnowledgeHit] = []
        total = max(1, len(entries))
        for idx, entry in enumerate(entries):
            eid = str(_field(entry, "entry_id", "id", default=idx))
            subject = str(_field(entry, "subject", "title", default="learning"))
            content = str(_field(entry, "content", "snippet", default=""))
            scope = str(_field(entry, "scope", default="global"))
            importance = float(_field(entry, "importance", default=0.6))
            updated_at = float(_field(entry, "updated_at", default=0.0))
            tags = list(_field(entry, "tags", default=()) or ())
            overlap = _overlap_score(q_tokens, f"{subject} {content} {' '.join(str(t) for t in tags)}")
            rank_prior = 1.0 - (idx / (total + 1)) * 0.25
            hits.append(
                KnowledgeHit(
                    source="learning",
                    title=subject,
                    snippet=_clean_snippet(content),
                    score=_clamp_score((0.55 * overlap + 0.25 * min(1.0, importance) + 0.20 * rank_prior) * weight),
                    provenance=f"learning://{eid}",
                    updated_at=updated_at,
                    metadata={"entry_id": eid, "scope": scope, "tags": tags},
                )
            )
        return hits[:limit]

    def _query_wiki(self, query: str, q_tokens: set[str], limit: int) -> list[KnowledgeHit]:
        store = self._wiki_store
        if store is None or not callable(getattr(store, "search", None)):
            return []
        weight = self._weights.get("wiki", 1.0)
        raw_hits = [h for h in (store.search(query, limit=limit) or ()) if isinstance(h, Mapping)]
        if not raw_hits:
            return []
        max_raw = max((float(h.get("score") or 1.0) for h in raw_hits), default=1.0)
        wiki_root = getattr(store, "root", None)
        hits: list[KnowledgeHit] = []
        for item in raw_hits:
            rel_path = str(item.get("path") or "")
            name = str(item.get("name") or rel_path.rsplit("/", 1)[-1] or "wiki")
            snippet = _clean_snippet(str(item.get("snippet") or ""))
            norm = float(item.get("score") or 1.0) / max(1.0, max_raw)
            overlap = _overlap_score(q_tokens, f"{rel_path} {name} {snippet}")
            updated_at = float(item.get("mtime") or item.get("updated_at") or 0.0)
            if updated_at == 0.0 and wiki_root is not None and rel_path:
                try:
                    updated_at = float((Path(wiki_root) / rel_path).stat().st_mtime)
                except OSError:
                    updated_at = 0.0
            hits.append(
                KnowledgeHit(
                    source="wiki",
                    title=name,
                    snippet=snippet,
                    score=_clamp_score((0.55 * norm + 0.45 * overlap) * weight),
                    provenance=f"wiki://{rel_path}" if rel_path else f"wiki://{name}",
                    updated_at=updated_at,
                    metadata={"section": str(item.get("section") or ""), "path": rel_path},
                )
            )
        return hits[:limit]

    def _query_knowledge_index(self, query: str, q_tokens: set[str], limit: int) -> list[KnowledgeHit]:
        index = self._knowledge_index
        if index is None or not callable(getattr(index, "search", None)):
            return []
        weight = self._weights.get("knowledge_index", 1.0)
        raw_hits = list(index.search(query, limit=limit) or ())
        if not raw_hits:
            return []
        max_raw = max((float(_field(h, "score", default=0.0)) for h in raw_hits), default=0.0)
        hits: list[KnowledgeHit] = []
        for idx, item in enumerate(raw_hits):
            sub_source = str(_field(item, "source", default="index"))
            title = str(_field(item, "title", "item_id", default="document"))
            snippet = _clean_snippet(_field(item, "snippet", "chunk", default=""))
            prov = str(_field(item, "link", "wiki_path", "item_id", default=f"index://{idx}"))
            raw_score = float(_field(item, "score", default=0.0))
            ts = float(_field(item, "ts", "updated_at", default=0.0))
            rel_rank = (raw_score / max_raw) if max_raw > 0 else max(0.2, 1.0 - idx * 0.1)
            overlap = _overlap_score(q_tokens, f"{title} {snippet}")
            hits.append(
                KnowledgeHit(
                    source="knowledge_index",
                    title=title,
                    snippet=snippet,
                    score=_clamp_score((0.60 * rel_rank + 0.40 * overlap) * weight),
                    provenance=prov,
                    updated_at=ts,
                    metadata={"sub_source": sub_source, "match": str(_field(item, "match", default="lexical"))},
                )
            )
        return hits[:limit]

    def _query_youtube_kb(self, query: str, q_tokens: set[str], limit: int) -> list[KnowledgeHit]:
        weight = self._weights.get("youtube_kb", 1.0)
        hits: list[KnowledgeHit] = []

        if self._youtube_kb is not None and callable(getattr(self._youtube_kb, "search", None)):
            for idx, item in enumerate(self._youtube_kb.search(query, limit=limit) or ()):
                if not isinstance(item, Mapping):
                    continue
                vid = str(item.get("video_id") or idx)
                title = str(item.get("title") or vid)
                channel = str(item.get("channel") or "")
                snippet = _clean_snippet(item.get("snippet") or item.get("summary") or f"{title} ({channel})")
                card_path = str(item.get("card_path") or "")
                prov = str(item.get("provenance") or (f"youtube_kb://{vid}#{card_path}" if card_path else f"youtube_kb://{vid}"))
                raw_score = float(item.get("score") or _overlap_score(q_tokens, f"{title} {channel} {snippet}") or 0.5)
                hits.append(
                    KnowledgeHit(
                        source="youtube_kb",
                        title=title,
                        snippet=snippet,
                        score=_clamp_score(min(1.0, raw_score) * weight),
                        provenance=prov,
                        updated_at=float(item.get("ingested_at") or item.get("updated_at") or 0.0),
                        metadata={"video_id": vid, "channel": channel, "card_path": card_path},
                    )
                )
            return hits[:limit]

        db_path = self._youtube_kb_db
        if db_path is None or not db_path.is_file():
            return []
        with sqlite3.connect(str(db_path)) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "playlist_kb_cards" not in tables:
                return []
            rows = conn.execute(
                "SELECT video_id, title, channel, card_path, view_count, like_rate_pct, ingested_at "
                "FROM playlist_kb_cards ORDER BY ingested_at DESC"
            ).fetchall()

        for vid, title, channel, card_path, views, like_rate, ingested_at in rows:
            card_excerpt = ""
            if card_path and Path(str(card_path)).is_file():
                try:
                    card_excerpt = Path(str(card_path)).read_text(encoding="utf-8", errors="replace")[:2000]
                except OSError:
                    card_excerpt = ""
            overlap = _overlap_score(q_tokens, f"{title} {channel} {vid} {card_excerpt}")
            if q_tokens and overlap <= 0.0:
                continue
            title_boost = 0.2 if (q_tokens and q_tokens & _tokens(f"{title} {channel}")) else 0.0
            snippet_src = card_excerpt or f"{title} by {channel} ({int(views or 0):,} views, {float(like_rate or 0.0):.1f}% likes)"
            hits.append(
                KnowledgeHit(
                    source="youtube_kb",
                    title=str(title),
                    snippet=_clean_snippet(snippet_src),
                    score=_clamp_score(min(1.0, 0.75 * overlap + title_boost) * weight),
                    provenance=f"youtube_kb://{vid} ({card_path})" if card_path else f"youtube_kb://{vid}",
                    updated_at=float(ingested_at or 0.0),
                    metadata={"video_id": str(vid), "channel": str(channel), "card_path": str(card_path or ""), "views": int(views or 0)},
                )
            )
        hits.sort(key=lambda h: (-h.score, -h.updated_at))
        return hits[:limit]

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        sources: Sequence[str] | set[str] | None = None,
        min_score: float = 0.0,
    ) -> list[KnowledgeHit]:
        """Run cited hybrid search across all configured stores with graceful degradation."""
        cap = max(1, min(100, int(limit)))
        allowed = {str(s).strip().lower() for s in sources} if sources is not None else None
        q_text = str(query or "").strip()
        q_tokens = _tokens(q_text)
        self.last_errors = {}

        adapters = (
            ("memory", self._query_memory),
            ("learning", self._query_learning),
            ("wiki", self._query_wiki),
            ("knowledge_index", self._query_knowledge_index),
            ("youtube_kb", self._query_youtube_kb),
        )
        per_store_cap = max(cap, 10)
        deduped: dict[tuple[str, str], KnowledgeHit] = {}
        for name, fn in adapters:
            if allowed is not None and name not in allowed:
                continue
            try:
                store_hits = fn(q_text, q_tokens, per_store_cap)
            except Exception as exc:  # noqa: BLE001 - isolate failing stores for graceful degradation
                logger.warning("UnifiedKnowledgeFacade store %s failed: %s", name, exc, exc_info=True)
                self.last_errors[name] = f"{type(exc).__name__}: {exc}"
                continue
            for hit in store_hits:
                if hit.score < min_score:
                    continue
                key = (hit.source, hit.provenance)
                if key not in deduped or hit.score > deduped[key].score:
                    deduped[key] = hit

        return sorted(
            deduped.values(),
            key=lambda h: (-h.score, -h.updated_at, h.source, h.provenance),
        )[:cap]

    def search_with_diagnostics(
        self,
        query: str,
        *,
        limit: int = 10,
        sources: Sequence[str] | set[str] | None = None,
        min_score: float = 0.0,
    ) -> dict[str, Any]:
        """Return search hits alongside active stores and any degraded store errors."""
        hits = self.search(query, limit=limit, sources=sources, min_score=min_score)
        return {
            "query": query,
            "available_sources": self.available_sources(),
            "degraded_sources": dict(self.last_errors),
            "total_hits": len(hits),
            "hits": [h.to_dict() for h in hits],
        }


__all__ = [
    "KnowledgeHit",
    "KnowledgeIndexProtocol",
    "LearningStoreProtocol",
    "MemoryStoreProtocol",
    "UnifiedKnowledgeFacade",
    "WikiStoreProtocol",
    "YouTubeKBProtocol",
]

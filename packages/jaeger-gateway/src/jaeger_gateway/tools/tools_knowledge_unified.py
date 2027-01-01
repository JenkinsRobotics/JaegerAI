"""Unified cited hybrid knowledge search agent tool backed by `UnifiedKnowledgeFacade`.

Exposes `knowledge_search` across MemoryStore, PersistentLearningStore, LocalWikiStore,
KnowledgeIndex, and YouTube Playlist KB cards, returning normalized cited hits with
per-source degradation diagnostics.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from jaeger_memory import UnifiedKnowledgeFacade

from . import ToolRegFn

logger = logging.getLogger(__name__)

VALID_KNOWLEDGE_SOURCES: tuple[str, ...] = (
    "memory",
    "learning",
    "wiki",
    "knowledge_index",
    "youtube_kb",
)
_VALID_SOURCE_SET: frozenset[str] = frozenset(VALID_KNOWLEDGE_SOURCES)


def _resolve_knowledge_index(runtime: Any) -> Any | None:
    """Return an attached KnowledgeIndex, or build one lazily from runtime.intake_store."""
    existing = getattr(runtime, "knowledge_index", None)
    if existing is not None:
        return existing
    intake_store = getattr(runtime, "intake_store", None)
    if intake_store is None:
        return None
    try:
        from jaeger_memory.intake import KnowledgeIndex

        return KnowledgeIndex(intake_store)
    except Exception as exc:
        logger.warning("Could not initialize KnowledgeIndex from runtime.intake_store: %s", exc, exc_info=True)
        return None


def _resolve_youtube_kb_db(runtime: Any, explicit_db: Path | str | None = None) -> Path | None:
    """Resolve an explicit or state_dir-scoped YouTube Playlist KB SQLite database path."""
    if explicit_db is not None:
        return Path(explicit_db)
    configured = getattr(runtime, "youtube_kb_db", None)
    if configured is not None:
        return Path(configured)
    state_dir = getattr(runtime, "state_dir", None)
    if state_dir is not None:
        candidate = Path(state_dir) / "youtube_references.sqlite3"
        if candidate.is_file():
            return candidate
    return None


def build_unified_knowledge_facade(
    runtime: Any,
    *,
    youtube_kb_db: Path | str | None = None,
) -> UnifiedKnowledgeFacade:
    """Construct (or reuse) a `UnifiedKnowledgeFacade` wired to all available runtime stores."""
    from ..director_bridge import director

    enabled = director(runtime) is not None
    existing = getattr(runtime, "unified_knowledge", None) if enabled else None
    if isinstance(existing, UnifiedKnowledgeFacade):
        return existing

    return UnifiedKnowledgeFacade(
        memory_store=getattr(runtime, "memory", None) or getattr(runtime, "memory_store", None),
        learning_store=getattr(runtime, "learning", None) or getattr(runtime, "learning_store", None),
        wiki_store=getattr(runtime, "wiki", None) or getattr(runtime, "wiki_store", None),
        knowledge_index=_resolve_knowledge_index(runtime),
        youtube_kb=getattr(runtime, "youtube_kb", None) if enabled else None,
        youtube_kb_db=_resolve_youtube_kb_db(runtime, youtube_kb_db) if enabled else None,
    )


def _parse_sources(raw: Any) -> list[str] | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
        items = [str(part).strip().lower() for part in raw if str(part).strip()]
    else:
        raise TypeError("`sources` must be a list of source names or a comma-separated string.")

    invalid = [src for src in items if src not in _VALID_SOURCE_SET]
    if invalid:
        raise ValueError(
            f"Unsupported knowledge sources: {', '.join(invalid)}. "
            f"Expected subset of: {', '.join(VALID_KNOWLEDGE_SOURCES)}."
        )
    return items or None


def register_knowledge_unified_tools(
    runtime: Any,
    reg: ToolRegFn,
    *,
    facade: UnifiedKnowledgeFacade | None = None,
) -> None:
    """Register the read-only `knowledge_search` agent tool backed by `UnifiedKnowledgeFacade`."""

    def _knowledge_search(args: Mapping[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("`query` must be a non-empty search string.")

        raw_limit = args.get("limit", 10)
        try:
            limit = max(1, min(50, int(raw_limit)))
        except (TypeError, ValueError) as exc:
            raise ValueError("`limit` must be an integer between 1 and 50.") from exc

        raw_min_score = args.get("min_score", 0.0)
        try:
            min_score = max(0.0, min(1.0, float(raw_min_score)))
        except (TypeError, ValueError) as exc:
            raise ValueError("`min_score` must be a number between 0.0 and 1.0.") from exc

        sources = _parse_sources(args.get("sources"))
        active_facade = facade if facade is not None else build_unified_knowledge_facade(runtime)
        payload = active_facade.search_with_diagnostics(
            query,
            limit=limit,
            sources=sources,
            min_score=min_score,
        )
        citations = [
            f"{idx}. {hit['citation']} — {hit['snippet']}"
            for idx, hit in enumerate(payload["hits"], start=1)
        ]
        return {
            "ok": True,
            **payload,
            "citations": citations,
        }

    reg(
        "knowledge_search",
        (
            "Run cited hybrid search across all local JaegerAI knowledge stores in one call: "
            "MemoryStore facts, PersistentLearningStore lessons, LocalWikiStore Markdown pages, "
            "KnowledgeIndex documents, and YouTube Playlist KB cards. Returns normalized scored hits "
            "with provenance citations and graceful per-store diagnostics."
        ),
        {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 500,
                    "description": "Natural-language query or keywords to search across local knowledge stores.",
                },
                "limit": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 50,
                    "description": "Maximum number of ranked cited hits to return (1-50).",
                },
                "sources": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(VALID_KNOWLEDGE_SOURCES)},
                    "description": "Optional subset of stores to search (defaults to all configured stores).",
                },
                "min_score": {
                    "type": "number",
                    "default": 0.0,
                    "minimum": 0.0,
                    "maximum": 1.0,
                    "description": "Optional minimum normalized relevance score threshold (0.0-1.0).",
                },
            },
            "required": ["query"],
        },
        _knowledge_search,
        read_only=True,
        source="jaeger-memory",
    )


__all__ = [
    "VALID_KNOWLEDGE_SOURCES",
    "build_unified_knowledge_facade",
    "register_knowledge_unified_tools",
]

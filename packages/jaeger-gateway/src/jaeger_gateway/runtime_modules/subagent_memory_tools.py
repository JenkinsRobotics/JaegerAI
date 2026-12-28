"""Per-specialist durable memory tools for worker subagents (F-020), extracted from subagent_loop_builder."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping

from jaeger_contracts import ToolResult
from jaeger_tools import ToolSpec

from .specialist_memory_identity import canonical_specialist_id, recall_specialist_notes

logger = logging.getLogger(__name__)


def _store_cls() -> Any:
    # Look the class up on subagent_loop_builder so existing monkeypatches of
    # subagent_loop_builder.SpecialistMemoryStore keep working.
    from . import subagent_loop_builder

    return subagent_loop_builder.SpecialistMemoryStore


def _specialist_memory_store(rt: Any) -> Any:
    existing = getattr(rt, "_specialist_memory", None)
    if isinstance(existing, _store_cls()):
        return existing
    state_dir = getattr(rt, "state_dir", None)
    if state_dir is None:
        store_obj = getattr(rt, "store", None)
        db_path = getattr(store_obj, "db_path", None)
        if db_path is not None:
            state_dir = Path(db_path).parent
    if state_dir is None:
        mem_obj = getattr(rt, "memory", None)
        state_dir = getattr(mem_obj, "_state_dir", None)
    if state_dir is None:
        return None
    try:
        sm = _store_cls()(Path(state_dir))
    except Exception:  # noqa: BLE001 - memory must never break worker setup
        logger.debug("Specialist memory unavailable", exc_info=True)
        return None
    try:
        setattr(rt, "_specialist_memory", sm)
    except Exception:  # noqa: BLE001 - caching the store is optional
        logger.debug("Could not cache specialist memory store on runtime", exc_info=True)
    return sm


def _register_specialist_memory_tools(
    rt: Any,
    child_tools: Any,
    role: str,
    *,
    read_only_child: bool,
) -> Any:
    try:
        sm = _specialist_memory_store(rt)
        if sm is None or not role:
            return None
        memory_id = canonical_specialist_id(role)
    except Exception:  # noqa: BLE001 - memory must never break worker setup
        logger.debug("Specialist memory unavailable", exc_info=True)
        return None

    def _recall(args: Mapping[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        category = str(args.get("category") or "").strip()
        limit = int(args.get("limit") or 12)
        notes = recall_specialist_notes(sm, memory_id, query=query, category=category, limit=limit)
        return ToolResult(
            "specialist_memory",
            True,
            output={
                "mode": "recall",
                "specialist_id": memory_id,
                "count": len(notes),
                "notes": [n.to_dict() for n in notes],
            },
        )

    def _record(args: Mapping[str, Any]) -> ToolResult:
        content = str(args.get("content") or "").strip()
        if not content:
            return ToolResult("specialist_memory", False, error="content is required for mode 'record'")
        key = str(args.get("key") or "").strip()
        category = str(args.get("category") or "note").strip() or "note"
        raw_tags = args.get("tags") or ()
        tags = tuple(str(t) for t in raw_tags) if isinstance(raw_tags, (list, tuple)) else ()
        note = sm.record(memory_id, content, key=key, category=category, tags=tags, source="specialist")
        return ToolResult("specialist_memory", True, output={"mode": "record", **note.to_dict()})

    def _memory(args: Mapping[str, Any]) -> ToolResult:
        mode = str(args.get("mode") or "").strip().lower()
        if not mode:
            mode = "record" if (not read_only_child and str(args.get("content") or "").strip()) else "recall"
        if mode == "recall":
            return _recall(args)
        if mode == "record":
            if read_only_child:
                return ToolResult("specialist_memory", False, error="this worker is read-only; only mode 'recall' is allowed")
            return _record(args)
        return ToolResult("specialist_memory", False, error="mode must be 'recall' or 'record'")

    if read_only_child:
        description = (
            f"Recall durable memory notes belonging strictly to your own specialist namespace (@{memory_id}). "
            "This worker is read-only, so only mode 'recall' is available."
        )
        properties: dict[str, Any] = {
            "mode": {"type": "string", "enum": ["recall"], "default": "recall"},
        }
    else:
        description = (
            f"Read or save durable memory notes in your own isolated specialist namespace (@{memory_id}). "
            "mode 'recall' returns your notes (optionally filtered by query/category); "
            "mode 'record' saves a note (requires content; a stable key updates an existing note)."
        )
        properties = {
            "mode": {"type": "string", "enum": ["recall", "record"], "description": "recall (default) or record."},
            "content": {"type": "string", "description": "For mode 'record': fact, preference, or lesson to remember."},
            "key": {"type": "string", "description": "For mode 'record': optional stable key to update an existing note."},
            "tags": {"type": "array", "items": {"type": "string"}},
        }
    properties.update({
        "query": {"type": "string", "description": "For mode 'recall': optional search keywords."},
        "category": {"type": "string", "description": "Optional category filter (recall) or category (record)."},
        "limit": {"type": "integer", "default": 12, "minimum": 1, "maximum": 50},
    })
    child_tools.register(
        ToolSpec(
            name="specialist_memory",
            description=description,
            schema={"type": "object", "properties": properties},
            handler=_memory,
            read_only=read_only_child,
            tier="read_only" if read_only_child else "workspace_write",
            source="jaeger-memory",
        )
    )
    return sm

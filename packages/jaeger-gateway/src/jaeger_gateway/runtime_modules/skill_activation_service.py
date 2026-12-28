"""Request-aware skill activation and companion reference bundle loading for Gateway tools."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from jaeger_skills import (
    WorkspaceSkillStore,
    clean_skill_name,
    discover_skill_references,
    format_relevant_skills_hint,
    is_skill_disabled,
    load_skill_reference,
    retrieve_relevant_skills,
)
from jaeger_skills.workspace import legacy_auto_capture
from jaeger_tools.registry import current_tool_session

logger = logging.getLogger(__name__)

_MAX_INLINE_REFS = 3
_MAX_INLINE_REF_CHARS = 12_000


def _shared_skills_parent() -> Path:
    raw = os.environ.get("JAEGER_SHARED_SKILLS_DIR", "").strip()
    if raw:
        p = Path(raw).expanduser()
        return p.parent if p.name == "skills" else p
    return Path.home() / ".agents"


def _allow_shared_store() -> bool:
    return not os.environ.get("PYTEST_CURRENT_TEST") or bool(os.environ.get("JAEGER_SHARED_SKILLS_DIR"))


def resolve_skill_stores(
    rt: Any,
    *,
    workspace: Path | None = None,
    share_owner_context: bool = True,
    state_first: bool = False,
) -> list[tuple[str, Path, bool]]:
    """Return ordered ``(source_label, store_root, allow_symlinks)`` tuples for skill lookup."""
    ws = workspace or getattr(rt, "workspace", None)
    state_dir = getattr(rt, "state_dir", None)
    stores: list[tuple[str, Path, bool]] = []
    if state_first:
        if share_owner_context and state_dir is not None:
            stores.append(("state", Path(state_dir), False))
        if ws is not None:
            stores.append(("workspace", Path(ws), False))
    else:
        if ws is not None:
            stores.append(("workspace", Path(ws), False))
        if share_owner_context and state_dir is not None:
            stores.append(("state", Path(state_dir), False))
    if share_owner_context and _allow_shared_store():
        stores.append(("shared", _shared_skills_parent(), True))
    return stores


def _global_disabled_skill_ids(state_dir: Path | None) -> tuple[str, ...]:
    if state_dir is None:
        return ()
    path = Path(state_dir) / "phone_bridge_state.json"
    if not path.is_file():
        return ()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.debug("Could not read global disabled skills from %s", path, exc_info=True)
        return ()
    sec = raw.get("skills_disabled") if isinstance(raw, dict) else None
    if not isinstance(sec, dict):
        return ()
    out: list[str] = []
    for k, v in sorted(sec.items()):
        name = str(k or "").strip()
        if name and v:
            out.append(name if name.startswith("skill:") else f"skill:{name}")
    return tuple(out)


def _active_run_session_id() -> str:
    try:
        from ..coordinator import ACTIVE_RUN_CONTEXT

        ctx = ACTIVE_RUN_CONTEXT.get() or {}
        return str(ctx.get("session_id") or "").strip()
    except Exception:
        logger.debug("Could not resolve current session id", exc_info=True)
        return ""


def _session_lineage(rt: Any, session_id: str) -> list[str]:
    """Return [session_id, origin_session, parent_id, ...] walking subagent meta and parent links."""
    lineage: list[str] = []
    seen: set[str] = set()
    queue: list[str] = [session_id.strip()] if session_id and session_id.strip() else []
    subagents = getattr(rt, "subagents", None)
    get_agent = getattr(subagents, "get_agent", None) if subagents is not None else None
    meta_map = getattr(rt, "_subagent_meta", None)

    def _enqueue(val: Any) -> None:
        s = str(val or "").strip()
        if s and s not in seen:
            queue.append(s)

    while queue and len(lineage) < 12:
        cur = queue.pop(0)
        if not cur or cur in seen:
            continue
        seen.add(cur)
        lineage.append(cur)
        if isinstance(meta_map, Mapping):
            meta = meta_map.get(cur)
            if isinstance(meta, Mapping):
                _enqueue(meta.get("origin_session"))
                _enqueue(meta.get("resumed_from"))
                owner_origin = meta.get("owner_origin")
                if isinstance(owner_origin, Mapping):
                    _enqueue(owner_origin.get("session_id"))
                elif owner_origin is not None:
                    _enqueue(getattr(owner_origin, "session_id", None))
        if callable(get_agent):
            try:
                rec = get_agent(cur) or {}
                if isinstance(rec, Mapping):
                    _enqueue(rec.get("origin_session"))
                    _enqueue(rec.get("parent_id"))
            except Exception:
                logger.debug("Could not walk subagent lineage", exc_info=True)
    return lineage


def effective_disabled_skill_ids(
    rt: Any,
    disabled_ids: Iterable[str] = (),
    *,
    session_id: str | None = None,
) -> tuple[str, ...]:
    """Merge explicit, session-scoped (including subagent parent lineage & ACTIVE_RUN_CONTEXT), and global disabled skill IDs."""
    merged: list[str] = [str(item).strip() for item in disabled_ids if isinstance(item, str) and item.strip()]
    state_dir = getattr(rt, "state_dir", None)
    if state_dir is not None:
        merged.extend(_global_disabled_skill_ids(Path(state_dir)))
    sid = str(session_id or "").strip() or current_tool_session() or _active_run_session_id()
    if sid and state_dir is not None:
        try:
            from ..routes_session_context import session_disabled_context_ids

            for anc_sid in _session_lineage(rt, sid):
                merged.extend(sorted(session_disabled_context_ids(Path(state_dir), anc_sid)))
        except (ImportError, OSError, ValueError):
            logger.debug("Could not read session disabled context IDs for %s", sid, exc_info=True)
    return tuple(dict.fromkeys(merged))


_effective_disabled_ids = effective_disabled_skill_ids


def search_unified_skills_impl(
    rt: Any,
    *,
    workspace: Path | None = None,
    query: str = "",
    limit: int = 5,
    disabled_ids: Iterable[str] = (),
    request_aware: bool = False,
) -> dict[str, Any]:
    """Request-aware IDF skill retrieval with backwards-compatible ``results``/``skills`` keys."""
    cap = max(1, min(int(limit or 5), 50))
    stores = resolve_skill_stores(rt, workspace=workspace, share_owner_context=True, state_first=False)
    state_dir = getattr(rt, "state_dir", None)
    cache_dir = (Path(state_dir) / "skill-scan-cache") if state_dir is not None else None
    eff_disabled = _effective_disabled_ids(rt, disabled_ids)

    retrieval = retrieve_relevant_skills(
        query=query,
        stores=stores,
        cache_dir=cache_dir,
        disabled_ids=eff_disabled,
        limit=min(cap, 10) if request_aware else cap,
    )
    match_dicts = [m.to_dict() for m in retrieval.matches]
    ws_hits = list(match_dicts)

    mc_hits: list[dict[str, Any]] = []
    minecraft_skills = getattr(rt, "minecraft_skills", None)
    if minecraft_skills is not None and (query or "").strip() and not request_aware:
        try:
            mc_hits = [
                {
                    "name": s.name,
                    "description": s.description,
                    "path": f"minecraft://{s.name}",
                    "source": "minecraft",
                    "verified_runs": s.verified_runs,
                }
                for s in minecraft_skills.retrieve(query, top_k=max(1, cap))
                if not is_skill_disabled(s.name, disabled_ids=eff_disabled)
            ]
        except Exception:
            logger.debug("Minecraft skill retrieval failed", exc_info=True)

    combined = (ws_hits + mc_hits)[:cap]
    hint = format_relevant_skills_hint(retrieval)
    return {
        "results": combined,
        "skills": combined,
        "count": len(combined),
        "matches": match_dicts,
        "ambiguous": retrieval.ambiguous,
        "ambiguity_note": retrieval.ambiguity_note,
        "conflicts": [list(pair) for pair in retrieval.conflicts],
        "catalog_size": retrieval.catalog_size,
        "excluded_count": retrieval.excluded_count,
        "below_threshold": retrieval.below_threshold,
        "hint": hint,
    }


def load_unified_skill_bundle(
    rt: Any,
    *,
    name: str,
    workspace: Path | None = None,
    reference_path: str | None = None,
    include_references: bool = False,
    disabled_ids: Iterable[str] = (),
    session_id: str | None = None,
) -> dict[str, Any]:
    """Load verified SKILL.md procedure text plus optional companion references."""
    clean_name = clean_skill_name(name)
    eff_disabled = effective_disabled_skill_ids(rt, disabled_ids, session_id=session_id)
    if is_skill_disabled(clean_name, disabled_ids=eff_disabled):
        raise PermissionError(f"Skill {clean_name!r} is disabled and cannot be loaded into context.")
    stores = resolve_skill_stores(rt, workspace=workspace, share_owner_context=True, state_first=True)
    loaded_text: str | None = None
    loaded_dir: Path | None = None
    loaded_source = ""
    loaded_symlinks = False

    for source_label, root, allow_symlinks in stores:
        try:
            store = WorkspaceSkillStore(root, allow_symlinks=allow_symlinks)
            text = store.load(name=clean_name)
            if legacy_auto_capture(text):
                continue
            loaded_text = text
            loaded_dir = store._skill_dir(clean_name)
            loaded_source = source_label
            loaded_symlinks = allow_symlinks
            break
        except Exception:
            logger.debug("Skill %r not found in %s store", clean_name, source_label, exc_info=True)
            continue

    if loaded_text is None or loaded_dir is None:
        raise FileNotFoundError(f"Skill not found in state, workspace, or shared stores: {name}")

    available_refs = discover_skill_references(loaded_dir, allow_symlinks=loaded_symlinks)
    payload: dict[str, Any] = {
        "name": clean_name,
        "source": loaded_source,
        "procedure_data": loaded_text,
        "available_references": available_refs,
    }

    ref_req = str(reference_path or "").strip()
    if ref_req:
        payload["reference_path"] = ref_req
        payload["reference_content"] = load_skill_reference(
            loaded_dir,
            ref_req,
            allow_symlinks=loaded_symlinks,
        )

    if include_references and available_refs:
        inlined: dict[str, str] = {}
        remaining = _MAX_INLINE_REF_CHARS
        for rel in available_refs[:_MAX_INLINE_REFS]:
            if remaining <= 0:
                break
            try:
                content = load_skill_reference(loaded_dir, rel, allow_symlinks=loaded_symlinks)
            except (OSError, ValueError):
                logger.debug("Skipping unreadable companion reference %s", rel, exc_info=True)
                continue
            excerpt = content[:remaining]
            inlined[rel] = excerpt
            remaining -= len(excerpt)
        payload["references"] = inlined

    return payload


__all__ = [
    "effective_disabled_skill_ids",
    "load_unified_skill_bundle",
    "resolve_skill_stores",
    "search_unified_skills_impl",
]

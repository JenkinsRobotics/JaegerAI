"""Session context reset, diff/rewind/fork/compress, classification audit, and safe delete."""

from __future__ import annotations

import logging
import re
from typing import Any, Mapping

logger = logging.getLogger(__name__)

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..store import MAIN_CHAT_SESSION_ID
from .tool_dispatcher import workspace_for_session
from .turn_context_builder import live_runtime_signature

PROTECTED_SESSIONS = frozenset({"sess_jaeger_chat", "sess_jaeger_agents", "sess_jaeger_test"})
JUNK_TITLE_RE = re.compile(
    r"(smoke test|e2e test|connection check|embodiment check|restart verification|authorized task demo|"
    r"roundtrip_probe|live_test|reply with exact|antigravity testing|check your tool list|"
    r"all \d+ tools are now live|awesome verification|use memory_remember|use memory_recall|"
    r"call memory_recall|call droid_devices|^new conversation$|^new chat$)",
    re.IGNORECASE,
)
INTERNAL_SESSION_PREFIXES = ("sess_bot_", "sess_job_", "sess_subagent_", "sess_auto_", "sess_agent_")


def reset_session_context(
    rt: Any,
    session_id: str | None = None,
    *,
    reason: str = "owner_requested",
    preserve_task: bool = False,
) -> dict[str, Any]:
    """Non-destructively start a fresh conversation context while preserving searchable history and memory."""
    sid = (session_id or "").strip() or getattr(rt.store, "dispatch_id", MAIN_CHAT_SESSION_ID)
    res = rt.store.reset_session_context(
        sid,
        reason=reason,
        runtime_signature=live_runtime_signature(rt),
    )
    if not preserve_task and hasattr(rt.store, "clear_active_task"):
        rt.store.clear_active_task(sid)
    rt.global_bus.publish(
        "session.context_reset",
        {
            "session_id": sid,
            "context_reset_after_id": res["context_reset_after_id"],
            "reason": res["reason"],
        },
    )
    return res


def session_diff(rt: Any, session_id: str, checkpoint_id: str | None = None) -> dict[str, Any]:
    ws = workspace_for_session(rt, session_id)
    tracker = rt._turn_diffs.get(session_id)
    changed_files = tracker.changed_files() if tracker is not None else []
    in_memory_diff = tracker.unified_diff() if tracker is not None else ""
    checkpoints: list[dict[str, Any]] = []
    shadow_diff = ""
    try:
        cps = rt.shadow_checkpoints.list_checkpoints(ws, limit=20)
        checkpoints = [
            {
                "checkpoint_id": c.checkpoint_id,
                "workspace": c.workspace,
                "label": c.label,
                "timestamp": c.timestamp,
            }
            for c in cps
        ]
        target_cp = checkpoint_id or (cps[0].checkpoint_id if cps else None)
        if target_cp:
            shadow_diff = rt.shadow_checkpoints.diff(ws, target_cp)
    except Exception:
        logger.debug("Unable to persist compaction handoff metadata for %s", session_id, exc_info=True)
    return {
        "ok": True,
        "session_id": session_id,
        "workspace": str(ws),
        "changed_files": changed_files,
        "unified_diff": in_memory_diff or shadow_diff,
        "shadow_diff": shadow_diff,
        "checkpoints": checkpoints,
    }


def session_rewind(
    rt: Any,
    session_id: str,
    *,
    checkpoint_id: str | None = None,
    message_id: int | None = None,
) -> dict[str, Any]:
    ws = workspace_for_session(rt, session_id)
    cps = rt.shadow_checkpoints.list_checkpoints(ws, limit=20)
    target_cp = checkpoint_id or (cps[0].checkpoint_id if cps else "")
    restore_result: dict[str, Any] = {"ok": False, "restored_to": None}
    if target_cp:
        restore_result = rt.shadow_checkpoints.restore(ws, target_cp)
        tracker = rt._turn_diffs.get(session_id)
        if tracker is not None:
            tracker.reset()
    elif message_id is None:
        return {"ok": False, "error": "No shadow checkpoints exist for this workspace yet."}
    trimmed = 0
    if message_id is not None:
        cutoff = int(message_id)
        with rt.store._lock, rt.store._connect() as conn:
            cur = conn.execute(
                "DELETE FROM messages WHERE session_id = ? AND id > ?",
                (session_id, cutoff),
            )
            trimmed = int(cur.rowcount or 0)
            row = conn.execute("SELECT metadata_json FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
            if row is not None:
                import json as _json

                meta = _json.loads(row["metadata_json"] or "{}")
                active = meta.get("active_task")
                if isinstance(active, dict):
                    orig_mid = int(active.get("originating_message_id") or 0)
                    if orig_mid == 0 or orig_mid > cutoff:
                        meta.pop("active_task", None)
                        meta["active_task_revision"] = int(meta.get("active_task_revision") or 0) + 1
                        conn.execute(
                            "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                            (_json.dumps(meta), session_id),
                        )
    elif target_cp and hasattr(rt.store, "clear_active_task"):
        rt.store.clear_active_task(session_id)
    return {
        "ok": True,
        "session_id": session_id,
        "workspace": str(ws),
        "restored_to": restore_result.get("restored_to"),
        "undo_checkpoint_id": restore_result.get("undo_checkpoint_id"),
        "trimmed_messages": trimmed,
    }


def session_fork(
    rt: Any,
    session_id: str,
    *,
    message_id: int | None = None,
    title: str = "",
) -> dict[str, Any]:
    orig = rt.store.get_session(session_id)
    if orig is None:
        return {"ok": False, "error": "session not found"}
    msgs = rt.store.list_messages(session_id)
    if message_id is not None:
        msgs = [m for m in msgs if int(m.get("id") or 0) <= int(message_id)]
    fork_title = (title or f"Fork of {orig.get('title') or session_id}").strip()[:160]
    meta = dict(orig.get("metadata") or {}) if isinstance(orig.get("metadata"), dict) else {}
    meta.pop("active_task", None)
    meta.pop("active_task_revision", None)
    meta["forked_from"] = session_id
    if message_id is not None:
        meta["forked_at_message_id"] = int(message_id)
    new_sess = rt.store.create_session(
        title=fork_title,
        workspace=str(orig.get("workspace") or ""),
        metadata=meta,
    )
    new_sid = new_sess["session_id"]
    for m in msgs:
        rt.store.append_message(
            new_sid,
            str(m.get("role") or "user"),
            str(m.get("content") or ""),
            metadata=m.get("metadata") if isinstance(m.get("metadata"), dict) else None,
        )
    if session_id in rt._session_modes:
        rt._session_modes[new_sid] = rt._session_modes[session_id]
    return {"ok": True, "session": new_sess, "copied_messages": len(msgs)}


_INVARIANT_HEADER_RE = re.compile(r"\b(X-[A-Za-z0-9-]+:\s*[^\s,;`'\"`]+)")
_INVARIANT_CODE_RE = re.compile(r"\b([A-Z]{2,}[A-Z0-9]*(?:-[A-Z0-9]{2,}){1,4})\b")
_INVARIANT_ROUTE_RE = re.compile(r"\b((?:GET|POST|PUT|PATCH|DELETE|HEAD)\s+/[A-Za-z0-9_./{}-]+)")


def extract_exact_invariants(messages: list[Mapping[str, Any]], *, max_items: int = 16) -> list[str]:
    """Deterministically extract exact headers, magic codes, API routes, and MUST/FORBIDDEN rules."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        cleaned = " ".join(item.split()).strip().rstrip(".,;")
        if cleaned and cleaned not in seen and len(found) < max_items:
            seen.add(cleaned)
            found.append(cleaned)

    for m in messages:
        text = str(m.get("content") or "")
        if not text:
            continue
        for match in _INVARIANT_HEADER_RE.findall(text):
            _add(f"Header: {match}")
        for match in _INVARIANT_CODE_RE.findall(text):
            if any(ch.isdigit() for ch in match) or match.count("-") >= 2:
                _add(f"Token/Code: {match}")
        for match in _INVARIANT_ROUTE_RE.findall(text):
            _add(f"Endpoint: {match}")
        for line in text.splitlines():
            s = line.strip()
            if 12 <= len(s) <= 220 and any(
                kw in s for kw in ("MUST", "FORBIDDEN", "INVARIANT", "NEVER", "STRICT", "soft-archive")
            ):
                _add(s)
    return found


_COMPACTION_META_STUB_RE = re.compile(
    r"^(?:i(?:['’]ll| will)|let me|i am going to|i['’]m going to|checking whether)\s+"
    r"(?:reconstruct|summarize|recover|check|inspect|review|look)\b",
    re.IGNORECASE,
)


def _is_meta_compaction_stub(text: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    if "## " in cleaned:
        return False
    return len(cleaned) <= 500 and bool(_COMPACTION_META_STUB_RE.search(cleaned))


def _load_compaction_messages(store: Any, session_id: str, reset_after: int) -> list[dict[str, Any]]:
    """Load early post-reset contracts plus the newest tail even when >1,000 messages exist."""
    if reset_after <= 0:
        return list(store.list_messages(session_id, latest=True, limit=400) or [])
    head = list(store.list_messages(session_id, after_id=reset_after, limit=16) or [])
    tail = [
        m for m in (store.list_messages(session_id, latest=True, limit=400) or [])
        if int(m.get("id") or 0) > reset_after
    ]
    merged: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for m in [*head, *tail]:
        mid = int(m.get("id") or 0)
        if mid and mid in seen_ids:
            continue
        if mid:
            seen_ids.add(mid)
        merged.append(m)
    return merged


def session_compress(
    rt: Any,
    session_id: str,
    *,
    reason: str = "session_compress",
    keep_recent: int = 0,
    model: Any = None,
) -> dict[str, Any]:
    """Run structured LLM-backed context compaction preserving exact invariants across compactions."""
    from jaeger_memory.context_guard import STRUCTURED_COMPACTION_INSTRUCTIONS, ContextBudget, ContextGuard

    reset_after = (
        int(rt.store.get_context_reset_after_id(session_id) or 0)
        if hasattr(rt.store, "get_context_reset_after_id")
        else 0
    )
    msgs = _load_compaction_messages(rt.store, session_id, reset_after)
    convo = [
        {
            "role": str(m.get("role") or "user"),
            "content": str(m.get("content") or ""),
            "metadata": m.get("metadata") if isinstance(m.get("metadata"), Mapping) else {},
        }
        for m in msgs
        if str(m.get("role") or "") in ("user", "assistant") and str(m.get("content") or "").strip()
    ]
    if len(convo) < 2:
        return {"ok": True, "session_id": session_id, "compacted": False, "before_messages": len(convo), "summary": ""}

    sess_row = rt.store.get_session(session_id) or {}
    meta = dict(sess_row.get("metadata") or {}) if isinstance(sess_row.get("metadata"), dict) else {}
    prior_handoff = str(meta.get("compaction_handoff") or "").strip()
    prior_invariants = list(meta.get("preserved_invariants") or [])
    new_invariants = extract_exact_invariants(convo)
    merged_invariants: list[str] = []
    for item in [*prior_invariants, *new_invariants]:
        s = str(item).strip()
        if s and s not in merged_invariants and len(merged_invariants) < 20:
            merged_invariants.append(s)

    def _build_transcript_slice() -> str:
        chunks: list[str] = []
        if prior_handoff:
            chunks.append(f"[Prior Compaction Handoff]\n{prior_handoff[:6000]}")
        # Always preserve early turns verbatim at generous length so Turn 1 contracts never vanish.
        head_n = min(4, len(convo))
        for idx in range(head_n):
            m = convo[idx]
            chunks.append(f"[Early {m['role']} #{idx + 1}]: {m['content'][:4000]}")
        tail_start = max(head_n, len(convo) - 24)
        for idx in range(tail_start, len(convo)):
            m = convo[idx]
            chunks.append(f"[{m['role']} #{idx + 1}]: {m['content'][:1600]}")
        return "\n\n".join(chunks)[:48_000]

    active_model = model or rt.model

    def _llm_sum(text: str, *, strict_retry: bool = False) -> str:
        extra = (
            " STRICT RETRY: Your previous reply narrated future intent instead of summarizing. "
            "Output ONLY markdown sections starting with `## Goal & Constraints` right now. Never write 'I will reconstruct' or 'Checking whether'."
            if strict_retry
            else ""
        )
        resp = active_model.complete(
            [
                {
                    "role": "system",
                    "content": (
                        STRUCTURED_COMPACTION_INSTRUCTIONS
                        + "CRITICAL: Output the structured summary directly with `## ` headings. "
                        "Do NOT narrate future intent ('I will reconstruct...', 'Checking whether...') and do NOT attempt tool calls. "
                        "Preserve verbatim every contract invariant, HTTP header name/value, "
                        "magic reconciliation/auth code, JSON response envelope keys, exact file paths, "
                        "and forbidden operations from early turns."
                        + extra
                    ),
                },
                {"role": "user", "content": text[:48_000]},
            ],
            temperature=0.0,
            max_tokens=1600,
        )
        return str(resp.get("content") or "").strip()

    ctx_win = 32_768
    try:
        prof = active_model.profile() if hasattr(active_model, "profile") else None
        ctx_win = max(8192, int(getattr(prof, "context_window", 0) or 32_768))
    except Exception:
        logger.debug("Handled exception", exc_info=True)
        ctx_win = 32_768
    guard = ContextGuard(ContextBudget(ctx_window=ctx_win, reserve_for_completion=1024, safety_margin=256), summarizer=_llm_sum)
    before_tokens = guard.estimate_messages_tokens(convo, system_prompt="", tools=())
    transcript_slice = _build_transcript_slice()
    summary_text = ""
    try:
        summary_text = _llm_sum(transcript_slice)
        if _is_meta_compaction_stub(summary_text):
            summary_text = _llm_sum(transcript_slice, strict_retry=True)
    except Exception:
        logger.debug("Handled exception", exc_info=True)
        summary_text = ""
    if _is_meta_compaction_stub(summary_text):
        fallback_parts: list[str] = []
        if prior_handoff and not _is_meta_compaction_stub(prior_handoff):
            fallback_parts.append(prior_handoff[:4000])
        fallback_parts.append(
            "## Goal & Constraints\n"
            + "\n".join(f"- {m['role']}: {m['content'][:240]}" for m in convo[:2])
        )
        if len(convo) > 2:
            fallback_parts.append(
                "## Recent Turns\n"
                + "\n".join(f"- {m['role']}: {m['content'][:240]}" for m in convo[-4:])
            )
        summary_text = "\n\n".join(fallback_parts)
    if merged_invariants:
        inv_block = "\n".join(f"- {item}" for item in merged_invariants)
        if "## Preserved Exact Invariants" not in summary_text:
            summary_text = f"{summary_text.rstrip()}\n\n## Preserved Exact Invariants\n{inv_block}"

    real_turns = [
        m
        for m in convo
        if not str(m.get("content") or "").startswith("[Session context compressed]")
        and str((m.get("metadata") or {}).get("source") or "") != "compaction_tail_preserved"
    ]
    tail_keep = [m for m in real_turns[-keep_recent:]] if keep_recent > 0 and len(real_turns) > keep_recent else []
    reset_info = reset_session_context(rt, session_id, reason=reason, preserve_task=True)
    if summary_text:
        rt.store.append_message(
            session_id,
            "assistant",
            f"[Session context compressed]\n{summary_text}",
            metadata={"source": reason, "structured_compaction": True},
        )
    for kept_m in tail_keep:
        rt.store.append_message(
            session_id,
            kept_m["role"],
            kept_m["content"],
            metadata={"source": "compaction_tail_preserved", "internal": True},
        )

    # Persist durable handoff & compaction counter in session metadata for multi-compaction chains.
    try:
        comp_count = int(meta.get("compaction_count") or 0) + 1
        meta["compaction_handoff"] = summary_text[:12_000]
        meta["preserved_invariants"] = merged_invariants
        meta["compaction_count"] = comp_count
        if hasattr(rt.store, "update_session_metadata"):
            rt.store.update_session_metadata(session_id, meta)
        elif hasattr(rt.store, "_connect"):
            import json as _json

            with rt.store._lock, rt.store._connect() as conn:
                row = conn.execute("SELECT metadata_json FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
                cur_meta = _json.loads(row["metadata_json"] or "{}") if row is not None else {}
                cur_meta.update(
                    {
                        "compaction_handoff": summary_text[:12_000],
                        "preserved_invariants": merged_invariants,
                        "compaction_count": comp_count,
                    }
                )
                conn.execute(
                    "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                    (_json.dumps(cur_meta), session_id),
                )
    except Exception:
        logger.debug("Unable to persist compaction handoff metadata for %s", session_id, exc_info=True)

    after_tokens = guard.estimate_messages_tokens(
        [{"role": "assistant", "content": summary_text}, *tail_keep], system_prompt="", tools=()
    )
    return {
        "ok": True,
        "session_id": session_id,
        "compacted": True,
        "compactions": 1,
        "before_messages": len(convo),
        "before_tokens_est": before_tokens,
        "after_tokens_est": after_tokens,
        "preserved_invariants_count": len(merged_invariants),
        "summary": summary_text,
        "reset": reset_info,
    }


def classify_session(row: Mapping[str, Any]) -> tuple[str, str]:
    sid = str(row.get("session_id") or "")
    title = str(row.get("title") or "").strip()
    cnt = int(row.get("message_count") or 0)
    if sid in PROTECTED_SESSIONS:
        return "primary", "protected core session"
    if sid.startswith("sess_bot_"):
        return "bot_dm", "direct bot channel"
    if sid.startswith("sess_job_series_"):
        return "scheduled_job", "recurring scheduled job log"
    if sid.startswith("sess_job_job_"):
        return ("likely_junk", "completed one-shot job log") if cnt <= 4 else ("scheduled_job", "one-shot job log")
    if cnt == 0:
        return "likely_junk", "empty session (0 messages)"
    if cnt <= 4 and JUNK_TITLE_RE.search(title):
        return "likely_junk", f"short test/placeholder session ({cnt} msgs)"
    return "conversation", "user conversation"


def ui_section_for_session(row: Mapping[str, Any]) -> str:
    sid = str(row.get("session_id") or "")
    if row.get("is_dispatch", sid == MAIN_CHAT_SESSION_ID):
        return "primary"
    if sid.startswith("sess_bot_"):
        return "bot_dm"
    if sid.startswith("sess_job_"):
        return "scheduled_job"
    if sid in PROTECTED_SESSIONS or sid.startswith(INTERNAL_SESSION_PREFIXES):
        return "system"
    return "focus_thread"


def is_focus_thread(row: Mapping[str, Any]) -> bool:
    return ui_section_for_session(row) == "focus_thread"


def list_sessions_audit(
    rt: Any,
    *,
    limit: int = 100,
    only_junk: bool = False,
    only_focus_threads: bool = False,
) -> dict[str, Any]:
    rows = rt.store.list_sessions_with_counts(limit=limit)
    counts: dict[str, int] = {
        "total": len(rows),
        "primary": 0,
        "scheduled_job": 0,
        "bot_dm": 0,
        "likely_junk": 0,
        "conversation": 0,
        "focus_threads": 0,
    }
    items: list[dict[str, Any]] = []
    for r in rows:
        cat, reason = classify_session(r)
        ui_section = ui_section_for_session(r)
        is_focus = ui_section == "focus_thread"
        counts[cat] = counts.get(cat, 0) + 1
        if is_focus:
            counts["focus_threads"] += 1
        if only_junk and cat != "likely_junk":
            continue
        if only_focus_threads and not is_focus:
            continue
        items.append({
            "session_id": r["session_id"],
            "title": r["title"],
            "status": r["status"],
            "message_count": r["message_count"],
            "category": cat,
            "ui_section": ui_section,
            "is_focus_thread": is_focus,
            "reason": reason,
            "updated_at": round(float(r.get("updated_at") or 0.0), 1),
        })
    return {"ok": True, "summary": counts, "sessions": items}


def delete_sessions_safe(
    rt: Any,
    *,
    session_ids: list[str] | None = None,
    purge_likely_junk: bool = False,
    delete_all_focus_threads: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    active_sid = str(run_ctx.get("session_id") or "")
    rows = {r["session_id"]: r for r in rt.store.list_sessions_with_counts(limit=500)}
    targets: list[str] = []
    skipped: list[dict[str, str]] = []

    if delete_all_focus_threads:
        for sid, r in rows.items():
            if is_focus_thread(r) and sid not in targets:
                targets.append(sid)
    if purge_likely_junk:
        for sid, r in rows.items():
            cat, _ = classify_session(r)
            if cat == "likely_junk" and sid not in targets:
                targets.append(sid)
    for sid in (session_ids or []):
        clean = str(sid or "").strip()
        if clean and clean not in targets:
            targets.append(clean)

    deleted: list[dict[str, Any]] = []
    for sid in targets:
        if sid in PROTECTED_SESSIONS or sid == active_sid:
            skipped.append({"session_id": sid, "reason": "protected_or_active"})
            continue
        row = rows.get(sid)
        if row is None:
            skipped.append({"session_id": sid, "reason": "not_found"})
            continue
        if str(row.get("status") or "") == "running":
            skipped.append({"session_id": sid, "reason": "currently_running"})
            continue
        if dry_run:
            deleted.append({"session_id": sid, "title": row.get("title"), "message_count": row.get("message_count"), "would_delete": True})
        elif rt.store.delete_session(sid):
            deleted.append({"session_id": sid, "title": row.get("title"), "message_count": row.get("message_count")})
    return {
        "ok": True,
        "dry_run": dry_run,
        "deleted_count": len(deleted),
        "deleted": deleted,
        "skipped": skipped,
    }


def _emit_lifecycle_changed(
    hub: Any,
    global_bus: Any,
    *,
    session_id: str,
    lifecycle: str,
    successor_session_id: str | None,
    generation: int,
) -> None:
    payload: dict[str, Any] = {
        "session_id": session_id,
        "lifecycle": lifecycle,
        "successor_session_id": successor_session_id,
        "generation": int(generation),
    }
    if hub is not None and hasattr(hub, "publish"):
        cur_gen = int(hub.current_generation(session_id)) if hasattr(hub, "current_generation") else 0
        if cur_gen <= 0 and hasattr(hub, "open_generation"):
            cur_gen = int(hub.open_generation(session_id))
        hub.publish(session_id, "session.lifecycle.changed", payload, generation=cur_gen)
    if global_bus is not None and hasattr(global_bus, "publish"):
        global_bus.publish("session.lifecycle.changed", payload)


def new_conversation(
    store: Any,
    session_id: str,
    *,
    title: str | None = None,
    agent_id: str | None = None,
    hub: Any = None,
    global_bus: Any = None,
) -> dict[str, Any]:
    """End session_id, create a clean successor session, and move dispatch home if needed."""
    created = store._sessions.create_successor_session(  # noqa: SLF001
        session_id, title=title, agent_id=agent_id, move_dispatch_home=True,
    )
    parent_gen = int(created.pop("parent_generation", 2))
    if hub is not None and hasattr(hub, "open_generation"):
        hub.open_generation(session_id)
    _emit_lifecycle_changed(
        hub,
        global_bus,
        session_id=session_id,
        lifecycle="ended",
        successor_session_id=created["session_id"],
        generation=parent_gen,
    )
    return {
        "ok": True,
        "session_id": created["session_id"],
        "parent_session_id": session_id,
        "agent_id": created.get("agent_id") or "jaeger",
        "title": created["title"],
        "fresh": True,
        "lifecycle": created["lifecycle"],
        "generation": created["generation"],
    }


def reset_context_boundary(
    store: Any,
    session_id: str,
    *,
    reason: str = "owner_requested",
    hub: Any = None,
    global_bus: Any = None,
) -> dict[str, Any]:
    """Establish a zero-leakage context boundary on session_id and increment its generation."""
    updated = store._sessions.update_session_lifecycle(  # noqa: SLF001
        session_id,
        increment_generation=True,
        clear_context=True,
        reason=reason,
    )
    if hasattr(store, "clear_active_task"):
        store.clear_active_task(session_id)
    if hub is not None and hasattr(hub, "open_generation"):
        hub.open_generation(session_id)
    _emit_lifecycle_changed(
        hub,
        global_bus,
        session_id=session_id,
        lifecycle=updated["lifecycle"],
        successor_session_id=updated.get("successor_session_id"),
        generation=updated["generation"],
    )
    return {
        "ok": True,
        "session_id": session_id,
        "lifecycle": updated["lifecycle"],
        "generation": updated["generation"],
        "context_reset_after_id": int(updated.get("context_reset_after_id") or 0),
        "reason": str(reason or "owner_requested"),
    }


def retire_session(
    store: Any,
    session_id: str,
    *,
    reason: str = "",
    hub: Any = None,
    global_bus: Any = None,
) -> dict[str, Any]:
    """Permanently retire session_id so it is never resumed and late writes are rejected."""
    updated = store._sessions.update_session_lifecycle(  # noqa: SLF001
        session_id,
        lifecycle="retired",
        increment_generation=True,
        reason=reason or "retired",
        extra_metadata={"retired_reason": str(reason or "")[:120]},
    )
    if hub is not None and hasattr(hub, "open_generation"):
        hub.open_generation(session_id)
    _emit_lifecycle_changed(
        hub,
        global_bus,
        session_id=session_id,
        lifecycle="retired",
        successor_session_id=updated.get("successor_session_id"),
        generation=updated["generation"],
    )
    return {
        "ok": True,
        "session_id": session_id,
        "lifecycle": "retired",
        "successor_session_id": updated.get("successor_session_id"),
        "generation": updated["generation"],
    }


def archive_session(
    store: Any,
    session_id: str,
    *,
    hub: Any = None,
    global_bus: Any = None,
) -> dict[str, Any]:
    """Mark session_id archived without deleting its transcript."""
    existing = store.get_session(session_id)
    if existing is None:
        raise KeyError(f"session not found: {session_id}")
    if existing.get("lifecycle") == "retired":
        raise ValueError("retired session cannot be archived")
    updated = store._sessions.update_session_lifecycle(  # noqa: SLF001
        session_id, lifecycle="archived",
    )
    _emit_lifecycle_changed(
        hub,
        global_bus,
        session_id=session_id,
        lifecycle="archived",
        successor_session_id=updated.get("successor_session_id"),
        generation=updated["generation"],
    )
    return {
        "ok": True,
        "session_id": session_id,
        "lifecycle": "archived",
        "successor_session_id": updated.get("successor_session_id"),
        "generation": updated["generation"],
    }


def unarchive_session(
    store: Any,
    session_id: str,
    *,
    hub: Any = None,
    global_bus: Any = None,
) -> dict[str, Any]:
    """Restore an archived session back to active lifecycle (retired sessions stay retired)."""
    existing = store.get_session(session_id)
    if existing is None:
        raise KeyError(f"session not found: {session_id}")
    if existing.get("lifecycle") == "retired":
        raise ValueError("retired session cannot be unarchived")
    updated = store._sessions.update_session_lifecycle(  # noqa: SLF001
        session_id, lifecycle="active",
    )
    _emit_lifecycle_changed(
        hub,
        global_bus,
        session_id=session_id,
        lifecycle="active",
        successor_session_id=updated.get("successor_session_id"),
        generation=updated["generation"],
    )
    return {
        "ok": True,
        "session_id": session_id,
        "lifecycle": "active",
        "successor_session_id": updated.get("successor_session_id"),
        "generation": updated["generation"],
    }


def branch_conversation(
    store: Any,
    session_id: str,
    *,
    message_id: int | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Create an active branch from session_id while leaving the source session active."""
    created = store._sessions.branch_session(  # noqa: SLF001
        session_id, message_id=message_id, title=title,
    )
    return {
        "ok": True,
        "session_id": created["session_id"],
        "parent_session_id": session_id,
        "branch_point_message_id": int(created.get("branch_point_message_id") or 0),
        "title": created["title"],
        "lifecycle": created["lifecycle"],
        "generation": created["generation"],
    }


def select_startup_session(store: Any) -> dict[str, Any]:
    """Deterministically select the active startup session (never retired/ended/archived)."""
    return store._sessions.select_startup_session()  # noqa: SLF001

"""Session context reset, diff/rewind/fork/compress, classification audit, and safe delete."""

from __future__ import annotations

import re
from typing import Any, Mapping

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
) -> dict[str, Any]:
    """Non-destructively start a fresh conversation context while preserving searchable history and memory."""
    sid = (session_id or "").strip() or MAIN_CHAT_SESSION_ID
    res = rt.store.reset_session_context(
        sid,
        reason=reason,
        runtime_signature=live_runtime_signature(rt),
    )
    if hasattr(rt.store, "clear_active_task"):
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
    except Exception:  # noqa: BLE001
        pass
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
        with rt.store._lock, rt.store._connect() as conn:  # noqa: SLF001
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


def session_compress(rt: Any, session_id: str) -> dict[str, Any]:
    """Run on-demand LLM-backed context compaction for a session while preserving searchable history."""
    from jaeger_memory.context_guard import ContextBudget, ContextGuard

    msgs = rt.store.list_messages(session_id)
    convo = [
        {"role": str(m.get("role") or "user"), "content": str(m.get("content") or "")}
        for m in msgs
        if str(m.get("role") or "") in ("user", "assistant") and str(m.get("content") or "").strip()
    ]
    if len(convo) < 2:
        return {"ok": True, "session_id": session_id, "compacted": False, "before_messages": len(convo), "summary": ""}

    def _llm_sum(text: str) -> str:
        resp = rt.model.complete(
            [
                {
                    "role": "system",
                    "content": (
                        "Summarize this conversation into concise handoff notes preserving goals, "
                        "key decisions, exact file paths, constraints, and open next steps."
                    ),
                },
                {"role": "user", "content": text[:16_000]},
            ],
            temperature=0.0,
            max_tokens=600,
        )
        return str(resp.get("content") or "").strip()

    guard = ContextGuard(ContextBudget(ctx_window=1536, reserve_for_completion=256, safety_margin=64), summarizer=_llm_sum)
    before_tokens = guard.estimate_messages_tokens(convo, system_prompt="", tools=())
    summary_text = ""
    try:
        trimmed = guard.trim_to_fit(convo, system_prompt="", tools=())
        for m in trimmed.messages:
            if str(m.get("content") or "").startswith("[EARLIER CONTEXT"):
                summary_text = str(m["content"])
                break
    except Exception:  # noqa: BLE001
        summary_text = ""
    if not summary_text:
        try:
            joined = "\n".join(f"{m['role']}: {m['content'][:400]}" for m in convo[-24:])
            summary_text = _llm_sum(joined)
        except Exception:  # noqa: BLE001
            summary_text = "; ".join(m["content"][:100] for m in convo[-4:])
    reset_info = reset_session_context(rt, session_id, reason="session_compress")
    if summary_text:
        rt.store.append_message(
            session_id,
            "assistant",
            f"[Session context compressed]\n{summary_text}",
            metadata={"source": "session_compress"},
        )
    after_tokens = guard.estimate_messages_tokens(
        [{"role": "assistant", "content": summary_text}], system_prompt="", tools=()
    )
    return {
        "ok": True,
        "session_id": session_id,
        "compacted": True,
        "before_messages": len(convo),
        "before_tokens_est": before_tokens,
        "after_tokens_est": after_tokens,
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
    if sid == MAIN_CHAT_SESSION_ID:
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

"""Bot 1-on-1 DM threads, agent-to-agent session log, and dispatch chat actions."""

from __future__ import annotations

import re
import time
from typing import Any, Mapping

from ..store import AGENT_SESSION_ID
from ..visuals import extract_reply_visuals
import logging

logger = logging.getLogger(__name__)


def append_agent_session(
    rt: Any,
    sender: str,
    body: str,
    *,
    kind: str = "status",
    meta: Mapping[str, Any] | None = None,
) -> int | None:
    """Record an internal agent-to-agent message inside `sess_jaeger_agents` (NEVER into Main Chat)."""
    clean_body = str(body or "").strip()
    if not clean_body:
        return None
    try:
        rt.store.agent_session()
        msg_id = rt.store.append_message(
            AGENT_SESSION_ID,
            "assistant",
            f"[{sender}] {clean_body}",
            metadata={"source": "agent_to_agent", "sender": sender, "kind": kind, **dict(meta or {})},
        )
        rt.global_bus.publish(
            "agent_session.message",
            {
                "session_id": AGENT_SESSION_ID,
                "message_id": msg_id,
                "sender": sender,
                "kind": kind,
                "preview": clean_body[:240],
            },
        )
        return msg_id
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
        return None


def post_proactive_chat_briefing(rt: Any, headline: str, body: str, *, urgent: bool = False) -> bool:
    """Route autonomous/subagent progress strictly to `sess_jaeger_agents`."""
    rt._last_proactive_chat_at = time.time()
    text = f"**{headline.strip()}**\n\n{body.strip()}"
    msg_id = append_agent_session(
        rt,
        "autonomous_worker",
        text,
        kind="urgent_alert" if urgent else "progress",
        meta={"headline": headline.strip()[:120], "urgent": urgent},
    )
    return msg_id is not None


def _clean_bot_slug(bot_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", str(bot_id or "").strip().lower()).strip("._-") or "worker"


def resolve_canonical_bot_session_id(store: Any, bot_id: str, *, bot_roster: Any = None) -> str:
    """Resolve the canonical sess_bot_<id> session ID without creating or mutating rows."""
    clean = _clean_bot_slug(bot_id)
    if clean == "chief":
        return AGENT_SESSION_ID
    bot = bot_roster.get(clean) if bot_roster is not None else None
    bot_created_at = float(getattr(bot, "created_at", 0.0) or 0.0) if bot is not None else 0.0
    sid = f"sess_bot_{clean}"
    existing = store.get_session(sid)
    if existing is not None and bot_created_at > 0.0:
        meta = existing.get("metadata") if isinstance(existing.get("metadata"), Mapping) else {}
        sess_epoch = float(meta.get("bot_created_at") or existing.get("created_at") or 0.0)
        if bot_created_at > sess_epoch + 1e-6:
            return f"sess_bot_{clean}_{int(bot_created_at * 1_000_000)}"
    return sid


def ensure_bot_dm_session_for_store(store: Any, bot_id: str, *, bot_roster: Any = None) -> str:
    """Ensure and return the canonical sess_bot_<id> session for a bot using a store handle."""
    clean = _clean_bot_slug(bot_id)
    # The dispatcher is Jaeger, not a specialist. Never put worker traffic in owner chat.
    if clean == "chief":
        store.agent_session()
        return AGENT_SESSION_ID
    bot = bot_roster.get(clean) if bot_roster is not None else None
    bot_created_at = float(getattr(bot, "created_at", 0.0) or 0.0) if bot is not None else 0.0
    sid = resolve_canonical_bot_session_id(store, clean, bot_roster=bot_roster)
    existing = store.get_session(sid)
    if existing is None:
        label = bot.name if bot is not None else f"@{clean}"
        meta_out: dict[str, Any] = {"kind": "bot_dm", "bot_id": clean, "internal": True}
        if bot_created_at > 0.0:
            meta_out["bot_created_at"] = bot_created_at
        try:
            store.create_session(
                title=f"Direct Chat · {label}",
                session_id=sid,
                metadata=meta_out,
            )
        except Exception:
            if store.get_session(sid) is None:
                raise
    return sid


def ensure_bot_dm_session(rt: Any, bot_id: str) -> str:
    return ensure_bot_dm_session_for_store(rt.store, bot_id, bot_roster=getattr(rt, "bot_roster", None))


def append_bot_dm_message(
    rt: Any,
    bot_id: str,
    role: str,
    body: str,
    *,
    meta: Mapping[str, Any] | None = None,
) -> int | None:
    clean_body = str(body or "").strip()
    if not clean_body:
        return None
    try:
        clean_bot = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(bot_id or "").strip().lower()).strip("._-") or "worker"
        sid = ensure_bot_dm_session(rt, clean_bot)
        if sid == AGENT_SESSION_ID:
            return append_agent_session(rt, "Jaeger", clean_body, kind="dispatch",
                                        meta={**dict(meta or {}), "dispatcher_role": role})
        resolved_role = "user" if role == "user" else "assistant"
        msg_meta: dict[str, Any] = {"source": "bot_dm", "bot_id": clean_bot, **dict(meta or {})}
        if resolved_role == "assistant":
            existing_vis = msg_meta.get("visuals") if isinstance(msg_meta.get("visuals"), list) else None
            media_items = msg_meta.get("media") if isinstance(msg_meta.get("media"), list) else None
            reply_visuals = extract_reply_visuals(clean_body, media_items, existing_vis)
            if reply_visuals:
                msg_meta["visuals"] = reply_visuals
        msg_id = rt.store.append_message(
            sid,
            resolved_role,
            clean_body,
            metadata=msg_meta,
        )
        dm_payload = {
            "bot_id": clean_bot,
            "session_id": sid,
            "message_id": msg_id,
            "role": role,
            "preview": clean_body[:240],
        }
        rt.global_bus.publish("bot.dm", dm_payload)
        try:
            rt.hub.publish(sid, "bot.dm", dm_payload)
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
        return msg_id
    except Exception as exc:
        logger.warning("append_bot_dm_message failed for bot=%s: %s", bot_id, exc, exc_info=True)
        return None


def _resolve_worker_owner(
    worker: Mapping[str, Any],
    assignments_by_agent: Mapping[str, Any],
    subagent_meta: Mapping[str, Any],
) -> str:
    """Resolve explicit owner for a running Worker before falling back to role matching."""
    for key in ("owner_agent", "ownerAgent", "parent_agent_id", "parentAgentId"):
        val = str(worker.get(key) or "").strip().lower()
        if val:
            return val
    aid = str(worker.get("agent_id") or "").strip()
    if aid:
        meta = subagent_meta.get(aid)
        if isinstance(meta, Mapping):
            for key in ("owner_agent", "ownerAgent", "parent_agent_id", "parentAgentId"):
                val = str(meta.get(key) or "").strip().lower()
                if val:
                    return val
        asg = assignments_by_agent.get(aid)
        if asg is not None:
            for attr in ("parent_agent_id", "owner_agent", "assignee"):
                val = str(getattr(asg, attr, "") or "").strip().lower()
                if val and val != aid.lower():
                    return val
            req = str(getattr(asg, "requester", "") or "").strip().lower()
            if req.startswith("sess_bot_"):
                return req.removeprefix("sess_bot_")
    return ""


def _match_running_worker(
    bot_id: str,
    running_agents: list[dict[str, Any]],
    assignments_by_agent: Mapping[str, Any],
    subagent_meta: Mapping[str, Any],
) -> dict[str, Any] | None:
    target = str(bot_id or "").strip().lower()
    # Pass 1: explicit owner attribution (owner_agent / ownerAgent / assignment parent owner).
    for worker in running_agents:
        owner = _resolve_worker_owner(worker, assignments_by_agent, subagent_meta)
        if owner and owner == target:
            return worker
    # Pass 2: fallback to role match ONLY when the worker has no explicit owner.
    for worker in running_agents:
        owner = _resolve_worker_owner(worker, assignments_by_agent, subagent_meta)
        if owner:
            continue
        if str(worker.get("role") or "").strip().lower() == target:
            return worker
    return None


def list_bots_status(rt: Any, *, include_disabled: bool = False) -> dict[str, Any]:
    """Return all specialist bots with live presence, routing config, pending questions, and last DM preview."""
    running_agents = [
        a for a in rt.subagents.list_agents(include_completed=False, limit=40)
        if a.get("status") == "running"
    ]
    all_assignments = rt.assignments.list_assignments(limit=60)
    assignments_by_agent = {
        str(getattr(a, "agent_id", "") or ""): a
        for a in all_assignments
        if getattr(a, "agent_id", None)
    }
    subagent_meta = getattr(rt, "_subagent_meta", None) or {}
    bot_colors = {
        "coder": "#38bdf8",
        "ops": "#f59e0b",
        "researcher": "#a855f7",
        "creator": "#ec4899",
        "gemini": "#4285f4",
        "codex": "#10b981",
    }
    bots_out: list[dict[str, Any]] = []
    for bot in rt.bot_roster.list_bots(enabled_only=not include_disabled):
        live = _match_running_worker(bot.bot_id, running_agents, assignments_by_agent, subagent_meta)
        bot_asgs = [a for a in all_assignments if a.assignee == bot.bot_id]
        waiting = [a for a in bot_asgs if a.status == "needs_person"]
        sid = f"sess_bot_{bot.bot_id}"
        last_msg = None
        msg_count = 0
        if rt.store.get_session(sid) is not None:
            msgs = rt.store.list_messages(sid, limit=200, latest=True)
            msg_count = len(msgs)
            if msgs:
                last_msg = msgs[-1]
        specialty_text = str(getattr(bot, "specialty", "") or "").strip()
        if waiting:
            presence = "waiting"
            status = "waiting_on_you"
            status_line = f"Waiting on you: {(waiting[0].question or waiting[0].title)[:90]}"
        elif live is not None:
            meta = subagent_meta.get(str(live.get("agent_id") or "")) or {}
            presence = "working"
            status = "working"
            status_line = str(meta.get("task") or live.get("title") or "Working…")[:90]
        else:
            presence = "idle"
            status = "idle"
            status_line = (specialty_text or "Ready")[:90]
        is_lead = bool(getattr(bot, "is_chief", False)) or bot.bot_id in ("jaeger", "chief")
        level = "lead" if is_lead else ("worker" if getattr(bot, "kind", "agent") == "worker" else "teammate")
        bots_out.append({
            "bot_id": bot.bot_id,
            "name": bot.name,
            "kind": getattr(bot, "kind", "agent"),
            "level": level,
            "status": status,
            "aliases": list(getattr(bot, "aliases", ())),
            "role": specialty_text or bot.name,
            "specialty": specialty_text,
            "instructions": str(getattr(bot, "instructions", "") or ""),
            "model_override": str(getattr(bot, "model_override", "") or ""),
            "backend": str(getattr(bot, "backend", "jaeger_loop") or "jaeger_loop"),
            "acp_agent": str(getattr(bot, "acp_agent", "") or ""),
            "use_worktree": bool(getattr(bot, "use_worktree", True)),
            "enabled": bool(getattr(bot, "enabled", True)),
            "approval_level": str(getattr(bot, "approval_level", "ask_on_write") or "ask_on_write"),
            "is_chief": bool(getattr(bot, "is_chief", False)),
            "color": bot_colors.get(bot.bot_id, "#6366f1"),
            "specialties": [p.strip() for p in re.split(r"[,;/]+", specialty_text) if p.strip()],
            "presence": presence,
            "status_line": status_line,
            "running_agent_id": str(live.get("agent_id") or "") if live else "",
            "pending_questions": [
                {
                    "assignment_id": w.assignment_id,
                    "title": w.title,
                    "question": w.question,
                    "updated_at": w.updated_at,
                }
                for w in waiting[:5]
            ],
            "waiting_count": len(waiting),
            "message_count": msg_count,
            "last_message": str((last_msg or {}).get("content") or "")[:160],
            "last_activity_at": float((last_msg or {}).get("created_at") or (bot_asgs[0].updated_at if bot_asgs else 0.0)),
        })
    return {"ok": True, "bots": bots_out, "count": len(bots_out)}


def upsert_bot_profile(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Create or update a specialist bot profile (model override, oMLX, or ACP backend)."""
    bid = str(payload.get("bot_id") or "").strip().lower()
    existing = rt.bot_roster.get(bid) if bid else None
    name = str(payload.get("name") or (existing.name if existing else "")).strip()
    specialty = str(payload.get("specialty") or (existing.specialty if existing else "")).strip()
    if not name:
        return {"ok": False, "error": "name is required", "status": 400}
    try:
        use_worktree_val = (
            payload.get("use_worktree")
            if "use_worktree" in payload
            else (payload.get("acp_isolate_worktree") if "acp_isolate_worktree" in payload else None)
        )
        bot = rt.bot_roster.upsert(
            bot_id=bid,
            name=name,
            specialty=specialty or name,
            instructions=str(payload.get("instructions") if "instructions" in payload else (existing.instructions if existing else "")),
            model_override=str(payload.get("model_override") or "") if "model_override" in payload else None,
            enabled=bool(payload.get("enabled", existing.enabled if existing else True)),
            approval_level=payload.get("approval_level") if "approval_level" in payload else None,
            send_policy=payload.get("send_policy") if "send_policy" in payload else None,
            spending_limit_usd=payload.get("spending_limit_usd") if "spending_limit_usd" in payload else None,
            disabled_tools=payload.get("disabled_tools") if "disabled_tools" in payload else None,
            is_chief=payload.get("is_chief") if "is_chief" in payload else None,
            backend=payload.get("backend") if "backend" in payload else None,
            acp_agent=payload.get("acp_agent") if "acp_agent" in payload else None,
            use_worktree=use_worktree_val,
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "status": 400}
    rt.global_bus.publish("bot.updated", {"bot_id": bot.bot_id, "backend": bot.backend, "model_override": bot.model_override})
    return {"ok": True, "bot": bot.to_dict()}


def delete_bot_profile(rt: Any, bot_id: str) -> dict[str, Any]:
    """Remove a custom specialist bot from the roster."""
    try:
        removed = rt.bot_roster.remove(bot_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "status": 400}
    if not removed:
        return {"ok": False, "error": f"Unknown bot '{bot_id}'", "status": 404}
    rt.global_bus.publish("bot.deleted", {"bot_id": str(bot_id).strip().lower()})
    return {"ok": True, "deleted": True, "bot_id": str(bot_id).strip().lower()}


def resolve_specialist_bot(rt: Any, bot_id: str) -> Any | None:
    """Resolve an agent from BotRoster first, then fallback to canonical specialist/Nexus profile."""
    from jaeger_orchestration import SpecialistBot
    from ..agent_registry import resolve_agent_id
    from .. import native_identity

    raw = str(bot_id or "").strip()
    if not raw:
        return None
    canonical = resolve_agent_id(raw)
    roster = getattr(rt, "bot_roster", None)
    if roster is not None:
        bot = roster.get(canonical) or (roster.get(raw) if raw.lower() != canonical else None)
        if bot is None and hasattr(roster, "list_bots"):
            bot = next((b for b in roster.list_bots() if resolve_agent_id(b.bot_id) == canonical), None)
        if bot is not None:
            return bot
    store = getattr(rt, "store", None)
    loaded = native_identity.load(store, canonical) if canonical else None
    if loaded is None and raw != canonical:
        loaded = native_identity.load(store, raw)
    if loaded is None:
        return None
    agent, _identity = loaded
    return SpecialistBot(
        bot_id=agent.agent_id,
        name=agent.name,
        specialty=agent.role or agent.description or "Specialist agent",
        instructions=agent.discipline or "",
        enabled=True,
        builtin=not agent.agent_id.startswith("profile-"),
        approval_level="ask_on_write" if agent.read_only else "workspace_sandbox",
        backend="jaeger_loop",
        kind="agent",
    )


def get_bot_messages(rt: Any, bot_id: str, *, limit: int = 80) -> dict[str, Any]:
    """Return direct 1-on-1 DM thread and live assignment state for a specialist bot."""
    bot = resolve_specialist_bot(rt, bot_id)
    if bot is None:
        return {"ok": False, "error": f"Unknown bot '{bot_id}'"}
    sid = ensure_bot_dm_session(rt, bot.bot_id)
    messages = rt.store.list_messages(sid, limit=max(1, min(int(limit), 200)), latest=True)
    seen_aids: set[str] = set()
    records = []
    for req_scope in (sid, "chief"):
        for rec in rt.assignments.list_assignments(assignee=bot.bot_id, requester=req_scope, limit=40):
            if rec.assignment_id not in seen_aids:
                seen_aids.add(rec.assignment_id)
                records.append(rec)
    records.sort(key=lambda a: float(getattr(a, "updated_at", 0.0) or 0.0), reverse=True)
    records = records[:40]
    assignments = [a.to_dict() for a in records]
    running = [a for a in records if a.status == "running"][:1]
    live = None
    if running:
        target = running[0]
        worker = rt.subagents.get_agent(target.agent_id)
        if worker and worker["status"] == "running":
            live = {**worker, "assignment_id": target.assignment_id}
    bot_colors = {
        "coder": "#38bdf8",
        "ops": "#f59e0b",
        "researcher": "#a855f7",
        "creator": "#ec4899",
    }
    specialty_text = str(getattr(bot, "specialty", "") or "").strip()
    return {
        "ok": True,
        "bot": {
            "bot_id": bot.bot_id,
            "name": bot.name,
            "role": specialty_text or bot.name,
            "color": bot_colors.get(bot.bot_id, "#6366f1"),
            "specialties": [p.strip() for p in re.split(r"[,;/]+", specialty_text) if p.strip()],
        },
        "session_id": sid,
        "messages": messages,
        "assignments": assignments,
        "running": live,
    }


def launch_dispatch_ready(rt: Any, bot_id: str, sid: str) -> dict[str, Any] | None:
    from .assignment_coordinator import is_specialist_free, run_assignment_worker

    with rt._dispatch_chat_lock:
        if rt.governor.snapshot().get("estop_active") or not is_specialist_free(rt, bot_id):
            return None
        ready = rt.assignments.list_assignments(
            status=("queued", "resume"), assignee=bot_id, requester=sid, ready_only=True, limit=1,
        )
        if not ready:
            return None
        try:
            return run_assignment_worker(rt, ready[0].assignment_id)
        except RuntimeError:
            logger.debug("Suppressed exception", exc_info=True)
            return None


def dispatch_chat_action(rt: Any, bot_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "")
    text = str(payload.get("message") or "").strip()
    request_id = str(payload.get("request_id") or "")
    target_id = str(payload.get("assignment_id") or "")
    worker_id = str(payload.get("agent_id") or "")
    sid = ensure_bot_dm_session(rt, bot_id)
    mode = str(payload.get("mode") or "work")
    if payload.get("session_id") != sid:
        return {"ok": False, "error": "Dispatch conversation changed. Refresh before sending."}
    if (action not in ("send", "queue", "steer", "resume", "stop", "status")
            or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", request_id)
            or mode not in ("work", "consult") or len(text) > 12000
            or (not text and action != "stop")):
        return {"ok": False, "error": "Invalid Dispatch action."}
    prior = rt.store.find_dispatch_receipt(sid, request_id)
    if prior:
        fields = prior["metadata"]
        if (fields.get("action"), fields.get("target"), prior["content"]) != (action, target_id, text or "Stop work"):
            return {"ok": False, "error": "Request ID already used for a different Dispatch action."}
        return {"ok": True, "action": action, "session_id": sid, "assignment_id": fields.get("assignment_id"), "deduped": True}
    target = rt.assignments.get(target_id) if target_id else None
    if action in ("queue", "resume", "steer", "stop") and (
        not target or target.assignee != bot_id or target.requester != sid
    ):
        return {"ok": False, "error": "That assignment is not in this conversation."}
    aid = target_id
    if action in ("send", "queue"):
        result = rt.assignments.enqueue(
            assignee=bot_id, title=text.splitlines()[0][:140], brief=text, requester=sid, mode=mode,
            dispatch_request_id=request_id, queue_after=target_id if action == "queue" else "",
        )
        if not result.get("ok"):
            return result
        aid = result["assignment"]["assignment_id"]
    elif action == "resume":
        answer = rt.assignments.answer_question(target_id, text, answered_by="owner")
        if not answer.get("ok"):
            return answer
    elif action in ("steer", "stop"):
        if target.status != "running" or not worker_id or target.agent_id != worker_id:
            return {"ok": False, "error": "The selected worker is no longer running this assignment."}
        if action == "steer":
            def on_applied():
                with rt._dispatch_chat_lock:
                    append_bot_dm_message(rt, bot_id, "assistant", "Steer applied",
                                          meta={"assignment_id": aid, "steer_request_id": request_id})
            if not rt.subagents.steer_live(worker_id, text, on_applied=on_applied):
                return {"ok": False, "error": "The worker finished before steering could be delivered."}
        else:
            if not rt.subagents.cancel(worker_id, reason="Stopped by owner"):
                return {"ok": False, "error": "The worker already stopped."}
            rt.assignments.cancel(aid, reason="Stopped by owner")
    msg_id = append_bot_dm_message(
        rt, bot_id, "user", text or "Stop work", meta={"dispatch_request_id": request_id,
              "assignment_id": aid, "target": target_id, "action": action, "mode": mode},
    )
    if action == "steer":
        append_bot_dm_message(rt, bot_id, "assistant", "Steer sent", meta={"assignment_id": aid})
    elif action == "status":
        jobs = rt.assignments.list_assignments(assignee=bot_id, requester=sid, limit=20)
        current = next((j for j in jobs if j.status == "running"), None) or next(
            (j for j in jobs if j.status in ("needs_person", "needs_input", "waiting")), None)
        status = (f"{current.title} is {current.status.replace('_', ' ')}." if current else
                  "No assignment is running in this conversation.")
        queued = sum(j.status in ("queued", "resume") for j in jobs)
        append_bot_dm_message(rt, bot_id, "assistant", status + (f" {queued} queued." if queued else ""),
                              meta={"assignment_id": current.assignment_id if current else "", "status": "dispatch_status"})
    elif action in ("send", "queue", "resume"):
        launch_dispatch_ready(rt, bot_id, sid)
    return {"ok": True, "action": action, "assignment_id": aid, "session_id": sid, "message_id": msg_id}


def send_bot_dm(rt: Any, bot_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Send a direct 1-on-1 message to a specialist bot."""
    from .assignment_coordinator import coordinate_bots, run_assignment_worker

    bot = resolve_specialist_bot(rt, bot_id)
    if bot is None:
        return {"ok": False, "error": f"Unknown bot '{bot_id}'"}
    if "action" in payload:
        with rt._dispatch_chat_lock:
            return dispatch_chat_action(rt, bot.bot_id, payload)
    msg = str(payload.get("message") or "").strip()
    if not msg:
        return {"ok": False, "error": "message is required"}
    mode = str(payload.get("mode") or "work").strip().lower()
    explicit_aid = str(payload.get("assignment_id") or "").strip()
    sid = ensure_bot_dm_session(rt, bot.bot_id)
    user_msg_id = append_bot_dm_message(rt, bot.bot_id, "user", msg, meta={"mode": mode})

    target_aid = explicit_aid
    if not target_aid:
        waiting = [
            a for a in rt.assignments.list_assignments(limit=30)
            if a.assignee == bot.bot_id and a.status in ("needs_input", "needs_person")
        ]
        if waiting:
            target_aid = waiting[0].assignment_id
    if target_aid:
        ans = rt.assignments.answer_question(target_aid, msg, answered_by="owner")
        if ans.get("ok"):
            run_res = run_assignment_worker(rt, target_aid)
            return {
                "ok": True,
                "bot_id": bot.bot_id,
                "session_id": sid,
                "message_id": user_msg_id,
                "action": "answered_question",
                "assignment_id": target_aid,
                "dispatch": run_res,
            }

    dispatch = coordinate_bots(
        rt,
        bot_ids=[bot.bot_id],
        message=msg,
        reason=str(payload.get("title") or msg.splitlines()[0][:100]),
        consult=(mode == "consult"),
        rework=bool(payload.get("rework", False)),
        record_request_in_dm=False,
        requester=sid,
    )
    return {
        "ok": bool(dispatch.get("ok", True)),
        "bot_id": bot.bot_id,
        "session_id": sid,
        "message_id": user_msg_id,
        "action": "dispatched",
        "dispatch": dispatch,
    }

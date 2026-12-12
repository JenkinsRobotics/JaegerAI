"""Supervised Gateway turn execution for ACP-backed specialist bots (streaming, approvals, Stop, worktrees)."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..client_controls import ClientControls
from ..coordinator import ACTIVE_RUN_CONTEXT
from ..stream import SessionEventHub, StaleWriterError
from .approval_coordinator import has_live_ui, notify_approval_resolved
from .tool_dispatcher import workspace_for_session

__all__ = [
    "execute_acp_bot_turn",
    "map_decision_to_acp_permission_outcome",
    "request_acp_permission",
    "resolve_acp_bot_for_turn",
]

logger = logging.getLogger(__name__)


def resolve_acp_bot_for_turn(rt: Any, session_id: str, run_ctx: Mapping[str, Any] | None = None) -> Any | None:
    """Return the SpecialistBot when a session targets an ACP-backed bot, else None."""
    roster = getattr(rt, "bot_roster", None)
    if roster is None:
        return None
    candidates: list[str] = []
    sid = str(session_id or "").strip()
    if sid.startswith("sess_bot_"):
        candidates.append(sid[len("sess_bot_") :].strip().lower())
    ctx = run_ctx or {}
    if ctx.get("agent_id"):
        candidates.append(str(ctx["agent_id"]).strip().lower())
    store = getattr(rt, "store", None)
    if store is not None and sid:
        try:
            row = store.get_session(sid)
            meta = row.get("metadata") if isinstance(row, Mapping) and isinstance(row.get("metadata"), Mapping) else {}
            if meta.get("bot_id"):
                candidates.append(str(meta["bot_id"]).strip().lower())
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not inspect session metadata for ACP routing (%s): %s", sid, exc, exc_info=True)
    for bot_id in candidates:
        if not bot_id:
            continue
        bot = roster.get(bot_id)
        if bot is not None and getattr(bot, "enabled", True) and str(getattr(bot, "backend", "") or "") == "acp":
            if str(getattr(bot, "acp_agent", "") or "").strip():
                return bot
    return None


def _option_id(opt: Mapping[str, Any]) -> str:
    return str(opt.get("optionId") or opt.get("option_id") or "").strip()


def _option_kind(opt: Mapping[str, Any]) -> str:
    return str(opt.get("kind") or "").strip().lower()


def map_decision_to_acp_permission_outcome(
    decision: str,
    options: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Map Jaeger's approval verdict onto the ACP agent's offered permission options (fail-closed)."""
    clean = str(decision or "").strip().lower()
    valid_opts = [opt for opt in options if isinstance(opt, Mapping) and _option_id(opt)]
    if not valid_opts:
        return {"outcome": {"outcome": "cancelled"}}

    def _pick(*preferred_kinds: str) -> str | None:
        for want in preferred_kinds:
            for opt in valid_opts:
                if _option_kind(opt) == want or _option_id(opt).lower() == want:
                    return _option_id(opt)
        return None

    if clean in ("allow_always", "always"):
        chosen = _pick("allow_always", "allow_once")
        if chosen:
            return {"outcome": {"outcome": "selected", "optionId": chosen}}
        return {"outcome": {"outcome": "cancelled"}}

    if clean in ("approve", "approved", "allow", "yes", "allow_session", "session"):
        chosen = _pick("allow_once", "allow_always")
        if chosen:
            return {"outcome": {"outcome": "selected", "optionId": chosen}}
        return {"outcome": {"outcome": "cancelled"}}

    if clean in ("deny", "denied", "reject", "no"):
        chosen = _pick("reject_once", "deny", "reject_always")
        if chosen:
            return {"outcome": {"outcome": "selected", "optionId": chosen}}
        return {"outcome": {"outcome": "cancelled"}}

    return {"outcome": {"outcome": "cancelled"}}


def _extract_permission_details(req_params: Mapping[str, Any], acp_agent: str) -> tuple[str, str, str]:
    tool_call = req_params.get("toolCall") if isinstance(req_params.get("toolCall"), Mapping) else {}
    title = str(tool_call.get("title") or "").strip()
    kind = str(tool_call.get("kind") or "").strip()
    raw_input = tool_call.get("rawInput") if isinstance(tool_call.get("rawInput"), Mapping) else {}
    command = str(raw_input.get("command") or raw_input.get("path") or raw_input.get("file_path") or "").strip()
    tool_name = f"acp:{acp_agent}:{kind or 'action'}"
    prompt_parts = [f"ACP agent @{acp_agent} requests permission"]
    if title:
        prompt_parts.append(title)
    if command:
        prompt_parts.append(f"Target: {command[:280]}")
    prompt_text = "\n".join(prompt_parts)
    return tool_name, prompt_text, command[:280]


def request_acp_permission(
    rt: Any,
    *,
    session_id: str,
    generation: int,
    acp_agent: str,
    req_params: Mapping[str, Any],
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Route an ACP `session/request_permission` callback through Jaeger's canonical approval system."""
    if rt.governor.snapshot().get("estop_active"):
        return {"outcome": {"outcome": "cancelled"}}
    if cancel_event is not None and cancel_event.is_set():
        return {"outcome": {"outcome": "cancelled"}}

    offered = req_params.get("options") if isinstance(req_params.get("options"), list) else []
    tool_name, prompt_text, command = _extract_permission_details(req_params, acp_agent)
    effective_gen = max(1, int(generation))

    row = rt.store.create_approval(
        session_id,
        tool_name,
        prompt_text,
        execution_generation=effective_gen,
    )
    aid = str(row["approval_id"])

    gate = threading.Event()
    holder: list[str] = []
    with rt._approval_waiters_lock:
        rt._approval_waiters[aid] = (gate, holder)
        rt._approval_proposals[aid] = (tool_name, {"command": command, "acp_agent": acp_agent})

    payload = {
        "approval_id": aid,
        "session_id": session_id,
        "execution_generation": effective_gen,
        "tool_name": tool_name,
        "prompt": prompt_text,
        "command": command or None,
        "from_worker": False,
    }
    try:
        rt.hub.publish(session_id, "approval.requested", payload, generation=effective_gen)
    except StaleWriterError:
        return {"outcome": {"outcome": "cancelled"}}
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not publish ACP approval.requested to session hub: %s", exc, exc_info=True)
    rt.global_bus.publish("approval.requested", payload)

    env_timeout = os.environ.get("JAEGER_APPROVAL_TIMEOUT_S", "").strip()
    if env_timeout:
        timeout_s = max(0.5, float(env_timeout))
    elif has_live_ui(rt):
        timeout_s = 300.0
    else:
        timeout_s = 120.0
    deadline = time.monotonic() + timeout_s
    decision = "cancelled"
    try:
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                decision = "cancelled"
                break
            if rt.governor.snapshot().get("estop_active"):
                decision = "cancelled"
                break
            if gate.wait(timeout=0.05):
                decision = holder[0] if holder else "denied"
                break
        if cancel_event is not None and cancel_event.is_set():
            decision = "cancelled"
        return map_decision_to_acp_permission_outcome(decision, offered)
    finally:
        with rt._approval_waiters_lock:
            rt._approval_waiters.pop(aid, None)
            rt._approval_proposals.pop(aid, None)
        if rt.store.resolve_approval(aid, decision="deny", note="ACP approval window closed"):
            notify_approval_resolved(rt, aid, "denied", session_id)
            try:
                rt.hub.publish(
                    session_id,
                    "approval.resolved",
                    {"approval_id": aid, "decision": "cancelled", "execution_generation": effective_gen},
                    generation=effective_gen,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed publishing ACP approval.resolved cleanup: %s", exc, exc_info=True)


def execute_acp_bot_turn(
    rt: Any,
    bot: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
) -> dict[str, Any]:
    """Run one Studio/Gateway turn on an external ACP coding CLI with streaming, approvals, Stop & worktrees."""
    bridge = getattr(rt, "acp_bridge", None)
    if bridge is None:
        return {
            "ok": False,
            "verdict": "error",
            "error": "ACP bridge is not initialized on this Gateway runtime.",
            "content": "ACP bridge unavailable.",
        }

    acp_agent = str(getattr(bot, "acp_agent", "") or "").strip().lower()
    use_worktree = bool(getattr(bot, "use_worktree", True))
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    controls = ClientControls.parse(run_ctx.get("client_controls"))
    requested_model = str(controls.model or getattr(bot, "model_override", "") or "").strip() or None

    mailbox = rt.coordinator.get_active_mailbox(session_id)
    cancel_event = mailbox.abort_event if mailbox is not None else threading.Event()
    turn_workspace = workspace_for_session(rt, session_id, require_bound=True)
    request_id = str(run_ctx.get("request_id") or "")
    continuation = rt.store.acp_continuation(session_id, acp_agent) if request_id else None
    if continuation is not None and continuation["phase"] == "dispatched":
        previous_id = continuation["request_id"]
        message = f"ACP request {previous_id} has an unknown outcome. Review its workspace and acknowledge the receipt before continuing."
        return {"ok": False, "verdict": "error", "code": "acp_review_required", "error": message, "content": message}
    step_counter = [0]

    def _on_dispatch(provider_session_id: str, path: Path, isolated: bool) -> None:
        rt.store.record_acp_dispatch(request_id, {
            "agent_id": acp_agent,
            "provider_session_id": provider_session_id,
            "workspace": str(turn_workspace.resolve()),
            "path": str(path.resolve()),
            "isolated": isolated,
        })

    def _on_delta(chunk: str, channel: str) -> None:
        if not chunk or cancel_event.is_set():
            return
        event_name = "thinking.delta" if channel == "reasoning" else "text.delta"
        try:
            hub.publish(session_id, event_name, {"delta": chunk}, generation=generation)
        except StaleWriterError:
            cancel_event.set()

    def _on_tool_update(update: dict[str, Any]) -> None:
        if cancel_event.is_set():
            return
        status = str(update.get("status") or "").strip().lower()
        call_id = str(update.get("toolCallId") or f"acp_tc_{step_counter[0]}")
        title = str(update.get("title") or update.get("kind") or f"acp:{acp_agent}")
        if status in ("completed", "done", "succeeded"):
            ev_name = "tool.completed"
        elif status in ("failed", "error", "cancelled"):
            ev_name = "tool.failed"
        else:
            step_counter[0] += 1
            ev_name = "tool.started"
        payload: dict[str, Any] = {
            "call_id": call_id,
            "tool": f"acp:{acp_agent}",
            "step": step_counter[0],
            "summary": title[:200],
            "arguments": dict(update.get("rawInput") or {}) if isinstance(update.get("rawInput"), Mapping) else {},
        }
        if ev_name == "tool.failed":
            payload["error"] = status or "failed"
        try:
            hub.publish(session_id, ev_name, payload, generation=generation)
        except StaleWriterError:
            cancel_event.set()

    def _on_permission(req_params: Mapping[str, Any], ev: threading.Event | None = None) -> dict[str, Any]:
        return request_acp_permission(
            rt,
            session_id=session_id,
            generation=generation,
            acp_agent=acp_agent,
            req_params=req_params,
            cancel_event=ev or cancel_event,
        )

    rt.governor.begin_owner_work(reason=f"acp:{acp_agent}:{session_id}")
    try:
        res = bridge.run_prompt(
            prompt=prompt,
            agent_ids=[acp_agent],
            cwd=turn_workspace,
            thread_id=session_id,
            use_worktree=use_worktree,
            timeout_s=float(os.environ.get("JAEGER_ACP_TIMEOUT_S", "180")),
            on_delta=_on_delta,
            on_tool_update=_on_tool_update,
            on_permission_request=_on_permission,
            cancel_event=cancel_event,
            model=requested_model,
            continuation=continuation,
            on_dispatch=_on_dispatch if request_id else None,
        )
    finally:
        rt.governor.end_owner_work()

    wt_info = res.get("worktree") if isinstance(res.get("worktree"), Mapping) else {}
    inner = res.get("result") if isinstance(res.get("result"), Mapping) else {}

    if res.get("verdict") == "cancelled" or cancel_event.is_set():
        partial = str(inner.get("content") or "").strip()
        content = partial or f"Stopped @{bot.bot_id} ({acp_agent}) turn."
        return {
            "ok": False,
            "verdict": "cancelled",
            "agent_id": acp_agent,
            "content": content,
            "thoughts": str(inner.get("thoughts") or ""),
            "worktree": dict(wt_info),
        }

    if not res.get("ok"):
        err = str(res.get("error") or f"ACP agent @{acp_agent} failed.")
        return {
            "ok": False,
            "verdict": "error",
            "agent_id": acp_agent,
            "error": err,
            "code": str(res.get("code") or res.get("reason") or "acp_error"),
            "replay_blocked": bool(res.get("replay_blocked", False)),
            "content": f"ACP agent @{acp_agent} failed: {err}",
            "worktree": dict(wt_info),
        }

    answer = str(inner.get("content") or "").strip()
    return {
        "ok": True,
        "verdict": "complete",
        "agent_id": acp_agent,
        "content": answer,
        "thoughts": str(inner.get("thoughts") or ""),
        "worktree": dict(wt_info),
    }

"""Fail-closed automatic post-restart resumption for safe interrupted chat turns & subagent assignments."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

MAX_RESTART_RESUME_AGE_S = 1800.0
RESUME_REQUEST_PREFIX = "resume_restart:"
_NON_RESUMABLE_SLASH_PREFIXES = (
    "/reset",
    "/fresh",
    "/stop",
    "/clear",
    "/restart",
    "/compact",
    "/compress",
)


def _auto_resume_enabled() -> bool:
    raw = os.environ.get("JAEGER_AUTO_RESUME_ON_RESTART", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _is_estop_active(rt: Any) -> bool:
    gov = getattr(rt, "governor", None)
    if gov is None or not hasattr(gov, "snapshot"):
        return False
    try:
        return bool((gov.snapshot() or {}).get("estop_active"))
    except Exception:
        logger.debug("Governor snapshot unavailable during post-restart resume check", exc_info=True)
        return False


def _skip_reason(rt: Any, item: Mapping[str, Any], *, now: float, max_age_s: float) -> str | None:
    rid = str(item.get("request_id") or "").strip()
    sid = str(item.get("session_id") or "").strip()
    prompt = str(item.get("admitted_prompt") or "").strip()
    if not rid or not sid or not prompt:
        return "empty_request"
    if rid.startswith(RESUME_REQUEST_PREFIX):
        return "already_resumed_once"
    if item.get("outcome_unknown"):
        return "outcome_unknown"
    if item.get("acp_continuation"):
        return "acp_continuation_review_required"
    if sid.lower().startswith("sess_guest_"):
        return "guest_session"
    low_prompt = prompt.lower()
    if any(low_prompt == cmd or low_prompt.startswith(cmd + " ") for cmd in _NON_RESUMABLE_SLASH_PREFIXES):
        return "slash_command"
    updated_at = float(item.get("updated_at") or now)
    if max_age_s > 0 and (now - updated_at) > max_age_s:
        return "stale_interrupt"
    store = getattr(rt, "store", None)
    sess = store.get_session(sid) if store is not None and hasattr(store, "get_session") else None
    if not isinstance(sess, Mapping):
        return "session_missing"
    if str(sess.get("status") or "").lower() == "archived":
        return "session_archived"
    meta = sess.get("metadata") if isinstance(sess.get("metadata"), Mapping) else {}
    if meta.get("restricted") or meta.get("kind") == "guest":
        return "restricted_session"
    return None


def _build_resume_prompt(item: Mapping[str, Any]) -> str:
    prompt = str(item.get("admitted_prompt") or "").strip()
    if str(item.get("previous_status") or "") == "queued":
        return prompt
    receipts = item.get("tool_receipts") or ()
    tool_names = ", ".join(
        f"{r.get('tool', 'tool')} ({r.get('status', 'done')})"
        for r in receipts[-8:]
        if isinstance(r, Mapping)
    )
    tool_line = (
        f"Last completed tools before restart: {tool_names}."
        if tool_names
        else "No tool calls had completed before the restart."
    )
    return (
        "[Automatic Resume After Gateway Restart]\n"
        "The Gateway restarted while you were working on the request below.\n"
        f"Original request: {prompt[:3000]}\n"
        f"{tool_line}\n\n"
        "Resume right where you left off without waiting for the user to prompt you again: "
        "inspect the current workspace state if needed, avoid repeating work that already succeeded, "
        "complete the remaining steps, and report the verified result concisely."
    )


def _dispatch_resumes(rt: Any, plans: list[dict[str, Any]], *, kick_assignments: bool) -> None:
    if getattr(rt, "_closed", False) or _is_estop_active(rt):
        return
    coord = getattr(rt, "coordinator", None)
    if coord is None or getattr(coord, "_closed", False):
        return
    hub = getattr(rt, "hub", None)
    bus = getattr(rt, "global_bus", None)
    for plan in plans:
        if getattr(rt, "_closed", False) or _is_estop_active(rt):
            return
        sid = plan["session_id"]
        orig_rid = plan["request_id"]
        resume_rid = f"{RESUME_REQUEST_PREFIX}{orig_rid}"
        try:
            coord.submit(
                sid,
                plan["prompt"],
                request_id=resume_rid,
                multitask_strategy="enqueue",
                owner_schedule_proposal_allowed=False,
                owner_authenticated=False,
                system_wake=True,
            )
            payload = {
                "session_id": sid,
                "original_request_id": orig_rid,
                "resume_request_id": resume_rid,
                "previous_status": plan["previous_status"],
            }
            if hub is not None and hasattr(hub, "publish"):
                hub.publish(sid, "session.restart_resumed", payload)
            if bus is not None and hasattr(bus, "publish"):
                bus.publish("session.restart_resumed", payload)
        except Exception:
            logger.warning("Post-restart chat resume failed for %s (%s)", sid, orig_rid, exc_info=True)
    if kick_assignments and not getattr(rt, "_closed", False):
        dispatcher = getattr(rt, "board_dispatcher", None)
        if dispatcher is not None and hasattr(dispatcher, "poke"):
            try:
                dispatcher.poke()
            except Exception:
                logger.debug("Post-restart board_dispatcher poke skipped", exc_info=True)
        try:
            from .assignment_coordinator import check_back_and_assignments_tick

            if getattr(rt, "assignments", None) is not None and getattr(rt, "check_backs", None) is not None:
                check_back_and_assignments_tick(rt, {})
        except Exception:
            logger.debug("Post-restart assignment tick skipped", exc_info=True)


def schedule_post_restart_resumes(
    rt: Any,
    *,
    delay_s: float = 1.5,
    max_age_s: float = MAX_RESTART_RESUME_AGE_S,
) -> dict[str, Any]:
    """Schedule bounded automatic continuation for safe interrupted chat turns & boot-resumed assignments."""
    if not _auto_resume_enabled():
        return {"scheduled_chat_resumes": [], "skipped": [], "kick_assignments": False, "blocked_by": "disabled"}
    if _is_estop_active(rt):
        return {"scheduled_chat_resumes": [], "skipped": [], "kick_assignments": False, "blocked_by": "estop_active"}

    coord = getattr(rt, "coordinator", None)
    recovered = list(getattr(coord, "recovered_interrupted_runs", None) or ())
    boot_resume = getattr(rt, "_last_boot_auto_resume", None)
    kick_assignments = bool(isinstance(boot_resume, Mapping) and boot_resume.get("resumed"))

    now = time.time()
    plans: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for item in recovered:
        if not isinstance(item, Mapping):
            continue
        reason = _skip_reason(rt, item, now=now, max_age_s=max_age_s)
        if reason is not None:
            skipped.append({"request_id": str(item.get("request_id") or ""), "reason": reason})
            continue
        plans.append({
            "request_id": str(item["request_id"]),
            "session_id": str(item["session_id"]),
            "previous_status": str(item.get("previous_status") or "running"),
            "prompt": _build_resume_prompt(item),
        })

    if not plans and not kick_assignments:
        return {"scheduled_chat_resumes": [], "skipped": skipped, "kick_assignments": False}

    # Consume the recovered list so repeated calls cannot double-schedule.
    if coord is not None and hasattr(coord, "recovered_interrupted_runs"):
        coord.recovered_interrupted_runs = []

    wait_s = max(0.0, float(delay_s))
    if wait_s <= 0.0:
        _dispatch_resumes(rt, plans, kick_assignments=kick_assignments)
    else:
        timer = threading.Timer(wait_s, _dispatch_resumes, args=(rt, plans), kwargs={"kick_assignments": kick_assignments})
        timer.daemon = True
        timer.start()

    return {
        "scheduled_chat_resumes": [p["request_id"] for p in plans],
        "skipped": skipped,
        "kick_assignments": kick_assignments,
    }


__all__ = [
    "MAX_RESTART_RESUME_AGE_S",
    "RESUME_REQUEST_PREFIX",
    "schedule_post_restart_resumes",
]

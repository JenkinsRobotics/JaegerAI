"""Chat `/goal` command handling and post-turn execution receipt, telemetry, and reflection settlement."""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from collections.abc import Mapping
from typing import Any

from ..coordinator import OWNER_SCHEDULE_PROPOSAL_ALLOWED
from ..stream import SessionEventHub
from .turn_model_router import infer_model_provider, record_turn_telemetry

logger = logging.getLogger(__name__)


def chat_goal(rt: Any, session_id: str, prompt: str, images: list[str] | None) -> dict[str, Any] | None:
    """Handle inline `/goal <outcome>` commands in owner chat."""
    command = prompt.strip()
    if command.startswith("[In character: ") and "]\n\n" in command:
        command = command.split("]\n\n", 1)[1].strip()
    parts = command.split(maxsplit=1)
    if not parts or parts[0].lower() != "/goal":
        return None

    def reply(text: str, verdict: str = "complete") -> dict[str, Any]:
        return {"content": text, "verdict": verdict, "tool_calls": []}

    if not OWNER_SCHEDULE_PROPOSAL_ALLOWED.get():
        return reply("Creating a goal from chat requires owner access on the local Gateway.", "denied")
    if images or len(parts) == 1 or len(parts[1]) > 400:
        return reply("Use `/goal <outcome and how to verify it>` with up to 400 characters of text.")

    rows = rt.store.list_messages(session_id, latest=True, limit=1)
    source = rows[0] if rows and rows[0]["role"] == "user" and rows[0]["content"] == prompt else {}
    request_id = source.get("metadata", {}).get("request_id")
    if not request_id:
        return reply("The Gateway could not link the goal to a saved chat request. Please try again.", "failed")
    goal_id = f"goal_{uuid.uuid5(uuid.NAMESPACE_URL, f'{session_id}:{request_id}').hex}"
    goal = rt.learning.upsert_goal(
        goal_id=goal_id,
        domain="general",
        title=parts[1],
        checkpoint={"source": "chat", "session_id": session_id, "message_id": source["id"], "request_id": request_id},
    )
    return {
        **reply(
            f"Goal saved in **Work** (`{goal.goal_id}`). Open it there to see its status and return to this message."
        ),
        "goal": goal.to_dict(),
    }


def settle_turn_execution(
    rt: Any,
    *,
    session_id: str,
    generation: int,
    hub: SessionEventHub,
    prompt: str,
    effective_prompt: str,
    result: dict[str, Any],
    turn_model: Any,
    model_id: str,
    requested_model_id: str,
    task_route: str,
    turn_started_mono: float,
    owner_actions: bool,
    reflect: bool,
) -> dict[str, Any]:
    """Persist truthful turn execution receipts, telemetry, provider-refusal recovery, and reflection."""
    turn_elapsed_ms = int((time.monotonic() - turn_started_mono) * 1000)
    last_resp = getattr(turn_model, "last_responder", None)
    actual_base = last_resp or getattr(turn_model, "active_model", turn_model)
    responder_model_id = str(getattr(actual_base, "model_id", actual_base.name))
    served_model_raw = str(result.get("served_model") or "").strip()
    resp_provider = infer_model_provider(responder_model_id)
    if served_model_raw and ":" not in served_model_raw and resp_provider and resp_provider != "unknown":
        actual_model_id = (
            responder_model_id
            if responder_model_id.endswith(f":{served_model_raw}")
            else f"{resp_provider}:{served_model_raw}"
        )
    else:
        actual_model_id = served_model_raw or responder_model_id
    fallback_occurred = bool(
        responder_model_id
        and model_id
        and responder_model_id != model_id
        and not model_id.endswith(f":{responder_model_id}")
    )
    raw_attempts = getattr(turn_model, "last_attempts", None)
    if raw_attempts is None and hasattr(turn_model, "_inner"):
        raw_attempts = getattr(turn_model._inner, "last_attempts", None)  # noqa: SLF001
    failed_attempts = [
        {
            "model": str(getattr(att, "model_name", "")),
            "error_type": str(getattr(att, "error_type", "")),
            "error": str(getattr(att, "error", ""))[:200],
        }
        for att in (raw_attempts or ())
        if not getattr(att, "ok", True)
    ]
    exec_receipt = {
        "session_id": session_id,
        "requested_model": requested_model_id or model_id,
        "resolved_model": model_id,
        "actual_model": actual_model_id,
        "served_model": served_model_raw or None,
        "provider": infer_model_provider(actual_model_id),
        "provider_confirmed": bool(served_model_raw) or last_resp is not None,
        "fallback_occurred": fallback_occurred,
        "failed_attempts": failed_attempts,
        "task_route": str(task_route or "default"),
        "usage": dict(result.get("usage") or {}) if isinstance(result.get("usage"), Mapping) else {},
        "elapsed_ms": turn_elapsed_ms,
        "timestamp": time.time(),
    }
    exec_log = getattr(rt, "_last_turn_execution", None)
    if not isinstance(exec_log, dict):
        exec_log = {}
        rt._last_turn_execution = exec_log
    exec_log[session_id] = exec_receipt
    if hasattr(rt.store, "patch_session_metadata"):
        try:
            rt.store.patch_session_metadata(session_id, {"last_turn_execution": exec_receipt})
        except (OSError, sqlite3.Error, ValueError, TypeError):
            logger.debug("Could not persist last_turn_execution metadata for %s", session_id, exc_info=True)
    record_turn_telemetry(
        rt,
        model_id=actual_model_id,
        client=actual_base,
        prompt=effective_prompt,
        result=result,
        elapsed_ms=turn_elapsed_ms,
        session_id=session_id,
    )
    result["model_id"] = actual_model_id
    session_auto_comp = int((getattr(rt, "_last_auto_compactions", None) or {}).pop(session_id, 0))
    if session_auto_comp:
        result["context_compactions"] = int(result.get("context_compactions") or 0) + session_auto_comp
        if isinstance(result.get("usage"), dict):
            result["usage"]["context_compactions"] = result["context_compactions"]
    if task_route != "default":
        result["task_route"] = task_route
    recovered = (
        None
        if not owner_actions or result.get("verdict") != "complete"
        else rt.authorized_tasks.recover_from_provider_refusal(
            prompt,
            str(result.get("content") or ""),
            tool_calls_count=len(result.get("tool_calls") or ()),
            origin="owner",
        )
    )
    if recovered is not None:
        report = recovered.format_chat_report()
        hub.publish(session_id, "text.delta", {"delta": "\n\n" + report}, generation=generation)
        result["provider_reply"] = result.get("content")
        result["content"] = report
        result["authorized_task"] = recovered.to_dict()
        result["verdict"] = "complete" if recovered.status == "verified_success" else recovered.status
    rt.nudges.record_turn(
        session_id,
        tool_calls=len(result.get("tool_calls") or ()),
        verdict=str(result.get("verdict") or ""),
    )
    if reflect and rt.store.awake.chat_settings()["turn_reflection"] is True:
        rt.reflector.schedule_reflection(
            prompt=prompt,
            result=result,
            session_id=session_id,
            source="owner_turn",
        )
    rt.global_bus.publish(
        "chat.turn_completed",
        {"session_id": session_id, "verdict": str(result.get("verdict") or ""), "tool_calls": len(result.get("tool_calls") or ())},
    )
    return result


__all__ = ["chat_goal", "settle_turn_execution"]

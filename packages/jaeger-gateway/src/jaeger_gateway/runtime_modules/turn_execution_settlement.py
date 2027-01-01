"""Chat `/goal` command handling and post-turn execution receipt, telemetry, and reflection settlement."""

from __future__ import annotations

import logging
import os
import sqlite3
import time
import uuid
from collections.abc import Mapping
from dataclasses import is_dataclass, replace
from typing import Any

from ..coordinator import OWNER_SCHEDULE_PROPOSAL_ALLOWED
from ..stream import SessionEventHub
from .turn_model_router import infer_model_provider, record_turn_telemetry

logger = logging.getLogger(__name__)


def configured_remote_aliases(rt: Any) -> tuple[str, ...]:
    try:
        hosts_fn = getattr(getattr(rt, "remote_hosts", None), "list_public", None)
        if not callable(hosts_fn):
            return ()
        return tuple(
            str(h.get("alias") or "").strip()
            for h in hosts_fn()
            if isinstance(h, Mapping) and h.get("enabled", True) and str(h.get("alias") or "").strip()
        )
    except (AttributeError, TypeError, ValueError, RuntimeError):
        logger.debug("Could not read configured remote host aliases", exc_info=True)
        return ()


def proactive_initiative_enabled(rt: Any) -> bool:
    init_obj = getattr(rt, "initiative", None)
    if init_obj is None:
        return False
    if callable(getattr(init_obj, "is_enabled", None)):
        return bool(init_obj.is_enabled())
    if callable(getattr(init_obj, "get_config", None)):
        return bool((init_obj.get_config() or {}).get("enabled"))
    cfg = getattr(init_obj, "config", None)
    return bool(getattr(cfg, "enabled", False)) if cfg is not None else False


def turn_budget_profile(rt: Any) -> dict[str, int]:
    """Scale the bounded agent loop with the owner-selected reasoning effort."""
    effort = str(rt.routing.load().reasoning_effort or "medium").strip().lower()
    profiles = {
        "none": {"max_steps": 12, "extra_slices": 0, "max_tool_calls": 16, "max_read_stall": 6, "max_mutating_calls_per_step": 2},
        "minimal": {"max_steps": 16, "extra_slices": 0, "max_tool_calls": 24, "max_read_stall": 6, "max_mutating_calls_per_step": 2},
        "low": {"max_steps": 24, "extra_slices": 1, "max_tool_calls": 40, "max_read_stall": 8, "max_mutating_calls_per_step": 4},
        "medium": {"max_steps": 64, "extra_slices": 3, "max_tool_calls": 120, "max_read_stall": 20, "max_mutating_calls_per_step": 6},
        "high": {"max_steps": 80, "extra_slices": 4, "max_tool_calls": 180, "max_read_stall": 24, "max_mutating_calls_per_step": 8},
        "xhigh": {"max_steps": 96, "extra_slices": 4, "max_tool_calls": 240, "max_read_stall": 28, "max_mutating_calls_per_step": 8},
        "max": {"max_steps": 96, "extra_slices": 5, "max_tool_calls": 280, "max_read_stall": 32, "max_mutating_calls_per_step": 10},
        "ultra": {"max_steps": 96, "extra_slices": 5, "max_tool_calls": 280, "max_read_stall": 32, "max_mutating_calls_per_step": 10},
    }
    profile = dict(profiles.get(effort, profiles["medium"]))
    if os.environ.get("JAEGER_MAX_STEPS", "").strip():
        profile["max_steps"] = max(4, min(int(os.environ["JAEGER_MAX_STEPS"]), 200))
    if os.environ.get("JAEGER_MAX_TOOL_CALLS", "").strip():
        profile["max_tool_calls"] = max(4, min(int(os.environ["JAEGER_MAX_TOOL_CALLS"]), 400))
    return profile


def guard_fallback_legs(turn_model: Any, guard: Any) -> Any:
    """Governor-guard the fallback legs of a local-primary turn model."""
    wrapper = None
    target = turn_model
    if not is_dataclass(target):
        inner = getattr(target, "_inner", None)
        if inner is not None and is_dataclass(inner) and not isinstance(inner, type):
            wrapper, target = target, inner
    if not is_dataclass(target) or isinstance(target, type):
        return turn_model
    fields = set(getattr(target, "__dataclass_fields__", {}))
    updates: dict[str, Any] = {}
    if "fallbacks" in fields:
        updates["fallbacks"] = tuple(guard(fb) for fb in (getattr(target, "fallbacks", ()) or ()))
    if "overflow_fallbacks" in fields:
        updates["overflow_fallbacks"] = tuple(guard(fb) for fb in (getattr(target, "overflow_fallbacks", ()) or ()))
    if not updates:
        return turn_model
    guarded = replace(target, **updates)
    if wrapper is not None:
        wrapper._inner = guarded
        return turn_model
    return guarded


def persist_inline_goal(rt: Any, session_id: str, prompt: str, goal_text: str) -> dict[str, Any] | None:
    """Persist a `/goal` objective durably in `rt.learning` when available on an owner turn."""
    clean_goal = (goal_text or "").strip()
    if not clean_goal or len(clean_goal) > 400:
        return None
    if not (hasattr(rt, "learning") and hasattr(rt.learning, "upsert_goal")):
        return None
    if not OWNER_SCHEDULE_PROPOSAL_ALLOWED.get():
        return None
    rows = rt.store.list_messages(session_id, latest=True, limit=1) if hasattr(rt, "store") else []
    source = rows[0] if rows and rows[0]["role"] == "user" and rows[0]["content"] == prompt else {}
    request_id = source.get("metadata", {}).get("request_id") or f"goal_{uuid.uuid4().hex[:12]}"
    goal_id = f"goal_{uuid.uuid5(uuid.NAMESPACE_URL, f'{session_id}:{request_id}').hex}"
    goal = rt.learning.upsert_goal(
        goal_id=goal_id,
        domain="general",
        title=clean_goal,
        checkpoint={"source": "chat", "session_id": session_id, "message_id": source.get("id"), "request_id": request_id},
    )
    return goal.to_dict()


def chat_goal(rt: Any, session_id: str, prompt: str, images: list[str] | None) -> dict[str, Any] | None:
    """Handle `/goal` commands (leading or inline anywhere in prompt): persist goal AND launch `/goal` harness mode."""
    command = prompt.strip()
    if command.startswith("[In character: ") and "]\n\n" in command:
        command = command.split("]\n\n", 1)[1].strip()
    parts = command.split(maxsplit=1)
    if not parts or parts[0].lower() != "/goal":
        return None

    def reply(text: str, verdict: str = "complete") -> dict[str, Any]:
        return {"content": text, "verdict": verdict, "tool_calls": []}

    if len(parts) == 1 or parts[1].strip().lower() == "status":
        goals = rt.learning.list_goals() if hasattr(rt, "learning") and hasattr(rt.learning, "list_goals") else []
        if goals:
            lines = ["**Active persistent goals:**"]
            for g in goals[:10]:
                gid = getattr(g, "goal_id", "") or (g.get("goal_id", "") if isinstance(g, Mapping) else "")
                title = getattr(g, "title", "") or (g.get("title", "") if isinstance(g, Mapping) else str(g))
                lines.append(f"- `{gid}` — {title}")
            lines.append("\nUsage: `/goal <outcome and how to verify it>` to save a goal and drive execution.")
            return reply("\n".join(lines))
        return reply("Use `/goal <outcome and how to verify it>` with up to 400 characters of text.")
    if images or len(parts[1]) > 400:
        return reply("Use `/goal <outcome and how to verify it>` with up to 400 characters of text.")

    from .slash_commands import extract_inline_slash_commands

    parsed = extract_inline_slash_commands(command, rt=rt)
    goal_body = str((parsed or {}).get("goal_text") or parts[1]).strip()
    goal_dict = persist_inline_goal(rt, session_id, prompt, goal_body)
    goal_header = (
        f"[Slash workflow: /goal — saved in Work as `{goal_dict['goal_id']}`]"
        if goal_dict is not None
        else "[Slash workflow: /goal]"
    )
    if parsed is not None:
        directive = f"{goal_header}\n{parsed['directive']}"
        wf_meta = {k: v for k, v in parsed.items() if k != "directive"}
    else:
        directive = (
            f"{goal_header}\n"
            "You have an owner goal to drive to a verified final deliverable. Do NOT stop after acknowledging the goal.\n"
            "1. Break the goal into concrete steps with real acceptance criteria and verification commands.\n"
            "2. If it spans multiple phases/deliverables, submit a structured plan via `propose_work_plan` (targeting Tier-1 native Jaeger agents) "
            "or start executing step 1 immediately with your tools / Tier-1 native agents (`systems_principal`, `reliability_auditor`, "
            "`research_strategist`, `robotics_architect`, `creative_producer`).\n"
            "3. Require actual file edits and passing test output before marking any step complete.\n\n"
            f"Goal:\n{goal_body}"
        )
        wf_meta = {
            "workflow_command": "/goal",
            "workflows": ("/goal",),
            "goal_mode": True,
            "boost_budget": True,
            "promoted_tools": ("propose_work_plan", "delegate_task", "task_board_add", "list_specialist_bots"),
        }
    out: dict[str, Any] = {"delegate_prompt": directive, "workflow_meta": wf_meta}
    if goal_dict is not None:
        out["goal"] = goal_dict
    return out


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
        raw_attempts = getattr(turn_model._inner, "last_attempts", None)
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
    # This is the adapter setting, not a provider assertion about internal reasoning.
    adapter_effort = getattr(actual_base, "reasoning_effort", None)
    if isinstance(adapter_effort, str) and adapter_effort:
        exec_receipt["adapter_effort"] = adapter_effort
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
        attempted_model=failed_attempts[0]["model"] if failed_attempts else model_id,
        fallback=fallback_occurred,
        prompt=effective_prompt,
        result=result,
        elapsed_ms=turn_elapsed_ms,
        session_id=session_id,
    )
    result["model_id"] = actual_model_id
    result["model_receipt"] = {
        key: exec_receipt[key] for key in ("requested_model", "resolved_model", "served_model", "task_route", "fallback_occurred")
    }
    if "adapter_effort" in exec_receipt:
        result["model_receipt"]["adapter_effort"] = exec_receipt["adapter_effort"]
    if owner_actions and result.get("hinted_skills"):
        result["model_receipt"]["hinted_skills"] = result["hinted_skills"]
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

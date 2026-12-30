"""Unified conversational self-awareness, capability introspection, schema, diff & settings control.

Read-side runtime truth, capability introspection, route/setting explanation, and
revision comparisons live here (< 680 LOC); history persistence lives in
``settings_history_store.py`` and validated mutations/rollback live in
``settings_mutations.py``.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Mapping
from typing import Any

from jaeger_models import VALID_ROUTING_MODES, is_cloud_model_id
from jaeger_models.hybrid_routing import VALID_WORKER_POLICIES

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..routes_settings import OPTIONS as NEXUS_PREF_OPTIONS
from ..routes_settings import _preferences as nexus_preferences_io
from ..store import resolve_dispatch_session_id
from .model_catalog_service import _canonical_active_model_id, get_routing, models_info
from .settings_extended_domains import (
    ENV_OVERRIDES_MAP,
    EXTENDED_SCHEMA,
    compare_snapshots,
    detect_setting_source,
    inspect_capabilities_truth,
    read_extended_snapshot,
)
from .settings_history_store import SettingsHistoryStore, record_ui_settings_revision
from .settings_mutations import (
    ROUTING_EDITABLE_KEYS,
    VALID_REASONING_EFFORTS,
    apply_settings_change,
    history_store_for_runtime,
    rollback_settings,
)
from .turn_model_router import base_model, efficiency_report, infer_model_provider

logger = logging.getLogger(__name__)

_LOCAL_PREFIXES: tuple[str, ...] = (
    "omlx:",
    "ollama:",
    "local:",
    "gguf:",
    "mlx:",
)


def _check_owner_read_authority(session_id: str | None = None) -> dict[str, Any] | None:
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    if run_ctx.get("owner_local") is False and run_ctx.get("owner_authenticated") is not True:
        return {
            "ok": False,
            "status_code": 403,
            "error": "Settings inspection requires authenticated owner authority.",
        }
    ctx_sid = str(run_ctx.get("session_id") or "").strip()
    if ctx_sid and session_id and str(session_id).strip() != ctx_sid:
        return {
            "ok": False,
            "status_code": 403,
            "error": f"Cross-session settings inspection ({session_id!r}) is blocked during active turn {ctx_sid!r}.",
        }
    return None


def _infer_auth_and_billing(model_id: str) -> tuple[str, str, str]:
    """Return ``(execution_locality, auth_method, billing_route)`` without ever touching secrets."""
    raw = str(model_id or "").strip()
    low = raw.lower()
    if not low or low == "unconfigured":
        return "unknown", "unconfigured", "unknown"
    if low.startswith(_LOCAL_PREFIXES) or not is_cloud_model_id(raw):
        return "local", "local_loopback", "local_free"
    if low.startswith(("chatgpt:", "xai-oauth:")):
        return "cloud", "oauth_subscription", "included_subscription"
    if low.startswith((
        "codex:", "grok:", "claude:", "gemini-cli:", "agy:", "agy-gemini:",
        "agy-claude:", "agy-acp:", "google-ai-ultra:",
    )):
        return "cloud", "cli_subscription", "included_subscription"
    if low.startswith(("openai:", "anthropic:", "gemini:", "openrouter:", "xai:", "deepseek:")):
        return "cloud", "api_key_or_cloud_provider", "metered_api"
    return "cloud", "cloud_provider", "unknown"


def _resolve_session_id(rt: Any, session_id: str | None = None) -> str:
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    ctx_sid = str(run_ctx.get("session_id") or "").strip()
    if ctx_sid:
        return ctx_sid
    if session_id and str(session_id).strip():
        return str(session_id).strip()
    return resolve_dispatch_session_id(rt)


def _read_session_metadata(rt: Any, session_id: str) -> dict[str, Any]:
    try:
        sess = rt.store.get_session(session_id) if hasattr(rt.store, "get_session") else None
        if isinstance(sess, Mapping) and isinstance(sess.get("metadata"), Mapping):
            return dict(sess["metadata"])
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        logger.debug("Session metadata lookup skipped for %s", session_id, exc_info=True)
    return {}


def _read_session_model(rt: Any, session_id: str) -> str:
    return str(_read_session_metadata(rt, session_id).get("model") or "").strip()


def _safe_preferences(rt: Any) -> dict[str, Any]:
    try:
        return nexus_preferences_io(rt.store, {})
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        logger.debug("Nexus preferences lookup fell back to defaults", exc_info=True)
        return {
            tab: {key: choices[0] for key, choices in fields.items()}
            for tab, fields in NEXUS_PREF_OPTIONS.items()
        }


def _capture_snapshot(rt: Any, *, session_id: str | None = None) -> dict[str, Any]:
    sid = _resolve_session_id(rt, session_id)
    routing_dict = rt.routing.load().to_dict()
    return {
        "session_id": sid,
        "session_model": _read_session_model(rt, sid),
        "routing": routing_dict,
        "preferences": _safe_preferences(rt),
        "extended": read_extended_snapshot(rt, sid),
    }


def configurable_settings_schema() -> dict[str, Any]:
    """Return machine-readable catalog of every editable setting across all 30 categories."""
    pref_schema = {
        f"{tab}.{key}": {
            "category": "accessibility" if (tab == "appearance" and key == "reduced_motion") else tab,
            "scope": "global",
            "allowed_values": list(choices),
            "default": choices[0],
            "restart_required": False,
            "sensitive": False,
            "description": f"UI preference for {tab}.{key}.",
        }
        for tab, fields in NEXUS_PREF_OPTIONS.items()
        for key, choices in fields.items()
    }
    return {
        "model": {
            "category": "models", "scope": "global", "type": "string",
            "restart_required": False, "sensitive": False,
            "description": "Persistent global default primary model ID (pins and rebuilds live model immediately).",
        },
        "session_model": {
            "category": "models", "scope": "session", "type": "string",
            "restart_required": False, "sensitive": False,
            "description": "Model override for the current conversation only (empty string '' restores following global default).",
        },
        "reasoning_effort": {
            "category": "reasoning", "scope": "global", "allowed_values": list(VALID_REASONING_EFFORTS),
            "default": "medium", "restart_required": False, "sensitive": False,
            "description": "Reasoning deliberation level applied to turns.",
        },
        "worker_policy": {
            "category": "routing", "scope": "global", "allowed_values": list(VALID_WORKER_POLICIES),
            "restart_required": False, "sensitive": True,
            "description": "Allowed execution locations and fallback order for workers.",
        },
        "allow_cross_provider": {
            "category": "routing", "scope": "global", "type": "boolean", "default": False,
            "restart_required": False, "sensitive": True,
            "description": "Allow worker failover between configured cloud providers.",
        },
        "routing_mode": {
            "category": "routing", "scope": "global", "allowed_values": list(VALID_ROUTING_MODES),
            "default": "primary_fallback", "restart_required": False, "sensitive": False,
            "description": "Model routing strategy ('primary_fallback' or 'jev').",
        },
        "primary": {"category": "models", "scope": "global", "type": "string", "restart_required": False, "sensitive": False, "description": "Configured primary model ID."},
        "primary_pinned": {"category": "routing", "scope": "global", "type": "boolean", "default": True, "restart_required": False, "sensitive": False, "description": "Pin primary model so automatic routing does not override it."},
        "fallback": {"category": "fallbacks", "scope": "global", "type": "string", "default": "", "restart_required": False, "sensitive": False, "description": "Configured fallback model ID when primary is unavailable."},
        "coding_model": {"category": "models", "scope": "global", "type": "string", "default": "", "restart_required": False, "sensitive": False, "description": "Preferred model for coding workloads."},
        "research_model": {"category": "models", "scope": "global", "type": "string", "default": "", "restart_required": False, "sensitive": False, "description": "Preferred model for deep research workloads."},
        "background": {"category": "automation", "scope": "global", "type": "string", "default": "", "restart_required": False, "sensitive": False, "description": "Model used for background/autonomous jobs."},
        "vision": {"category": "hardware", "scope": "global", "type": "string", "default": "", "restart_required": False, "sensitive": False, "description": "Vision model used for image and camera analysis."},
        "jev_local_model": {"category": "routing", "scope": "global", "type": "string", "default": "", "restart_required": False, "sensitive": False, "description": "Local model leg used by JEV router."},
        "jev_cloud_model": {"category": "routing", "scope": "global", "type": "string", "default": "", "restart_required": False, "sensitive": False, "description": "Cloud model leg used by JEV router."},
        "jev_decider_model": {"category": "routing", "scope": "global", "type": "string", "default": "", "restart_required": False, "sensitive": False, "description": "Classifier/decider model used by JEV router."},
        "jev_min_confidence": {"category": "routing", "scope": "global", "type": "number", "range": [0.0, 1.0], "default": 0.5, "restart_required": False, "sensitive": False, "description": "Minimum confidence threshold for JEV local/cloud routing."},
        "jev_sensitive_local_only": {"category": "privacy", "scope": "global", "type": "boolean", "default": True, "restart_required": False, "sensitive_when": False, "description": "Keep private/sensitive tasks strictly on local models (disabling requires owner confirmation)."},
        "overnight_local_first": {"category": "resource_limits", "scope": "global", "type": "boolean", "default": True, "restart_required": False, "sensitive": False, "description": "Prefer local models during quiet hours."},
        "quiet_start_hour": {"category": "automation", "scope": "global", "type": "integer", "range": [0, 23], "default": 22, "restart_required": False, "sensitive": False, "description": "Start hour (0-23) for quiet hours."},
        "quiet_end_hour": {"category": "automation", "scope": "global", "type": "integer", "range": [0, 23], "default": 6, "restart_required": False, "sensitive": False, "description": "End hour (0-23) for quiet hours."},
        "daily_cloud_budget_usd": {"category": "budgets", "scope": "global", "type": "number", "default": 5.0, "restart_required": False, "sensitive_when": "increased", "description": "Daily cloud spend cap in USD (increasing requires owner confirmation)."},
        "autonomous_cloud_budget_usd": {"category": "budgets", "scope": "global", "type": "number", "default": 1.5, "restart_required": False, "sensitive_when": "increased", "description": "Daily cloud spend cap for autonomous jobs in USD (increasing requires owner confirmation)."},
        "ram_pressure_cloud_threshold_pct": {"category": "resource_limits", "scope": "global", "type": "number", "range": [50.0, 98.0], "default": 82.0, "restart_required": False, "sensitive": False, "description": "RAM usage percentage above which local heavy models yield to cloud."},
        "provider_error_circuit_threshold": {"category": "fallbacks", "scope": "global", "type": "integer", "range": [1, 20], "default": 3, "restart_required": False, "sensitive": False, "description": "Consecutive provider error count before tripping fallback circuit breaker."},
        **pref_schema,
        **EXTENDED_SCHEMA,
    }


def _estimate_session_context(rt: Any, session_id: str, model_id: str) -> dict[str, Any]:
    """Estimate current session context window, consumption, and remaining tokens accurately."""
    context_window = int(os.environ.get("JAEGER_AUTO_COMPACT_TOKENS") or "128000")
    try:
        base = base_model(rt)
        cw = getattr(base, "context_window", None) or getattr(base, "max_context_tokens", None)
        if not (isinstance(cw, int) and cw > 0) and hasattr(base, "profile"):
            prof = base.profile(model_id)
            cw = getattr(prof, "context_window", None)
        if isinstance(cw, int) and cw > 0:
            context_window = cw
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("Context window probe fell back to default", exc_info=True)
    msg_tokens = 0
    msg_count = 0
    try:
        if hasattr(rt.store, "list_messages"):
            rows = rt.store.list_messages(session_id, latest=True, limit=64) or []
            msg_count = len(rows)
            msg_tokens = sum(len(str(r.get("content") or "")) for r in rows if isinstance(r, Mapping)) // 4
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        logger.debug("Message token estimation skipped for %s", session_id, exc_info=True)
    overhead_tokens = 2200 if msg_count > 0 else 0
    est_used = msg_tokens + overhead_tokens
    remaining = max(0, context_window - est_used)
    return {
        "session_id": session_id,
        "model_id": model_id,
        "context_window_tokens": context_window,
        "estimated_used_tokens": est_used,
        "estimated_message_tokens": msg_tokens,
        "estimated_system_and_tools_tokens": overhead_tokens,
        "estimated_remaining_tokens": remaining,
        "messages_inspected": msg_count,
    }


def _resolve_identity_and_personality(
    rt: Any, session_meta: Mapping[str, Any], run_ctx: Mapping[str, Any]
) -> tuple[str, str, str]:
    """Return ``(active_agent_identity, active_agent_name, active_personality)`` from live stores."""
    agent_slug = str(
        run_ctx.get("agent_id")
        or run_ctx.get("bot_id")
        or session_meta.get("agent_id")
        or session_meta.get("bot_id")
        or ""
    ).strip().lower()
    ai_name = "Jaeger"
    personality = "default"
    active_char_id = str(session_meta.get("character_id") or "").strip()
    try:
        ident_store = getattr(rt, "identity", None)
        if ident_store is not None and hasattr(ident_store, "get"):
            prof = ident_store.get()
            if getattr(prof, "ai_name", ""):
                ai_name = str(prof.ai_name)
            if not active_char_id and getattr(prof, "active_character_id", ""):
                active_char_id = str(prof.active_character_id)
            if getattr(prof, "personality", ""):
                personality = str(prof.personality)
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("Identity profile lookup skipped", exc_info=True)

    try:
        chars = getattr(rt, "characters", None)
        if chars is not None:
            if hasattr(chars, "active_character"):
                ac = chars.active_character()
                if ac is not None:
                    personality = str(getattr(ac, "name", None) or getattr(ac, "character_id", personality))
            elif active_char_id and active_char_id != "default" and hasattr(chars, "get"):
                card = chars.get(active_char_id)
                if card is not None:
                    personality = str(getattr(card, "name", None) or getattr(card, "character_id", active_char_id))
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("Character overlay lookup skipped", exc_info=True)

    identity_slug = agent_slug if (agent_slug and agent_slug != "default") else ai_name.strip().lower() or "jaeger"
    return identity_slug, ai_name, personality


def _running_now_state(rt: Any, *, session_id: str | None = None) -> dict[str, Any]:
    sid = _resolve_session_id(rt, session_id)
    sess_meta = _read_session_metadata(rt, sid)
    routing_state = get_routing(rt)
    routing_cfg = routing_state.get("routing") or {}
    saved_primary = str(routing_cfg.get("primary") or "").strip()
    saved_fallback = str(routing_cfg.get("fallback") or "").strip()
    session_override = str(sess_meta.get("model") or "").strip()

    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    turn_info = run_ctx.get("active_model_info") if isinstance(run_ctx.get("active_model_info"), Mapping) else None
    if turn_info and turn_info.get("model_id"):
        resolved_model = str(turn_info["model_id"])
        requested_model = str(turn_info.get("requested_model") or resolved_model)
        live_provider = str(turn_info.get("provider") or infer_model_provider(resolved_model))
        live_route = str(turn_info.get("route") or "default")
        observed_mid_turn = str(turn_info.get("served_model") or "").strip() or None
    else:
        base = base_model(rt)
        resolved_model = (
            session_override
            or _canonical_active_model_id(rt)
            or str(getattr(base, "model_id", getattr(base, "name", "")))
        )
        requested_model = session_override or saved_primary or resolved_model
        live_provider = infer_model_provider(resolved_model)
        live_route = "session_override" if session_override else "default"
        observed_mid_turn = None

    exec_log = getattr(rt, "_last_turn_execution", None)
    prev_exec = exec_log.get(sid) if isinstance(exec_log, Mapping) else None
    if not isinstance(prev_exec, Mapping):
        persisted_exec = sess_meta.get("last_turn_execution")
        if isinstance(persisted_exec, Mapping):
            prev_exec = persisted_exec

    locality, auth_method, billing_route = _infer_auth_and_billing(resolved_model)
    next_turn_model = session_override or saved_primary or resolved_model
    differs = bool(
        saved_primary
        and resolved_model
        and saved_primary != resolved_model
        and not saved_primary.endswith(f":{resolved_model}")
    )
    agent_identity, agent_display_name, active_personality = _resolve_identity_and_personality(rt, sess_meta, run_ctx)

    running_tasks: list[dict[str, Any]] = []
    try:
        subs = getattr(rt, "subagents", None)
        if subs is not None and hasattr(subs, "list_agents"):
            for a in subs.list_agents(include_completed=False, limit=10) or []:
                if isinstance(a, Mapping) and a.get("status") == "running":
                    running_tasks.append({
                        "kind": "subagent",
                        "agent_id": str(a.get("agent_id") or ""),
                        "title": str(a.get("title") or a.get("task") or a.get("role") or "worker")[:100],
                    })
    except (OSError, ValueError, TypeError, AttributeError):
        logger.debug("Subagent list lookup skipped in _running_now_state", exc_info=True)

    estop_active = False
    try:
        gov = getattr(rt, "governor", None)
        if gov is not None and hasattr(gov, "snapshot"):
            estop_active = bool((gov.snapshot() or {}).get("estop_active"))
    except (OSError, ValueError, TypeError, AttributeError):
        logger.debug("Governor snapshot lookup skipped in _running_now_state", exc_info=True)

    return {
        "application_name": "Jaeger AI",
        "active_agent_identity": agent_identity,
        "active_agent_name": agent_display_name,
        "active_personality": active_personality,
        "version": getattr(rt, "_boot_app_version", "") or "",
        "git_commit": (getattr(rt, "_boot_git_commit", "") or "")[:12],
        "instance_pid": os.getpid(),
        "profile": "core" if getattr(rt, "portable_core", False) else "full",
        "session_id": sid,
        "active_model_id": resolved_model,
        "active_provider": live_provider,
        "active_route": live_route,
        "configured_default_model": saved_primary,
        "session_override_model": session_override or None,
        "requested_model": requested_model,
        "resolved_model": resolved_model,
        "actual_execution_model": observed_mid_turn,
        "execution_model_confirmed": observed_mid_turn is not None,
        "configured_fallback_model": saved_fallback or None,
        "previous_turn_model": str(prev_exec["actual_model"]) if isinstance(prev_exec, Mapping) and prev_exec.get("actual_model") else None,
        "previous_turn_served_model": str(prev_exec["served_model"]) if isinstance(prev_exec, Mapping) and prev_exec.get("served_model") else None,
        "previous_turn_responder_observed": bool(isinstance(prev_exec, Mapping) and prev_exec.get("provider_confirmed")),
        "previous_turn_fallback_occurred": bool(isinstance(prev_exec, Mapping) and prev_exec.get("fallback_occurred")),
        "previous_turn_failed_attempts": list(prev_exec.get("failed_attempts") or []) if isinstance(prev_exec, Mapping) else [],
        "next_turn_model": next_turn_model,
        "saved_primary_model": saved_primary,
        "differs_from_saved_primary": differs,
        "execution_locality": locality,
        "auth_method": auth_method,
        "billing_route": billing_route,
        "reasoning_effort": str(routing_cfg.get("reasoning_effort") or "medium"),
        "context": _estimate_session_context(rt, sid, resolved_model),
        "jev_active": bool(routing_state.get("jev_active")),
        "last_jev_decision": routing_state.get("last_jev_decision"),
        "last_governance": routing_state.get("last_governance"),
        "autonomy_mode": getattr(getattr(rt, "_autonomy_mode", None), "value", "unknown"),
        "elevated": bool(getattr(rt, "_elevated_mode", False)),
        "sandbox": getattr(getattr(rt, "sandbox", None), "name", "unknown"),
        "estop_active": estop_active,
        "running_background_tasks": running_tasks,
    }


def detect_config_conflicts(rt: Any) -> list[dict[str, str]]:
    """Detect real configuration conflicts in current routing/privacy/budget settings."""
    cfg = rt.routing.load()
    conflicts: list[dict[str, str]] = []
    if cfg.primary and cfg.fallback and cfg.primary == cfg.fallback:
        conflicts.append({
            "severity": "warning",
            "keys": "primary,fallback",
            "message": f"Fallback model `{cfg.fallback}` is identical to primary `{cfg.primary}` (no failover redundancy).",
        })
    if cfg.routing_mode == "jev" and (not cfg.jev_local_model or not cfg.jev_cloud_model):
        conflicts.append({
            "severity": "error",
            "keys": "routing_mode,jev_local_model,jev_cloud_model",
            "message": "JEV routing mode is active but either `jev_local_model` or `jev_cloud_model` is unset.",
        })
    if cfg.jev_sensitive_local_only and is_cloud_model_id(cfg.primary) and not cfg.jev_local_model and not (cfg.fallback and not is_cloud_model_id(cfg.fallback)):
        conflicts.append({
            "severity": "warning",
            "keys": "jev_sensitive_local_only,primary,jev_local_model",
            "message": "Private/sensitive local-only policy is enabled, but primary is cloud and no local model leg is configured.",
        })
    if cfg.autonomous_cloud_budget_usd > cfg.daily_cloud_budget_usd:
        conflicts.append({
            "severity": "warning",
            "keys": "autonomous_cloud_budget_usd,daily_cloud_budget_usd",
            "message": f"Autonomous cloud budget (${cfg.autonomous_cloud_budget_usd}) exceeds total daily cloud budget (${cfg.daily_cloud_budget_usd}).",
        })
    return conflicts


def inspect_capabilities(rt: Any, *, session_id: str | None = None) -> dict[str, Any]:
    """Phase 3 tool, skill, memory, MCP & integration awareness."""
    if denied := _check_owner_read_authority(session_id):
        return denied
    sid = _resolve_session_id(rt, session_id)
    running = _running_now_state(rt, session_id=sid)
    return inspect_capabilities_truth(rt, running, session_id=sid)


def explain_active_route(rt: Any, *, session_id: str | None = None) -> dict[str, Any]:
    """Explain why Jaeger is currently using this model/provider instead of another option."""
    if denied := _check_owner_read_authority(session_id):
        return denied
    running = _running_now_state(rt, session_id=session_id)
    cfg = rt.routing.load()
    reasons: list[str] = []
    if running["active_route"] == "client":
        reasons.append("The client/UI explicitly selected a per-turn model override for this message.")
    elif running["active_route"] == "privacy_local_only":
        reasons.append("Strict local-only privacy protection routed this turn to an on-device model.")
    elif running["active_route"] == "session_override" or running["session_override_model"]:
        reasons.append(
            f"This conversation has a session-level model override (`{running['session_override_model']}`), "
            f"superseding the global default (`{running['configured_default_model']}`)."
        )
    if cfg.primary_pinned and cfg.primary:
        reasons.append(f"Global primary model is pinned to `{cfg.primary}` (routing_mode={cfg.routing_mode}).")
    else:
        reasons.append(f"Routing mode is `{cfg.routing_mode}` with primary `{cfg.primary or running['active_model_id']}`.")
    reasons.append(
        f"Execution locality is `{running['execution_locality']}` via `{running['auth_method']}` "
        f"(billing route: `{running['billing_route']}`)."
    )
    if cfg.jev_sensitive_local_only:
        reasons.append("Private/sensitive tasks are restricted to local models (`jev_sensitive_local_only=true`).")
    if cfg.overnight_local_first:
        reasons.append(f"Overnight local-first is enabled ({cfg.quiet_start_hour:02d}:00–{cfg.quiet_end_hour:02d}:00).")
    if running["differs_from_saved_primary"]:
        reasons.append(
            f"Active turn model (`{running['active_model_id']}`) differs from saved global primary "
            f"(`{running['saved_primary_model']}`)."
        )
    if running["previous_turn_fallback_occurred"]:
        fail_summary = "; ".join(
            f"{a['model']}: {a['error_type']}" for a in running.get("previous_turn_failed_attempts") or ()
        )
        suffix = f" due to [{fail_summary}]" if fail_summary else ""
        reasons.append(
            f"A fallback occurred on the previous turn (executed `{running['previous_turn_model']}`{suffix})."
        )
    if not running["execution_model_confirmed"]:
        reasons.append(
            "Note: the upstream provider has not yet confirmed the serving model ID for the current turn; "
            "the resolved model reflects Jaeger's routed client target."
        )
    if running["last_governance"]:
        reasons.append(f"Last resource governance decision: {running['last_governance']}.")
    if running["last_jev_decision"]:
        reasons.append(f"Last JEV decider verdict: {running['last_jev_decision']}.")

    eff = None
    try:
        eff = efficiency_report(rt)
    except (OSError, RuntimeError, ValueError, AttributeError):
        logger.debug("Efficiency report unavailable during explain_active_route", exc_info=True)

    return {
        "ok": True,
        "running_now": running,
        "reasons": reasons,
        "conflicts": detect_config_conflicts(rt),
        "efficiency": eff,
    }


def explain_setting(rt: Any, key: str, *, session_id: str | None = None) -> dict[str, Any]:
    """Explain one setting (meaning, current/effective value, source, allowed values, scope, sensitivity)."""
    if denied := _check_owner_read_authority(session_id):
        return denied
    clean_key = str(key or "").strip()
    schema = configurable_settings_schema()
    if clean_key not in schema:
        return {
            "ok": False,
            "error": f"Unknown setting {clean_key!r}. Call jaeger_settings_inspect(section='schema') for all valid keys.",
        }
    snap = _capture_snapshot(rt, session_id=session_id)
    running = _running_now_state(rt, session_id=session_id)
    spec = schema[clean_key]
    if clean_key == "model":
        current_val = snap["routing"].get("primary")
        effective_val = running["active_model_id"]
    elif clean_key == "session_model":
        current_val = snap["session_model"] or None
        effective_val = running["session_override_model"] or running["configured_default_model"]
    elif clean_key in ROUTING_EDITABLE_KEYS:
        current_val = snap["routing"].get(clean_key)
        effective_val = current_val
    elif clean_key in EXTENDED_SCHEMA:
        current_val = snap["extended"].get(clean_key)
        effective_val = current_val
    else:
        tab, field_name = clean_key.split(".", 1)
        current_val = (snap["preferences"].get(tab) or {}).get(field_name)
        effective_val = current_val
    src_info = detect_setting_source(
        clean_key,
        saved_value=current_val,
        default_value=spec.get("default"),
        session_override_active=bool(running["session_override_model"]),
    )
    return {
        "ok": True,
        "key": clean_key,
        "schema": spec,
        "saved_value": current_val,
        "effective_value": effective_val,
        "source": src_info["source"],
        "source_details": src_info,
    }


def diff_saved_vs_running(rt: Any, *, session_id: str | None = None) -> dict[str, Any]:
    """Return explicit differences between saved configuration, env overrides, and currently running state."""
    if denied := _check_owner_read_authority(session_id):
        return denied
    sid = _resolve_session_id(rt, session_id)
    running = _running_now_state(rt, session_id=sid)
    snap = _capture_snapshot(rt, session_id=sid)
    schema = configurable_settings_schema()
    diffs: list[dict[str, Any]] = []
    if running["differs_from_saved_primary"]:
        diffs.append({
            "field": "model",
            "saved": running["saved_primary_model"],
            "running": running["active_model_id"],
            "reason": f"active route is {running['active_route']}",
        })
    if running["session_override_model"]:
        diffs.append({
            "field": "session_model",
            "saved": running["configured_default_model"],
            "running": running["session_override_model"],
            "reason": f"session {running['session_id']} overrides global default",
        })
    saved_portable = bool(snap["extended"].get("developer.portable_core", False))
    running_portable = bool(getattr(rt, "portable_core", False))
    if saved_portable != running_portable:
        diffs.append({
            "field": "developer.portable_core",
            "saved": saved_portable,
            "running": running_portable,
            "reason": "pending Gateway restart",
        })
    auth_obj = getattr(rt, "auth", None)
    if auth_obj is not None and hasattr(auth_obj, "allow_private_network_unauthenticated"):
        saved_lan = bool(snap["extended"].get("remote_access.lan_read_only", False))
        running_lan = bool(auth_obj.allow_private_network_unauthenticated)
        if saved_lan != running_lan:
            diffs.append({
                "field": "remote_access.lan_read_only",
                "saved": saved_lan,
                "running": running_lan,
                "reason": "pending Gateway restart",
            })
    for setting_key, env_name in sorted(ENV_OVERRIDES_MAP.items()):
        env_val = os.environ.get(env_name, "").strip()
        if env_val:
            diffs.append({
                "field": setting_key,
                "saved": snap["routing"].get(setting_key, snap["extended"].get(setting_key)),
                "running": env_val,
                "reason": f"overridden by environment variable {env_name}",
            })
    restart_keys = sorted(k for k, spec in schema.items() if spec.get("restart_required"))
    return {
        "ok": True,
        "in_sync": len(diffs) == 0,
        "differences": diffs,
        "conflicts": detect_config_conflicts(rt),
        "restart_required_settings": restart_keys,
    }


def compare_settings_revisions(
    rt: Any,
    *,
    revision_spec: str = "",
    session_id: str | None = None,
) -> dict[str, Any]:
    """Compare two revision IDs ('revA..revB') or compare one revision against current state."""
    if denied := _check_owner_read_authority(session_id):
        return denied
    hist = history_store_for_runtime(rt)
    spec = str(revision_spec or "").strip()
    if ".." in spec:
        left_id, right_id = [p.strip() for p in spec.split("..", 1)]
        rev_left = hist.get_revision(left_id)
        rev_right = hist.get_revision(right_id)
        if rev_left is None or rev_right is None:
            return {"ok": False, "error": f"Could not find both revisions in {spec!r}."}
        return {
            "ok": True,
            "left_revision": rev_left["revision_id"],
            "right_revision": rev_right["revision_id"],
            "changes": compare_snapshots(rev_left["after"], rev_right["after"]),
        }
    rev = hist.get_revision(spec or None)
    if rev is None:
        return {"ok": False, "error": "No matching settings revision found to compare."}
    current = _capture_snapshot(rt, session_id=session_id)
    return {
        "ok": True,
        "revision_id": rev["revision_id"],
        "revision_changes": compare_snapshots(rev["before"], rev["after"]),
        "drift_since_revision": compare_snapshots(rev["after"], current),
    }


def inspect_settings(
    rt: Any,
    *,
    section: str = "all",
    key: str | None = None,
    session_id: str | None = None,
    history_limit: int = 10,
) -> dict[str, Any]:
    """Read-only self-awareness, capability & settings discovery (never exposes secrets/credentials)."""
    if denied := _check_owner_read_authority(session_id):
        return denied
    sec = str(section or "all").strip().lower()
    if sec == "explain_route":
        return explain_active_route(rt, session_id=session_id)
    if sec == "explain_setting":
        return explain_setting(rt, key or "", session_id=session_id)
    if sec == "capabilities":
        return inspect_capabilities(rt, session_id=session_id)
    if sec == "diff":
        return diff_saved_vs_running(rt, session_id=session_id)
    if sec == "compare":
        return compare_settings_revisions(rt, revision_spec=key or "", session_id=session_id)

    running = _running_now_state(rt, session_id=session_id)
    saved = _capture_snapshot(rt, session_id=session_id)
    schema = configurable_settings_schema()
    out: dict[str, Any] = {
        "ok": True,
        "section": sec,
        "running_now": running,
        "conflicts": detect_config_conflicts(rt),
    }
    if sec in ("all", "summary", "routing"):
        out["saved_routing"] = saved["routing"]
        out["session_model"] = saved["session_model"] or None
    if sec in ("all", "summary", "preferences"):
        out["saved_preferences"] = saved["preferences"]
        out["saved_extended"] = saved["extended"]
    if sec in ("all", "schema"):
        out["configurable_schema"] = schema
        out["categories"] = sorted({str(v.get("category") or "general") for v in schema.values()})
    if sec in ("all", "models"):
        try:
            catalog = models_info(rt)
            out["available_models"] = [
                {
                    "id": str(m.get("id") or ""),
                    "name": str(m.get("label") or m.get("name") or m.get("id") or ""),
                    "provider": str(m.get("provider") or ""),
                }
                for m in (catalog.get("models") or [])
                if isinstance(m, Mapping) and m.get("id")
            ][:60]
        except (OSError, RuntimeError, ValueError, AttributeError):
            logger.debug("Model catalog listing skipped in inspect_settings", exc_info=True)
            out["available_models"] = []
    if sec in ("all", "history"):
        out["history"] = history_store_for_runtime(rt).list_revisions(limit=history_limit)
    return out


__all__ = [
    "ROUTING_EDITABLE_KEYS",
    "VALID_REASONING_EFFORTS",
    "SettingsHistoryStore",
    "apply_settings_change",
    "compare_settings_revisions",
    "configurable_settings_schema",
    "detect_config_conflicts",
    "diff_saved_vs_running",
    "explain_active_route",
    "explain_setting",
    "inspect_capabilities",
    "inspect_settings",
    "record_ui_settings_revision",
    "rollback_settings",
]

"""Settings validation, human-approval gating, verified mutation, rollback, and live UI sync."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import sqlite3
import time
from collections.abc import Mapping
from typing import Any

from jaeger_contracts import ActionProposal, AutonomyMode, DecisionKind, PolicyVerdict
from jaeger_models import VALID_ROUTING_MODES
from jaeger_models.hybrid_routing import VALID_WORKER_POLICIES

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..routes_settings import OPTIONS as NEXUS_PREF_OPTIONS
from ..routes_settings import _preferences as nexus_preferences_io
from .model_catalog_service import select_model, update_routing
from .settings_extended_domains import (
    EXTENDED_SCHEMA,
    apply_extended_patch,
    detect_extended_sensitive_changes,
    validate_extended_value,
)
from .settings_history_store import SettingsHistoryStore, publish_hub_settings_sync

logger = logging.getLogger(__name__)

VALID_REASONING_EFFORTS: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "ultra",
)

ROUTING_EDITABLE_KEYS: frozenset[str] = frozenset(
    {
        "primary",
        "primary_pinned",
        "worker_policy",
        "allow_cross_provider",
        "reasoning_effort",
        "fallback",
        "coding_model",
        "research_model",
        "background",
        "vision",
        "routing_mode",
        "jev_decider_model",
        "jev_local_model",
        "jev_cloud_model",
        "jev_min_confidence",
        "jev_sensitive_local_only",
        "daily_cloud_budget_usd",
        "autonomous_cloud_budget_usd",
        "overnight_local_first",
        "quiet_start_hour",
        "quiet_end_hour",
        "ram_pressure_cloud_threshold_pct",
        "provider_error_circuit_threshold",
    }
)

_SECRET_KEY_MARKERS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "credential",
    "oauth",
    "cookie",
    "private_key",
)

_BOOL_ROUTING_KEYS: frozenset[str] = frozenset({
    "primary_pinned",
    "allow_cross_provider",
    "jev_sensitive_local_only",
    "overnight_local_first",
})
_INT_ROUTING_KEYS: dict[str, tuple[int, int]] = {
    "quiet_start_hour": (0, 23),
    "quiet_end_hour": (0, 23),
    "provider_error_circuit_threshold": (1, 20),
}
_FLOAT_ROUTING_KEYS: dict[str, tuple[float, float]] = {
    "jev_min_confidence": (0.0, 1.0),
    "daily_cloud_budget_usd": (0.0, 10000.0),
    "autonomous_cloud_budget_usd": (0.0, 10000.0),
    "ram_pressure_cloud_threshold_pct": (50.0, 98.0),
}


@dataclass
class _ParsedSettingsPatch:
    routing_patch: dict[str, Any]
    pref_patch: dict[str, dict[str, Any]]
    extended_patch: dict[str, Any]
    model_switch: str | None
    session_model_switch: str | None
    has_session_model: bool


def is_secret_setting_key(key: str) -> bool:
    low = str(key or "").strip().lower()
    if low in ("developer.diagnostics_token_enabled", "remote_access.diagnostics_token_enabled"):
        return False
    return any(tok in low for tok in _SECRET_KEY_MARKERS)


def history_store_for_runtime(rt: Any) -> SettingsHistoryStore:
    store = getattr(rt, "_settings_history_store", None)
    if store is None:
        store = SettingsHistoryStore(rt.state_dir)
        rt._settings_history_store = store
    return store


def _validate_routing_value(key: str, val: Any) -> tuple[bool, Any, str]:
    if key == "reasoning_effort":
        eff = str(val or "").strip().lower()
        if not isinstance(val, str) or eff not in VALID_REASONING_EFFORTS:
            return False, None, f"reasoning_effort must be one of {', '.join(VALID_REASONING_EFFORTS)}"
        return True, eff, ""
    if key == "worker_policy" and val not in VALID_WORKER_POLICIES:
        return False, None, f"worker_policy must be one of {', '.join(VALID_WORKER_POLICIES)}"
    if key == "routing_mode":
        rm = str(val or "").strip().lower()
        if not isinstance(val, str) or rm not in VALID_ROUTING_MODES:
            return False, None, f"routing_mode must be one of {', '.join(VALID_ROUTING_MODES)}"
        return True, rm, ""
    if key in _BOOL_ROUTING_KEYS:
        if type(val) is not bool:
            return False, None, f"{key} must be a boolean (true or false)"
        return True, val, ""
    if key in _INT_ROUTING_KEYS:
        lo, hi = _INT_ROUTING_KEYS[key]
        if type(val) is not int or not (lo <= val <= hi):
            return False, None, f"{key} must be an integer between {lo} and {hi}"
        return True, val, ""
    if key in _FLOAT_ROUTING_KEYS:
        lo_f, hi_f = _FLOAT_ROUTING_KEYS[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return False, None, f"{key} must be a number between {lo_f} and {hi_f}"
        fval = float(val)
        if not (lo_f <= fval <= hi_f):
            return False, None, f"{key} must be between {lo_f} and {hi_f}"
        return True, fval, ""
    if not isinstance(val, str):
        return False, None, f"{key} must be a string"
    return True, val.strip(), ""


def _detect_sensitive_changes(
    current_routing: Mapping[str, Any],
    routing_changes: Mapping[str, Any],
    current_extended: Mapping[str, Any],
    extended_changes: Mapping[str, Any],
) -> list[str]:
    sensitive: list[str] = []
    if routing_changes.get("allow_cross_provider") and not current_routing.get("allow_cross_provider"):
        sensitive.append("Allow worker prompts to fail over to other configured cloud providers")
    if current_routing.get("worker_policy") in ("local_only", "cloud_only") and (
        "worker_policy" in routing_changes and routing_changes["worker_policy"] != current_routing["worker_policy"]
    ):
        sensitive.append("Change strict worker routing policy")
    if (
        "jev_sensitive_local_only" in routing_changes
        and not bool(routing_changes["jev_sensitive_local_only"])
        and current_routing.get("jev_sensitive_local_only", True)
    ):
        sensitive.append("jev_sensitive_local_only=false (allows sensitive tasks to leave local models)")
    for budget_key in ("daily_cloud_budget_usd", "autonomous_cloud_budget_usd"):
        if budget_key in routing_changes:
            new_val = float(routing_changes[budget_key])
            cur_val = float(current_routing.get(budget_key) or 0.0)
            if new_val > cur_val:
                sensitive.append(f"{budget_key}: {cur_val} -> {new_val}")
    sensitive.extend(detect_extended_sensitive_changes(current_extended, extended_changes))
    return sensitive


def _emit_settings_sync(rt: Any, *, changed_keys: list[str], revision_id: str, session_id: str, actor: str) -> None:
    payload = {
        "changed_keys": changed_keys,
        "revision_id": revision_id,
        "session_id": session_id,
        "actor": actor,
        "ts": time.time(),
    }
    bus = getattr(rt, "global_bus", None)
    if bus is not None:
        try:
            bus.publish("settings.updated", payload)
            if any(k in {"model", "session_model"} or k in ROUTING_EDITABLE_KEYS for k in changed_keys):
                bus.publish("models.updated", payload)
        except (RuntimeError, ValueError, TypeError, AttributeError):
            logger.debug("Could not publish settings.updated on global_bus", exc_info=True)
    publish_hub_settings_sync(
        getattr(rt, "hub", None),
        changed_keys=changed_keys,
        revision_id=revision_id,
        session_id=session_id,
        actor=actor,
    )


def _verify_human_approval_for_sensitive(
    rt: Any,
    *,
    sid: str,
    sensitive_hits: list[str],
    confirmed_sensitive: bool,
    actor: str,
) -> tuple[bool, str]:
    """Require real out-of-band human approval (`ActionProposal` + `PolicyVerdict`) when wired on runtime."""
    approval_cb = getattr(rt, "_request_tool_approval", None)
    if actor in ("agent_tool", "settings_rollback") and callable(approval_cb):
        summary = "Approve sensitive configuration change: " + "; ".join(sensitive_hits)
        mode_obj = getattr(rt, "_autonomy_mode", AutonomyMode.WORKSPACE_SANDBOX)
        autonomy = mode_obj if isinstance(mode_obj, AutonomyMode) else AutonomyMode.WORKSPACE_SANDBOX
        proposal = ActionProposal(
            tool_name="jaeger_settings_update",
            arguments={"sensitive_changes": list(sensitive_hits), "actor": actor},
            tier="external_effect",
            workspace=getattr(rt, "workspace", None),
            autonomy_mode=autonomy,
            actor="owner:local",
            session_id=sid,
            tool_source="jaeger-gateway",
        )
        verdict = PolicyVerdict(
            decision=DecisionKind.REQUIRE_APPROVAL,
            reason=summary,
            policy_name="sensitive_settings_gate",
        )
        decision = approval_cb(proposal, verdict)
        if isinstance(decision, bool):
            ok = decision
        elif hasattr(decision, "approved"):
            ok = bool(decision.approved)
        else:
            ok = str(decision or "").strip().lower() in (
                "approve",
                "approved",
                "allow",
                "allow_session",
                "allow_always",
                "true",
            )
        if not ok:
            return False, "Owner denied or did not approve the sensitive configuration change."
        return True, ""
    if not confirmed_sensitive:
        return (
            False,
            "Sensitive configuration change requires explicit owner confirmation. "
            "Ask the owner to confirm, then retry with confirmed_sensitive=true.",
        )
    return True, ""


def _parse_single_change(key: str, val: Any, parsed: _ParsedSettingsPatch, unknown_keys: list[str]) -> str | None:
    if key == "model":
        if not isinstance(val, str) or not val.strip():
            return "model must be a non-empty model ID string."
        parsed.model_switch = val.strip()
        return None
    if key == "session_model":
        if val is not None and not isinstance(val, str):
            return "session_model must be a model ID string or empty string to follow default."
        parsed.session_model_switch = str(val or "").strip()
        parsed.has_session_model = True
        return None
    if key in ROUTING_EDITABLE_KEYS:
        ok_val, coerced, err_msg = _validate_routing_value(key, val)
        if not ok_val:
            return err_msg
        parsed.routing_patch[key] = coerced
        return None
    if key in EXTENDED_SCHEMA:
        ok_ext, coerced_ext, err_ext = validate_extended_value(key, val)
        if not ok_ext:
            return err_ext
        parsed.extended_patch[key] = coerced_ext
        return None
    if "." in key:
        tab, field_name = key.split(".", 1)
        allowed = NEXUS_PREF_OPTIONS.get(tab, {}).get(field_name)
        if allowed is not None:
            if type(val) is not type(allowed[0]) or val not in allowed:
                return f"Invalid value for {key}; allowed: {list(allowed)}"
            parsed.pref_patch.setdefault(tab, {})[field_name] = val
            return None
    unknown_keys.append(key)
    return None


def _parse_and_validate_changes(changes: Mapping[str, Any]) -> tuple[_ParsedSettingsPatch | None, str]:
    parsed = _ParsedSettingsPatch({}, {}, {}, None, None, False)
    unknown_keys: list[str] = []
    for raw_key, val in changes.items():
        err = _parse_single_change(str(raw_key).strip(), val, parsed, unknown_keys)
        if err:
            return None, err
    if unknown_keys:
        return (
            None,
            f"Unsupported setting key(s): {', '.join(unknown_keys)}. "
            "Call jaeger_settings_inspect(section='schema') to see valid keys.",
        )
    return parsed, ""


def _preflight_model_targets(rt: Any, sid: str, parsed: _ParsedSettingsPatch) -> str | None:
    if parsed.model_switch is not None and hasattr(rt, "_build_active_model"):
        try:
            rt._build_active_model(explicit_model_id=parsed.model_switch, allow_fallback=False)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError) as exc:
            return f"Invalid model {parsed.model_switch!r}: {exc}"
    if parsed.has_session_model:
        if not hasattr(rt.store, "update_session_preferences"):
            return "Session model overrides are unavailable on this store."
        if hasattr(rt.store, "get_session") and rt.store.get_session(sid) is None:
            return f"Session {sid!r} not found."
        if parsed.session_model_switch and hasattr(rt, "_build_active_model"):
            try:
                rt._build_active_model(explicit_model_id=parsed.session_model_switch, allow_fallback=False)
            except (ImportError, OSError, RuntimeError, ValueError, TypeError) as exc:
                return f"Invalid session_model {parsed.session_model_switch!r}: {exc}"
    return None


def _verify_applied_mismatches(after: Mapping[str, Any], parsed: _ParsedSettingsPatch) -> list[str]:
    mismatches: list[str] = []
    if parsed.model_switch is not None and after["routing"].get("primary") != parsed.model_switch:
        mismatches.append(f"saved primary expected {parsed.model_switch}, got {after['routing'].get('primary')}")
    if parsed.has_session_model and after["session_model"] != (parsed.session_model_switch or ""):
        mismatches.append(f"session_model expected {parsed.session_model_switch!r}, got {after['session_model']!r}")
    for k, expected in parsed.routing_patch.items():
        actual = after["routing"].get(k)
        if actual != expected:
            mismatches.append(f"routing.{k} expected {expected!r}, got {actual!r}")
    for tab, fields in parsed.pref_patch.items():
        actual_tab = after["preferences"].get(tab) or {}
        for k, expected in fields.items():
            if actual_tab.get(k) != expected:
                mismatches.append(f"{tab}.{k} expected {expected!r}, got {actual_tab.get(k)!r}")
    for k, expected in parsed.extended_patch.items():
        actual = after["extended"].get(k)
        if actual != expected:
            mismatches.append(f"{k} expected {expected!r}, got {actual!r}")
    return mismatches


def apply_settings_change(
    rt: Any,
    changes: Mapping[str, Any],
    *,
    session_id: str | None = None,
    reason: str = "",
    confirmed_sensitive: bool = False,
    actor: str = "agent_tool",
) -> dict[str, Any]:
    """Validate, apply, verify, record history, and UI-sync conversational setting changes."""
    from .settings_control_service import (
        _capture_snapshot,
        _resolve_session_id,
        _running_now_state,
        detect_config_conflicts,
    )

    if not isinstance(changes, Mapping) or not changes:
        return {"ok": False, "error": "Provide a non-empty changes object."}

    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    if run_ctx.get("owner_local") is False:
        return {
            "ok": False,
            "status_code": 403,
            "error": "Settings modifications require local authenticated owner authority.",
        }
    ctx_sid = str(run_ctx.get("session_id") or "").strip()
    if ctx_sid and session_id and str(session_id).strip() != ctx_sid:
        return {
            "ok": False,
            "status_code": 403,
            "error": f"Cross-session settings modification ({session_id!r}) is blocked during active turn {ctx_sid!r}.",
        }

    secret_hits = [str(k) for k in changes if is_secret_setting_key(str(k))]
    if secret_hits:
        return {
            "ok": False,
            "status_code": 403,
            "error": f"Credentials and secrets cannot be modified via settings tools: {', '.join(secret_hits)}",
        }

    parsed, parse_err = _parse_and_validate_changes(changes)
    if parsed is None:
        return {"ok": False, "error": parse_err}

    sid = _resolve_session_id(rt, session_id)
    before = _capture_snapshot(rt, session_id=sid)
    sensitive_hits = _detect_sensitive_changes(
        before["routing"], parsed.routing_patch, before["extended"], parsed.extended_patch
    )
    if sensitive_hits:
        approved, gate_err = _verify_human_approval_for_sensitive(
            rt,
            sid=sid,
            sensitive_hits=sensitive_hits,
            confirmed_sensitive=confirmed_sensitive,
            actor=actor,
        )
        if not approved:
            return {
                "ok": False,
                "requires_approval": True,
                "sensitive_changes": sensitive_hits,
                "error": gate_err,
            }

    preflight_err = _preflight_model_targets(rt, sid, parsed)
    if preflight_err:
        return {"ok": False, "error": preflight_err}

    restart_keys: list[str] = []
    try:
        if parsed.model_switch is not None:
            select_model(rt, parsed.model_switch)
        if parsed.has_session_model:
            updated = rt.store.update_session_preferences(sid, model=parsed.session_model_switch, workspace=None)
            if updated is False:
                return {"ok": False, "error": f"Session {sid!r} could not be updated."}
        if parsed.routing_patch:
            update_routing(rt, parsed.routing_patch)
        if parsed.pref_patch:
            nexus_preferences_io(rt.store, parsed.pref_patch)
        if parsed.extended_patch:
            restart_keys = apply_extended_patch(rt, sid, parsed.extended_patch)
    except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        return {"ok": False, "error": f"Failed to apply settings: {exc}"}

    after = _capture_snapshot(rt, session_id=sid)
    running_after = _running_now_state(rt, session_id=sid)
    mismatches = _verify_applied_mismatches(after, parsed)
    if mismatches:
        return {
            "ok": False,
            "verified": False,
            "mismatches": mismatches,
            "error": "Settings read-back verification failed: " + "; ".join(mismatches),
        }

    changed_keys = sorted(str(k) for k in changes)
    rev = history_store_for_runtime(rt).record(
        actor=actor,
        reason=reason or f"Updated {', '.join(changed_keys)}",
        changed_keys=changed_keys,
        before=before,
        after=after,
    )
    _emit_settings_sync(rt, changed_keys=changed_keys, revision_id=rev["revision_id"], session_id=sid, actor=actor)

    return {
        "ok": True,
        "verified": True,
        "mismatches": [],
        "conflicts": detect_config_conflicts(rt),
        "restart_required": len(restart_keys) > 0,
        "restart_required_keys": restart_keys,
        "revision_id": rev["revision_id"],
        "changed_keys": changed_keys,
        "running_now": running_after,
        "saved_routing": after["routing"],
        "saved_preferences": after["preferences"],
        "saved_extended": after["extended"],
        "session_model": after["session_model"] or None,
    }


def _extract_rollback_changes(target_before: Mapping[str, Any], changed_keys: list[str]) -> dict[str, Any]:
    restore_changes: dict[str, Any] = {}
    b_rout = target_before.get("routing") or {}
    b_ext = target_before.get("extended") or {}
    b_pref = target_before.get("preferences") or {}
    for k in changed_keys:
        if k == "model":
            if b_rout.get("primary"):
                restore_changes["model"] = b_rout["primary"]
            continue
        if k == "session_model":
            restore_changes["session_model"] = str(target_before.get("session_model") or "")
            continue
        if k in ROUTING_EDITABLE_KEYS:
            if k in b_rout:
                restore_changes[k] = b_rout[k]
            continue
        if k in EXTENDED_SCHEMA:
            if k in b_ext:
                restore_changes[k] = b_ext[k]
            continue
        if "." in k:
            tab, field_name = k.split(".", 1)
            prev_val = (b_pref.get(tab) or {}).get(field_name)
            if prev_val is not None:
                restore_changes[k] = prev_val
    return restore_changes


def rollback_settings(
    rt: Any,
    *,
    revision_id: str | None = None,
    session_id: str | None = None,
    reason: str = "owner_rollback",
    confirmed_sensitive: bool = False,
) -> dict[str, Any]:
    """Restore previous configuration snapshot from settings history, verify, and sync UI."""
    rev = history_store_for_runtime(rt).get_revision(revision_id)
    if rev is None:
        return {
            "ok": False,
            "error": (
                f"Settings revision {revision_id!r} not found."
                if revision_id
                else "No previous settings revision available to restore."
            ),
        }
    target_before = rev["before"]
    target_sid = session_id or str(target_before.get("session_id") or "") or None
    restore_changes = _extract_rollback_changes(target_before, list(rev["changed_keys"]))
    if not restore_changes:
        return {"ok": False, "error": f"Revision {rev['revision_id']} has no restorable keys."}

    res = apply_settings_change(
        rt,
        restore_changes,
        session_id=target_sid,
        reason=f"{reason} (restored prior to {rev['revision_id']})",
        confirmed_sensitive=confirmed_sensitive,
        actor="settings_rollback",
    )
    res["rolled_back_revision_id"] = rev["revision_id"]
    return res


__all__ = [
    "ROUTING_EDITABLE_KEYS",
    "VALID_REASONING_EFFORTS",
    "apply_settings_change",
    "history_store_for_runtime",
    "is_secret_setting_key",
    "rollback_settings",
]

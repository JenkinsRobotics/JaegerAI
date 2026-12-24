"""Settings provenance, snapshot diffing, and truthful Phase 3 runtime capability inspection."""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping
from typing import Any

from ..diagnostics_service import build_capability_truth
from ..routes_session_context import session_disabled_context_ids
from .memory_wiki_service import discover_skills

logger = logging.getLogger(__name__)

ENV_OVERRIDES_MAP: dict[str, str] = {
    "model": "JAEGER_MODEL",
    "primary": "JAEGER_MODEL",
    "fallback": "JAEGER_FALLBACK_MODEL",
    "coding_model": "JAEGER_CODING_MODEL",
    "research_model": "JAEGER_RESEARCH_MODEL",
    "routing_mode": "JAEGER_ROUTING_MODE",
    "daily_cloud_budget_usd": "JAEGER_DAILY_CLOUD_BUDGET_USD",
    "autonomous_cloud_budget_usd": "JAEGER_AUTONOMOUS_CLOUD_BUDGET_USD",
    "remote_access.lan_read_only": "JAEGER_ALLOW_LAN_ACCESS",
    "developer.portable_core": "JAEGER_PORTABLE_CORE",
}


def detect_setting_source(
    key: str,
    *,
    saved_value: Any,
    default_value: Any,
    session_override_active: bool = False,
) -> dict[str, Any]:
    """Identify whether a setting's effective value comes from session, env, saved profile, or default."""
    env_var = ENV_OVERRIDES_MAP.get(key)
    env_raw = os.environ.get(env_var, "").strip() if env_var else ""
    if key in (
        "session_model",
        "context.session_execution_mode",
        "context.session_privacy_scope",
        "context.workspace_intelligence_enabled",
        "skills.session_index_enabled",
    ):
        src = "session_override" if saved_value not in (None, "", default_value) else "default"
    elif key in ("model", "primary") and session_override_active:
        src = "session_override"
    elif env_raw:
        src = "environment"
    elif default_value is not None and saved_value == default_value:
        src = "default"
    else:
        src = "saved_profile"
    return {
        "source": src,
        "env_var": env_var,
        "env_override_present": bool(env_raw),
    }


def _domain_populated(snap: Mapping[str, Any], domain: str) -> bool:
    pop = snap.get("_populated_domains")
    if isinstance(pop, (list, tuple, set)):
        return domain in pop
    return True


def compare_snapshots(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Compute a deterministic field-by-field diff between two settings snapshots."""
    changes: list[dict[str, Any]] = []
    if _domain_populated(before, "session_model") and _domain_populated(after, "session_model"):
        if before.get("session_model") != after.get("session_model"):
            changes.append({
                "key": "session_model",
                "before": before.get("session_model") or None,
                "after": after.get("session_model") or None,
            })
    if _domain_populated(before, "routing") and _domain_populated(after, "routing"):
        b_rout = before.get("routing") if isinstance(before.get("routing"), Mapping) else {}
        a_rout = after.get("routing") if isinstance(after.get("routing"), Mapping) else {}
        for rk in sorted(set(b_rout) | set(a_rout)):
            if b_rout.get(rk) != a_rout.get(rk):
                changes.append({"key": rk, "before": b_rout.get(rk), "after": a_rout.get(rk)})
    if _domain_populated(before, "preferences") and _domain_populated(after, "preferences"):
        b_pref = before.get("preferences") if isinstance(before.get("preferences"), Mapping) else {}
        a_pref = after.get("preferences") if isinstance(after.get("preferences"), Mapping) else {}
        for tab in sorted(set(b_pref) | set(a_pref)):
            bt = b_pref.get(tab) if isinstance(b_pref.get(tab), Mapping) else {}
            at = a_pref.get(tab) if isinstance(a_pref.get(tab), Mapping) else {}
            for fk in sorted(set(bt) | set(at)):
                if bt.get(fk) != at.get(fk):
                    changes.append({"key": f"{tab}.{fk}", "before": bt.get(fk), "after": at.get(fk)})
    if _domain_populated(before, "extended") and _domain_populated(after, "extended"):
        b_ext = before.get("extended") if isinstance(before.get("extended"), Mapping) else {}
        a_ext = after.get("extended") if isinstance(after.get("extended"), Mapping) else {}
        for ek in sorted(set(b_ext) | set(a_ext)):
            if b_ext.get(ek) != a_ext.get(ek):
                changes.append({"key": ek, "before": b_ext.get(ek), "after": a_ext.get(ek)})
    return changes


def inspect_capabilities_truth(rt: Any, running: Mapping[str, Any], *, session_id: str) -> dict[str, Any]:
    """Truthful Phase 3 capability & dependency audit distinguishing registered vs enabled vs reachable."""
    available_tools: list[dict[str, Any]] = []
    unavailable_tools: list[dict[str, str]] = []
    tools_reg = getattr(rt, "tools", None)
    if tools_reg is not None:
        raw_specs = getattr(tools_reg, "_tools", None)
        if isinstance(raw_specs, Mapping):
            for name, spec in sorted(raw_specs.items()):
                ok = True
                reason = ""
                try:
                    ok = bool(spec.is_available())
                except (OSError, RuntimeError, ValueError, TypeError, AttributeError) as exc:
                    logger.debug("Tool availability probe failed for %s", name, exc_info=True)
                    ok = False
                    reason = str(exc)
                if ok:
                    available_tools.append({
                        "name": str(name),
                        "read_only": bool(getattr(spec, "read_only", False)),
                        "source": str(getattr(spec, "source", "native") or "native"),
                    })
                else:
                    unavailable_tools.append({
                        "name": str(name),
                        "reason": reason or "prerequisite check_fn returned unavailable",
                    })
        elif hasattr(tools_reg, "list_tools"):
            for t in tools_reg.list_tools(limit=sys.maxsize) or []:
                if isinstance(t, Mapping) and t.get("name"):
                    available_tools.append({
                        "name": str(t["name"]),
                        "read_only": bool(t.get("read_only", False)),
                        "source": str(t.get("source") or "native"),
                    })

    skills_list: list[dict[str, Any]] = []
    try:
        sk_mock = getattr(rt, "skills", None)
        if sk_mock is not None and hasattr(sk_mock, "list_skills"):
            for item in sk_mock.list_skills() or []:
                nm = item.get("name") if isinstance(item, Mapping) else getattr(item, "name", "")
                if nm:
                    skills_list.append({"name": str(nm), "source": "runtime"})
        elif hasattr(rt, "state_dir") and hasattr(rt, "workspace"):
            for item in discover_skills(rt) or []:
                if isinstance(item, Mapping) and item.get("name"):
                    skills_list.append({
                        "name": str(item["name"]),
                        "source": str(item.get("source") or "workspace"),
                        "security_verdict": str(item.get("security_verdict") or "safe"),
                    })
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("Skill discovery skipped during capability inspection", exc_info=True)

    disabled_ctx = set(session_disabled_context_ids(getattr(rt, "state_dir", None), session_id))
    enabled_skills = sorted(
        [
            s for s in skills_list
            if "skills:index" not in disabled_ctx and f"skill:{s['name']}" not in disabled_ctx
        ],
        key=lambda s: (0 if s.get("source") == "workspace" else 1, s["name"]),
    )

    mcp_servers: list[dict[str, Any]] = []
    try:
        mcp = getattr(rt, "mcp", None)
        if mcp is not None:
            raw_servers = (
                mcp.list_servers_health()
                if hasattr(mcp, "list_servers_health")
                else (mcp.list_servers() if hasattr(mcp, "list_servers") else [])
            )
            for srv in raw_servers or []:
                if isinstance(srv, Mapping):
                    mcp_servers.append({
                        "name": str(srv.get("name") or srv.get("id") or ""),
                        "enabled": bool(srv.get("enabled", True)),
                        "connected": bool(srv.get("connected", srv.get("healthy", False))),
                        "transport": str(srv.get("transport") or "stdio"),
                        "tool_count": int(srv.get("tool_count") or len(srv.get("tools") or ())),
                        "last_error": str(srv.get("last_error") or srv.get("error") or ""),
                    })
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("MCP inspection skipped during capability inspection", exc_info=True)

    cap_truth = build_capability_truth(rt)
    jp01 = getattr(rt, "jp01", None)
    jp01_dry = bool(getattr(jp01, "dry_run", True)) if jp01 is not None else True
    channels = getattr(rt, "channels", None)
    configured_channels: list[str] = []
    if channels is not None and hasattr(channels, "status"):
        try:
            cst = channels.status() or {}
            configured_channels = list(cst.get("configured_adapters") or cst.get("adapters") or [])
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
            logger.debug("Channel status inspection skipped", exc_info=True)
            configured_channels = []

    memory_systems = {
        "session_history": hasattr(rt, "store"),
        "long_term_memory": getattr(rt, "memory", None) is not None,
        "learning_store": getattr(rt, "learning", None) is not None,
        "memory_transparency": getattr(rt, "memory_transparency", None) is not None or hasattr(rt, "state_dir"),
        "world_model": getattr(rt, "world", None) is not None,
        "autodream": getattr(rt, "autodream", None) is not None,
    }
    integrations = {
        "avatar_stage": {
            "registered": getattr(rt, "avatar_link", None) is not None,
            "active": getattr(rt, "avatar_performer", None) is not None,
        },
        "browser": {"registered": getattr(rt, "browser_manager", None) is not None},
        "channels": {"registered": channels is not None, "configured_adapters": configured_channels},
        "droid_ptz_gimbal": {
            "binary_installed": bool(cap_truth["droid_ptz"]["installed"]),
            "awake": bool(cap_truth["droid_awake"]),
        },
        "hardware_jp01": {
            "registered": jp01 is not None,
            "hardware_live": jp01 is not None and not jp01_dry,
            "dry_run": jp01_dry,
        },
        "homekit": {"tool_count": int(cap_truth["homekit_tools_count"])},
    }
    limitations = [
        "Cannot expose credentials, OAuth tokens, or API keys through chat or settings tools.",
        "Cannot silently escalate from included subscriptions or local models to metered paid APIs.",
        "Cannot perform external communications, purchases, destructive deletes, or motor actions while E-Stop is latched without explicit owner approval.",
        "Tool registration does not guarantee external reachability; external services are verified on actual execution.",
    ]
    if running.get("estop_active"):
        limitations.insert(0, "E-Stop is currently LATCHED: physical hardware motion and restart actions are blocked.")
    for warn in cap_truth.get("warnings") or ():
        if warn and warn not in limitations:
            limitations.append(str(warn))

    return {
        "ok": True,
        "running_now": {
            "active_model_id": running.get("active_model_id"),
            "autonomy_mode": running.get("autonomy_mode"),
            "sandbox": running.get("sandbox"),
            "estop_active": running.get("estop_active"),
        },
        "tools": {
            "total_registered_count": len(available_tools) + len(unavailable_tools),
            "registered_count": len(available_tools),
            "unavailable_count": len(unavailable_tools),
            "unavailable": unavailable_tools[:25],
            "read_only_count": sum(1 for t in available_tools if t["read_only"]),
            "mutating_count": sum(1 for t in available_tools if not t["read_only"]),
            "names": [t["name"] for t in available_tools],
        },
        "skills": {
            "discovered_count": len(skills_list),
            "enabled_count": len(enabled_skills),
            "names": [s["name"] for s in enabled_skills[:200]],
        },
        "mcp_servers": mcp_servers,
        "memory_systems": memory_systems,
        "integrations": integrations,
        "limitations": limitations,
    }


__all__ = [
    "ENV_OVERRIDES_MAP",
    "compare_snapshots",
    "detect_setting_source",
    "inspect_capabilities_truth",
]

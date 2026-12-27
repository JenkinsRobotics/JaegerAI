"""Execution autonomy mode and per-session AgentMode management."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import os
import sys
import time
from typing import Any, Mapping

from jaeger_authority import MacOsSeatbeltSandbox, UnconfinedSandbox
from jaeger_contracts import AutonomyMode
from jaeger_loop import AgentMode

from .approval_policy import DEFAULT_AUTO_REVIEW_CONFIG, normalize_auto_review_config
from .runtime_config_helpers import _env_truthy
from .tool_dispatcher import invalidate_session_tool_registries


def parse_autonomy_mode(raw: str | None) -> AutonomyMode | None:
    key = (raw or "").strip().lower()
    mapping = {
        "ask_on_write": AutonomyMode.ASK_ON_WRITE,
        "ask": AutonomyMode.ASK_ON_WRITE,
        "ask_for_approval": AutonomyMode.ASK_ON_WRITE,
        "supervised": AutonomyMode.ASK_ON_WRITE,
        "auto_accept_edits": AutonomyMode.AUTO_ACCEPT_EDITS,
        "auto_edits": AutonomyMode.AUTO_ACCEPT_EDITS,
        "accept_edits": AutonomyMode.AUTO_ACCEPT_EDITS,
        "workspace_sandbox": AutonomyMode.WORKSPACE_SANDBOX,
        "default": AutonomyMode.WORKSPACE_SANDBOX,
        "bounded": AutonomyMode.WORKSPACE_SANDBOX,
        "approve_for_me": AutonomyMode.WORKSPACE_SANDBOX,
        "auto": AutonomyMode.WORKSPACE_SANDBOX,
        "full_access": AutonomyMode.FULL_ACCESS,
        "full": AutonomyMode.FULL_ACCESS,
        "never_ask": AutonomyMode.FULL_ACCESS,
        "elevated": AutonomyMode.FULL_ACCESS,
    }
    return mapping.get(key)


def load_autonomy_mode(rt: Any) -> AutonomyMode:
    env_mode = parse_autonomy_mode(os.environ.get("JAEGER_AUTONOMY_MODE"))
    if env_mode is not None:
        return env_mode
    if _env_truthy("JAEGER_ELEVATED", False):
        return AutonomyMode.FULL_ACCESS
    cfg_file = rt.state_dir / "execution_mode.json"
    if cfg_file.is_file():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(data, Mapping):
                parsed = parse_autonomy_mode(str(data.get("autonomy_mode") or ""))
                if parsed is not None:
                    return parsed
                if data.get("elevated"):
                    return AutonomyMode.FULL_ACCESS
        except (OSError, ValueError):
            return AutonomyMode.WORKSPACE_SANDBOX
    return AutonomyMode.WORKSPACE_SANDBOX


def load_elevated_mode(rt: Any) -> bool:
    return load_autonomy_mode(rt) == AutonomyMode.FULL_ACCESS


def load_auto_review_config(rt: Any) -> dict[str, Any]:
    cfg = dict(DEFAULT_AUTO_REVIEW_CONFIG)
    cfg_file = rt.state_dir / "execution_mode.json"
    if cfg_file.is_file():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(data, Mapping) and isinstance(data.get("auto_review"), Mapping):
                cfg = normalize_auto_review_config(data["auto_review"], base=cfg)
        except (OSError, ValueError):
            logger.debug("handled exception in execution_mode_service", exc_info=True)
            pass
    if os.environ.get("JAEGER_AUTO_REVIEW", "").strip():
        cfg["enabled"] = _env_truthy("JAEGER_AUTO_REVIEW", False)
    return cfg


def get_auto_review_config(rt: Any) -> dict[str, Any]:
    existing = getattr(rt, "_auto_review_config", None)
    if not isinstance(existing, Mapping):
        existing = load_auto_review_config(rt)
        rt._auto_review_config = dict(existing)
    return dict(existing)


def get_execution_mode(rt: Any) -> dict[str, Any]:
    return {
        "ok": True,
        "autonomy_mode": rt._autonomy_mode.value,
        "elevated": rt._elevated_mode,
        "sandbox": rt.sandbox.name,
        "profile": "core" if rt.portable_core else "full",
        "auto_review": get_auto_review_config(rt),
        "modes": [
            {
                "id": AutonomyMode.ASK_ON_WRITE.value,
                "label": "Ask for approval",
                "description": "Always ask before editing files, running commands, or sending externally",
            },
            {
                "id": AutonomyMode.AUTO_ACCEPT_EDITS.value,
                "label": "Auto-approve edits",
                "description": "Approve workspace file edits automatically; ask for shell commands and external actions",
            },
            {
                "id": AutonomyMode.WORKSPACE_SANDBOX.value,
                "label": "Auto-approve workspace",
                "description": "Allow routine edits and commands in the workspace sandbox. Ask when needed.",
            },
            {
                "id": AutonomyMode.FULL_ACCESS.value,
                "label": "Full access",
                "description": "Default for owner bots: run commands, edits, and local work without nagging (hard safety floor still holds)",
                "disabled": rt.portable_core,
            },
        ],
    }


def set_execution_mode(
    rt: Any,
    mode: str | None = None,
    *,
    elevated: bool | None = None,
    auto_review: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Set the Gateway execution mode and/or Auto-review policy from an explicit owner choice."""
    target: AutonomyMode | None = None
    if mode is not None:
        target = parse_autonomy_mode(mode)
        if target is None:
            return {
                **get_execution_mode(rt),
                "ok": False,
                "error": f"Unsupported autonomy_mode {mode!r}. Use ask_on_write, auto_accept_edits, workspace_sandbox, or full_access.",
            }
    elif elevated is not None:
        target = AutonomyMode.FULL_ACCESS if elevated else AutonomyMode.WORKSPACE_SANDBOX
    elif auto_review is None:
        return get_execution_mode(rt)

    if target is not None and rt.portable_core and target == AutonomyMode.FULL_ACCESS:
        return {
            "ok": False,
            "elevated": False,
            "autonomy_mode": rt._autonomy_mode.value,
            "sandbox": rt.sandbox.name,
            "profile": "core",
            "auto_review": get_auto_review_config(rt),
            "error": "Full access (host process execution) is not enabled in Jaeger Core.",
        }

    next_auto_review = get_auto_review_config(rt)
    if auto_review is not None:
        try:
            next_auto_review = normalize_auto_review_config(auto_review, base=next_auto_review)
        except ValueError as exc:
            return {
                **get_execution_mode(rt),
                "ok": False,
                "error": str(exc),
            }

    mode_changed = target is not None
    if target is not None:
        rt._autonomy_mode = target
        rt._elevated_mode = (not rt.portable_core) and (target == AutonomyMode.FULL_ACCESS)
    rt._auto_review_config = dict(next_auto_review)

    cfg_file = rt.state_dir / "execution_mode.json"
    cfg_file.write_text(
        json.dumps(
            {
                "autonomy_mode": rt._autonomy_mode.value,
                "elevated": rt._elevated_mode,
                "auto_review": rt._auto_review_config,
                "updated_at": time.time(),
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    if mode_changed:
        if not rt.portable_core:
            rt.sandbox = (
                UnconfinedSandbox()
                if (rt._elevated_mode or sys.platform != "darwin")
                else MacOsSeatbeltSandbox()
            )
            rt.tools._sandbox = rt.sandbox  # noqa: SLF001
            rt.tools.register_shell_tool(
                allow_network=rt._elevated_mode,
                timeout_s=120.0 if rt._elevated_mode else 45.0,
            )
            if rt.pty is not None:
                rt.pty._sandbox = rt.sandbox  # noqa: SLF001
        rt.tools._autonomy_mode = rt._autonomy_mode  # noqa: SLF001
        invalidate_session_tool_registries(rt)
    if hasattr(rt, "global_bus") and rt.global_bus is not None:
        rt.global_bus.publish(
            "approval.policy_changed",
            {
                "autonomy_mode": rt._autonomy_mode.value,
                "elevated": rt._elevated_mode,
                "auto_review": dict(rt._auto_review_config),
            },
        )
    return get_execution_mode(rt)


def set_elevated_mode(rt: Any, enabled: bool) -> dict[str, Any]:
    return set_execution_mode(rt, elevated=bool(enabled))


def get_agent_mode(rt: Any) -> dict[str, Any]:
    return {"ok": True, "mode": rt._agent_mode.value}


def set_agent_mode(rt: Any, mode: str) -> dict[str, Any]:
    rt._agent_mode = AgentMode.parse(mode)
    rt.global_bus.publish("system.mode_changed", {"mode": rt._agent_mode.value})
    return {"ok": True, "mode": rt._agent_mode.value}


def get_effective_session_mode(rt: Any, session_id: str) -> AgentMode:
    if session_id in rt._session_modes:
        return rt._session_modes[session_id]
    store = getattr(rt, "store", None)
    if store is not None and hasattr(store, "get_session"):
        try:
            row = store.get_session(session_id)
            meta = row.get("metadata") if isinstance(row, Mapping) else None
            saved = str(meta.get("session_mode") or "").strip().lower() if isinstance(meta, Mapping) else ""
            if saved in ("agent", "plan", "chat"):
                mode = AgentMode.parse(saved)
                rt._session_modes[session_id] = mode
                return mode
        except Exception:  # noqa: BLE001
            logger.debug("Could not read persisted session_mode for %s", session_id, exc_info=True)
    return rt._agent_mode


def get_session_mode(rt: Any, session_id: str) -> dict[str, Any]:
    mode = get_effective_session_mode(rt, session_id)
    override = session_id in rt._session_modes
    return {"ok": True, "session_id": session_id, "mode": mode.value, "override": override}


def set_session_mode(rt: Any, session_id: str, mode: str) -> dict[str, Any]:
    cleaned = (mode or "").strip().lower()
    if cleaned in ("", "default"):
        rt._session_modes.pop(session_id, None)
        effective = rt._agent_mode
        override = False
    else:
        effective = AgentMode.parse(cleaned)
        rt._session_modes[session_id] = effective
        override = True
    store = getattr(rt, "store", None)
    if store is not None and hasattr(store, "patch_session_metadata"):
        try:
            store.patch_session_metadata(session_id, {"session_mode": effective.value if override else None})
        except Exception:  # noqa: BLE001
            logger.debug("Could not persist session_mode for %s", session_id, exc_info=True)
    payload = {"session_id": session_id, "mode": effective.value, "override": override}
    rt.global_bus.publish("session.mode_changed", payload)
    hub = getattr(rt, "hub", None)
    if hub is not None and hasattr(hub, "publish"):
        try:
            hub.publish(session_id, "session.mode_changed", payload)
        except Exception:  # noqa: BLE001
            logger.debug("Could not publish session.mode_changed to hub for %s", session_id, exc_info=True)
    return {"ok": True, **payload}

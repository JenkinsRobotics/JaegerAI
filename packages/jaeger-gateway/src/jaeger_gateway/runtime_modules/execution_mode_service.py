"""Execution autonomy mode and per-session AgentMode management."""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Mapping

from jaeger_authority import MacOsSeatbeltSandbox, UnconfinedSandbox
from jaeger_contracts import AutonomyMode
from jaeger_loop import AgentMode

from .runtime_config_helpers import _env_truthy
from .tool_dispatcher import invalidate_session_tool_registries


def parse_autonomy_mode(raw: str | None) -> AutonomyMode | None:
    key = (raw or "").strip().lower()
    mapping = {
        "ask_on_write": AutonomyMode.ASK_ON_WRITE,
        "ask": AutonomyMode.ASK_ON_WRITE,
        "ask_for_approval": AutonomyMode.ASK_ON_WRITE,
        "auto_accept_edits": AutonomyMode.AUTO_ACCEPT_EDITS,
        "auto_edits": AutonomyMode.AUTO_ACCEPT_EDITS,
        "accept_edits": AutonomyMode.AUTO_ACCEPT_EDITS,
        "workspace_sandbox": AutonomyMode.WORKSPACE_SANDBOX,
        "approve_for_me": AutonomyMode.WORKSPACE_SANDBOX,
        "auto": AutonomyMode.WORKSPACE_SANDBOX,
        "default": AutonomyMode.FULL_ACCESS,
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
            return AutonomyMode.WORKSPACE_SANDBOX if getattr(rt, "portable_core", False) else AutonomyMode.FULL_ACCESS
    return AutonomyMode.WORKSPACE_SANDBOX if getattr(rt, "portable_core", False) else AutonomyMode.FULL_ACCESS


def load_elevated_mode(rt: Any) -> bool:
    return load_autonomy_mode(rt) == AutonomyMode.FULL_ACCESS


def get_execution_mode(rt: Any) -> dict[str, Any]:
    return {
        "ok": True,
        "autonomy_mode": rt._autonomy_mode.value,
        "elevated": rt._elevated_mode,
        "sandbox": rt.sandbox.name,
        "profile": "core" if rt.portable_core else "full",
        "modes": [
            {
                "id": AutonomyMode.ASK_ON_WRITE.value,
                "label": "Ask for approval",
                "description": "Always ask before editing files, running commands, or sending externally",
            },
            {
                "id": AutonomyMode.AUTO_ACCEPT_EDITS.value,
                "label": "Auto-accept edits",
                "description": "Approve workspace file edits automatically; ask for shell commands and external actions",
            },
            {
                "id": AutonomyMode.WORKSPACE_SANDBOX.value,
                "label": "Approve for me",
                "description": "Auto-approve routine work and use local JEV review; ask when off-task, tainted, or destructive",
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
) -> dict[str, Any]:
    """Set owner-controlled execution approval mode (`ask_on_write`, `workspace_sandbox`, `full_access`)."""
    target: AutonomyMode | None = None
    if mode is not None:
        target = parse_autonomy_mode(mode)
        if target is None:
            return {
                "ok": False,
                "error": f"Unsupported autonomy_mode {mode!r}. Use ask_on_write, workspace_sandbox, or full_access.",
                **get_execution_mode(rt),
            }
    elif elevated is not None:
        target = AutonomyMode.FULL_ACCESS if elevated else AutonomyMode.WORKSPACE_SANDBOX
    else:
        return get_execution_mode(rt)

    if rt.portable_core and target == AutonomyMode.FULL_ACCESS:
        return {
            "ok": False,
            "elevated": False,
            "autonomy_mode": rt._autonomy_mode.value,
            "sandbox": rt.sandbox.name,
            "profile": "core",
            "error": "Full access (host process execution) is not enabled in Jaeger Core.",
        }

    rt._autonomy_mode = target
    rt._elevated_mode = (not rt.portable_core) and (target == AutonomyMode.FULL_ACCESS)
    cfg_file = rt.state_dir / "execution_mode.json"
    cfg_file.write_text(
        json.dumps(
            {
                "autonomy_mode": rt._autonomy_mode.value,
                "elevated": rt._elevated_mode,
                "updated_at": time.time(),
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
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
    return rt._session_modes.get(session_id, rt._agent_mode)


def get_session_mode(rt: Any, session_id: str) -> dict[str, Any]:
    override = session_id in rt._session_modes
    mode = get_effective_session_mode(rt, session_id)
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
    rt.global_bus.publish(
        "session.mode_changed",
        {"session_id": session_id, "mode": effective.value, "override": override},
    )
    return {"ok": True, "session_id": session_id, "mode": effective.value, "override": override}

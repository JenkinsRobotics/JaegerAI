"""Extended 30-category settings domains bound directly to authoritative Jaeger runtime stores."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jaeger_cognition import IdentityProfile, InitiativeEngine

from ..diagnostics_token import diagnostics_token_path, ensure_diagnostics_token
from ..modules import MODULE_SPECS, ModuleToggleRegistry
from ..routes_perception_controls import _load_policy as load_perception_policy
from ..routes_perception_controls import _save_policy as save_perception_policy
from ..routes_session_context import (
    _load_all_overrides,
    _save_all_overrides,
    session_disabled_context_ids,
)
from .execution_mode_service import (
    get_auto_review_config,
    get_effective_session_mode,
    load_autonomy_mode,
    parse_autonomy_mode,
    set_execution_mode,
    set_session_mode,
)
from .mcp_registry_service import is_mcp_globally_enabled, set_mcp_globally_enabled
from .model_visibility import load_model_visibility, save_model_visibility
from .settings_capability_truth import (
    ENV_OVERRIDES_MAP,
    compare_snapshots,
    detect_setting_source,
    inspect_capabilities_truth,
)

logger = logging.getLogger(__name__)

_DEFAULT_IDENTITY = IdentityProfile()

_MODULE_SETTING_MAP: dict[str, str] = {
    "tools.module_watch_with_me": "watch_with_me",
    "tools.module_minecraft": "minecraft",
    "integrations.menubar_app_enabled": "menubar_app",
    "integrations.webui_surface_enabled": "webui_surface",
    "audio_output.voice_duplex_module": "voice_duplex",
    "camera.live_vision_module": "live_vision",
    "camera.people_recognition_module": "people_recognition",
    "hardware.camera_gimbal_enabled": "camera_gimbal",
    "hardware.stream_deck_enabled": "stream_deck",
    "hardware.headlights_enabled": "headlights",
}

_AWAKE_SETTING_MAP: dict[str, str] = {
    "memory.chat_recall": "chat_recall",
    "memory.turn_reflection": "turn_reflection",
    "memory.soul_learning": "soul_learning",
    "accessibility.companion_motion": "motion",
    "resource_limits.low_power": "low_power",
    "developer.journal_work": "journal_work",
}

_APPROVAL_MODE_ALIASES: dict[str, str] = {
    "ask": "ask_on_write",
    "ask_on_write": "ask_on_write",
    "auto_accept_edits": "auto_accept_edits",
    "workspace_sandbox": "workspace_sandbox",
    "auto": "workspace_sandbox",
    "full_access": "full_access",
    "yolo": "full_access",
}

EXTENDED_SCHEMA: dict[str, dict[str, Any]] = {
    "models.hide_non_chat": {
        "category": "models", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Hide TTS, Whisper, embedding, and reranker models from chat model pickers.",
    },
    "providers.allow_subscription_failover": {
        "category": "providers", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Allow automatic failover across signed-in subscription pools (never to paid metered APIs).",
    },
    "behavior.mission": {
        "category": "agent_behavior", "scope": "global", "type": "string", "default": _DEFAULT_IDENTITY.mission,
        "restart_required": False, "sensitive": False,
        "description": "Primary mission statement guiding Jaeger's proactive and interactive decisions.",
    },
    "behavior.custom_instructions": {
        "category": "agent_behavior", "scope": "global", "type": "string", "default": "",
        "restart_required": False, "sensitive": False,
        "description": "Standing owner working-style instructions injected into Jaeger's identity layer.",
    },
    "personality.ai_name": {
        "category": "personalities", "scope": "global", "type": "string", "default": "Jaeger",
        "restart_required": False, "sensitive": False,
        "description": "Configured display name for the primary Jaeger agent.",
    },
    "personality.style": {
        "category": "personalities", "scope": "global", "type": "string", "default": _DEFAULT_IDENTITY.personality,
        "restart_required": False, "sensitive": False,
        "description": "Conversational tone and persona style descriptor.",
    },
    "personality.active_character_id": {
        "category": "personalities", "scope": "global", "type": "string", "default": "default",
        "restart_required": False, "sensitive": False,
        "description": "Active character card ID ('default' for standard Jaeger identity).",
    },
    "memory.chat_recall": {
        "category": "memory", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Automatically recall relevant learned lessons during owner chat turns.",
    },
    "memory.turn_reflection": {
        "category": "memory", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Distill durable lessons after substantive owner turns.",
    },
    "memory.soul_learning": {
        "category": "memory", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Project adaptive companion working-style traits in AwakeRepository.",
    },
    "memory.project_scope": {
        "category": "memory", "scope": "global", "allowed_values": ["default", "project_only", "off"],
        "default": "default", "restart_required": False, "sensitive": False,
        "description": "Cross-project memory sharing scope ('default', 'project_only', or 'off').",
    },
    "context.session_execution_mode": {
        "category": "context_management", "scope": "session", "allowed_values": ["chat", "plan", "agent"],
        "default": "agent", "restart_required": False, "sensitive": False,
        "description": "Execution mode for the current conversation ('chat', 'plan', or 'agent').",
    },
    "context.session_privacy_scope": {
        "category": "context_management", "scope": "session", "allowed_values": ["default", "local_only"],
        "default": "default", "restart_required": False, "sensitive": False,
        "description": "Restrict this conversation strictly to on-device local models ('local_only').",
    },
    "context.workspace_intelligence_enabled": {
        "category": "context_management", "scope": "session", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Include active Nexus workspace file/panel context in this conversation.",
    },
    "skills.session_index_enabled": {
        "category": "skills", "scope": "session", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Include the workspace and shared skills index in this conversation.",
    },
    "tools.module_watch_with_me": {
        "category": "tools", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable Watch With Me playback audio tap module.",
    },
    "tools.module_minecraft": {
        "category": "tools", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable optional Mineflayer Minecraft embodiment module.",
    },
    "mcp.enabled": {
        "category": "mcp_servers", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Enable configured external MCP servers and hot-reload tool exposure.",
    },
    "integrations.menubar_app_enabled": {
        "category": "integrations", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Enable native macOS Menu Bar companion surface.",
    },
    "integrations.webui_surface_enabled": {
        "category": "integrations", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Enable Nexus & Studio browser/desktop WebUI surface.",
    },
    "automation.initiative_enabled": {
        "category": "automation", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Allow proactive background initiative actions in InitiativeEngine.",
    },
    "scheduling.auto_goal_mode": {
        "category": "scheduling", "scope": "global",
        "allowed_values": ["proactive", "balanced", "conservative", "manual"],
        "default": "balanced", "restart_required": False, "sensitive": False,
        "description": "Autonomous goal scheduling cadence in InitiativeEngine.",
    },
    "scheduling.cooldown_seconds": {
        "category": "scheduling", "scope": "global", "type": "integer", "range": [60, 86400],
        "default": 900, "restart_required": False, "sensitive": False,
        "description": "Minimum cooldown in seconds between autonomous initiative runs (60-86400).",
    },
    "accessibility.companion_motion": {
        "category": "accessibility", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Allow ambient companion motion animations in AwakeRepository.",
    },
    "voice.voice_id": {
        "category": "voice", "scope": "global", "type": "string", "default": "default",
        "restart_required": False, "sensitive": False,
        "description": "Preferred TTS voice identifier in IdentityStore.",
    },
    "voice.duplex_voice": {
        "category": "voice", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable experimental full-duplex conversational turn-taking policy.",
    },
    "microphone.enabled": {
        "category": "microphone", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive_when": True,
        "description": "Allow local microphone capture (enabling requires owner confirmation).",
    },
    "microphone.speaker_identification": {
        "category": "microphone", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable local speaker diarization hints (never used for authentication).",
    },
    "audio_output.voice_duplex_module": {
        "category": "audio_output", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable Full-Duplex Voice module (AVAudioEngine AEC + clause-streaming TTS).",
    },
    "camera.enabled": {
        "category": "camera", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive_when": True,
        "description": "Allow local camera perception frames (enabling requires owner confirmation).",
    },
    "camera.rolling_buffer_seconds": {
        "category": "camera", "scope": "global", "type": "integer", "range": [5, 30], "default": 15,
        "restart_required": False, "sensitive": False,
        "description": "Hard-pruned camera rolling frame buffer duration in seconds (5-30).",
    },
    "camera.continuous_perception": {
        "category": "camera", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive_when": True,
        "description": "Enable continuous background visual perception (enabling requires owner confirmation).",
    },
    "camera.live_vision_module": {
        "category": "camera", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable Live Vision scene perception module.",
    },
    "camera.people_recognition_module": {
        "category": "camera", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable local People Recognition module.",
    },
    "hardware.camera_gimbal_enabled": {
        "category": "hardware", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable physical PTZ gimbal embodiment module.",
    },
    "hardware.stream_deck_enabled": {
        "category": "hardware", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Enable Elgato Stream Deck physical controller module.",
    },
    "hardware.headlights_enabled": {
        "category": "hardware", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable Droid Headlights desk-lamp embodiment module.",
    },
    "privacy.local_first": {
        "category": "privacy", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive_when": False,
        "description": "Prefer local processing for personal context (disabling requires owner confirmation).",
    },
    "privacy.raw_media_local_only": {
        "category": "privacy", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive_when": False,
        "description": "Keep raw camera/microphone frames strictly on-device (disabling requires owner confirmation).",
    },
    "security.direct_chat": {
        "category": "security", "scope": "global", "type": "boolean", "default": True,
        "restart_required": False, "sensitive": False,
        "description": "Answer legitimate technical/security owner questions directly without boilerplate.",
    },
    "security.owner_autonomy": {
        "category": "security", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive_when": True,
        "description": "Allow pre-authorized routine owner workflows (enabling requires owner confirmation).",
    },
    "permissions.approval_mode": {
        "category": "permissions", "scope": "global",
        "allowed_values": ["ask_on_write", "auto_accept_edits", "workspace_sandbox", "full_access"],
        "default": "workspace_sandbox", "restart_required": False, "sensitive_when": "relaxed",
        "description": "Live tool approval & sandbox policy (relaxing requires owner confirmation).",
    },
    "permissions.auto_review_enabled": {
        "category": "permissions", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive_when": True,
        "description": "Enable local JEV Auto-review for bounded workspace actions (enabling requires confirmation).",
    },
    "remote_access.diagnostics_token_enabled": {
        "category": "remote_access", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive_when": True,
        "description": "Provision scoped read-only diagnostics token (`diagnostics:read`) without exposing token value.",
    },
    "remote_access.lan_read_only": {
        "category": "remote_access", "scope": "global", "type": "boolean", "default": False,
        "restart_required": True, "sensitive_when": True,
        "description": "Allow private LAN/Tailscale read-only connections on next Gateway restart (requires confirmation).",
    },
    "resource_limits.memory_cap_gb": {
        "category": "resource_limits", "scope": "global", "type": "number", "range": [8.0, 32.0],
        "default": 24.0, "restart_required": False, "sensitive": False,
        "description": "Maximum unified RAM budget (GiB) reserved for resident local heavy models.",
    },
    "resource_limits.low_power": {
        "category": "resource_limits", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Enable AwakeRepository low-power idle budget.",
    },
    "developer.journal_work": {
        "category": "developer", "scope": "global", "type": "boolean", "default": False,
        "restart_required": False, "sensitive": False,
        "description": "Record privacy-safe turn execution links in AwakeRepository work journal.",
    },
    "developer.portable_core": {
        "category": "developer", "scope": "global", "type": "boolean", "default": False,
        "restart_required": True, "sensitive": False,
        "description": "Boot Gateway in lightweight portable-core mode on next restart.",
    },
}


def _read_json_file(path: Path, defaults: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(defaults)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping):
                out.update(raw)
        except (OSError, ValueError):
            logger.debug("Could not read JSON settings file %s", path, exc_info=True)
    return out


def _write_json_file(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as fp:
        json.dump(dict(payload), fp, indent=2)
        fp.write("\n")
        tmp = fp.name
    os.replace(tmp, path)


def load_startup_settings(state_dir: Path | None) -> dict[str, Any]:
    defaults = {"lan_read_only": False, "portable_core": False}
    if state_dir is None:
        return defaults
    return _read_json_file(Path(state_dir) / "startup_settings.json", defaults)


def _resolve_modules_registry(rt: Any, state_dir: Path) -> ModuleToggleRegistry:
    mods = getattr(rt, "modules", None)
    if mods is not None and hasattr(mods, "snapshot") and hasattr(mods, "update_many"):
        return mods
    return ModuleToggleRegistry(state_dir)


def _resolve_initiative_engine(rt: Any, state_dir: Path) -> InitiativeEngine:
    eng = getattr(rt, "initiative", None)
    if eng is not None and hasattr(eng, "get_config") and hasattr(eng, "update_config"):
        return eng
    return InitiativeEngine(state_dir)


def read_extended_snapshot(rt: Any, session_id: str) -> dict[str, Any]:
    """Read current values of all extended settings categories from their authoritative stores."""
    state_dir = Path(getattr(rt, "state_dir", Path.home() / ".jaeger"))
    vis = load_model_visibility(state_dir)
    perc = load_perception_policy(state_dir / "perception_policy.json")
    exp = perc.get("experimental_features") if isinstance(perc.get("experimental_features"), Mapping) else {}
    startup_cfg = load_startup_settings(state_dir)

    ident_obj: Any = _DEFAULT_IDENTITY
    try:
        ident_store = getattr(rt, "identity", None)
        if ident_store is not None and hasattr(ident_store, "get"):
            ident_obj = ident_store.get()
    except (OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("IdentityStore read skipped; using defaults", exc_info=True)

    awake_chat: dict[str, Any] = {}
    try:
        awake = getattr(getattr(rt, "store", None), "awake", None)
        if awake is not None and hasattr(awake, "chat_settings"):
            awake_chat = dict(awake.chat_settings() or {})
    except (OSError, sqlite3.Error, ValueError, RuntimeError, AttributeError):
        logger.debug("AwakeRepository read skipped; using defaults", exc_info=True)

    sess_meta: dict[str, Any] = {}
    try:
        if hasattr(rt.store, "get_session"):
            srow = rt.store.get_session(session_id)
            if isinstance(srow, Mapping) and isinstance(srow.get("metadata"), Mapping):
                sess_meta = dict(srow["metadata"])
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        logger.debug("Session metadata read skipped for %s", session_id, exc_info=True)

    if hasattr(rt, "_session_modes") and hasattr(rt, "_agent_mode"):
        exec_mode = get_effective_session_mode(rt, session_id).value
    else:
        exec_mode = str(sess_meta.get("execution_mode") or "agent")

    disabled_ctx = set(session_disabled_context_ids(state_dir, session_id))
    mem_tx = _read_json_file(state_dir / "memory_transparency_config.json", {"project_memory_scope": "default"})

    mod_map: dict[str, bool] = {spec_id: spec.default_enabled for spec_id, spec in MODULE_SPECS.items()}
    try:
        ms = _resolve_modules_registry(rt, state_dir).snapshot() or {}
        if isinstance(ms.get("modules"), Mapping):
            for k, v in ms["modules"].items():
                mod_map[str(k)] = bool(v.get("enabled")) if isinstance(v, Mapping) else bool(v)
    except (OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("ModuleToggleRegistry snapshot skipped", exc_info=True)

    init_cfg: dict[str, Any] = {"enabled": True, "auto_goal_mode": "balanced", "cooldown_s": 900.0}
    try:
        init_cfg = _resolve_initiative_engine(rt, state_dir).get_config()
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        logger.debug("InitiativeEngine config read skipped", exc_info=True)

    allow_sub_failover = bool(
        _read_json_file(state_dir / "plan_access_policy.json", {"allow_subscription_failover": True}).get(
            "allow_subscription_failover", True
        )
    )
    try:
        mgr = getattr(getattr(rt, "plan_access", None), "manager", None)
        if mgr is not None and hasattr(mgr, "get_policy"):
            allow_sub_failover = bool(mgr.get_policy().get("allow_subscription_failover", allow_sub_failover))
    except (OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("PlanAccess policy read skipped", exc_info=True)

    direct_chat = True
    owner_autonomy = False
    try:
        grants = getattr(rt, "authorized_grants", None)
        if grants is not None and hasattr(grants, "get_settings"):
            gs = grants.get_settings()
            direct_chat = bool(getattr(gs, "direct_chat", True))
            owner_autonomy = bool(getattr(gs, "owner_autonomy", False))
    except (OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("AuthorizedGrantStore read skipped", exc_info=True)

    raw_mode = str(getattr(getattr(rt, "_autonomy_mode", None), "value", "") or "")
    parsed_mode = parse_autonomy_mode(raw_mode)
    effective_autonomy = parsed_mode.value if parsed_mode is not None else load_autonomy_mode(rt).value
    auto_review_enabled = bool(get_auto_review_config(rt).get("enabled", False))

    gov_cap = 24.0
    gov = getattr(rt, "governor", None)
    if gov is not None and hasattr(gov, "_memory_cap_gb"):
        try:
            gov_cap = float(gov._memory_cap_gb)  # noqa: SLF001
        except (TypeError, ValueError):
            gov_cap = 24.0

    out: dict[str, Any] = {
        "models.hide_non_chat": bool(vis.get("hide_non_chat", True)),
        "providers.allow_subscription_failover": allow_sub_failover,
        "behavior.mission": str(getattr(ident_obj, "mission", "") or ""),
        "behavior.custom_instructions": str(getattr(ident_obj, "custom_instructions", "") or ""),
        "personality.ai_name": str(getattr(ident_obj, "ai_name", "Jaeger") or "Jaeger"),
        "personality.style": str(getattr(ident_obj, "personality", _DEFAULT_IDENTITY.personality) or ""),
        "personality.active_character_id": str(getattr(ident_obj, "active_character_id", None) or "default"),
        "memory.project_scope": str(mem_tx.get("project_memory_scope") or "default"),
        "context.session_execution_mode": exec_mode,
        "context.session_privacy_scope": str(
            sess_meta.get("privacy_scope") or ("local_only" if sess_meta.get("local_only") else "default")
        ),
        "context.workspace_intelligence_enabled": "workspace:intelligence" not in disabled_ctx,
        "skills.session_index_enabled": "skills:index" not in disabled_ctx,
        "mcp.enabled": is_mcp_globally_enabled(state_dir),
        "automation.initiative_enabled": bool(init_cfg.get("enabled", True)),
        "scheduling.auto_goal_mode": str(init_cfg.get("auto_goal_mode") or "balanced"),
        "scheduling.cooldown_seconds": int(round(float(init_cfg.get("cooldown_s") or 900.0))),
        "voice.voice_id": str(getattr(ident_obj, "voice_id", "default") or "default"),
        "voice.duplex_voice": bool((exp.get("duplex_voice") or {}).get("enabled", False)),
        "microphone.enabled": bool(perc.get("microphone_enabled", False)),
        "microphone.speaker_identification": bool((exp.get("speaker_identification") or {}).get("enabled", False)),
        "camera.enabled": bool(perc.get("camera_enabled", False)),
        "camera.rolling_buffer_seconds": int(perc.get("rolling_buffer_seconds", 15)),
        "camera.continuous_perception": bool((exp.get("continuous_perception") or {}).get("enabled", False)),
        "privacy.local_first": bool(getattr(ident_obj, "privacy_local_first", True)),
        "privacy.raw_media_local_only": bool(perc.get("raw_media_local_only", True)),
        "security.direct_chat": direct_chat,
        "security.owner_autonomy": owner_autonomy,
        "permissions.approval_mode": effective_autonomy,
        "permissions.auto_review_enabled": auto_review_enabled,
        "remote_access.diagnostics_token_enabled": diagnostics_token_path(state_dir).is_file(),
        "remote_access.lan_read_only": bool(startup_cfg.get("lan_read_only", False)),
        "resource_limits.memory_cap_gb": round(gov_cap, 2),
        "developer.portable_core": bool(startup_cfg.get("portable_core", getattr(rt, "portable_core", False))),
    }
    for ext_key, awake_key in _AWAKE_SETTING_MAP.items():
        out[ext_key] = bool(awake_chat.get(awake_key, EXTENDED_SCHEMA[ext_key]["default"]))
    for ext_key, mod_id in _MODULE_SETTING_MAP.items():
        out[ext_key] = bool(mod_map.get(mod_id, MODULE_SPECS[mod_id].default_enabled))
    return out


def validate_extended_value(key: str, val: Any) -> tuple[bool, Any, str]:
    spec = EXTENDED_SCHEMA.get(key)
    if spec is None:
        return False, None, f"Unknown setting {key!r}"
    if key == "permissions.approval_mode":
        norm = _APPROVAL_MODE_ALIASES.get(str(val or "").strip().lower()) if isinstance(val, str) else None
        if norm is None:
            return False, None, f"{key} must be one of {spec['allowed_values']}"
        return True, norm, ""
    if "allowed_values" in spec:
        allowed = spec["allowed_values"]
        if not isinstance(val, str) or val.strip().lower() not in allowed:
            return False, None, f"{key} must be one of {allowed}"
        return True, val.strip().lower(), ""
    stype = spec.get("type")
    if stype == "boolean":
        if type(val) is not bool:
            return False, None, f"{key} must be a boolean (true or false)"
        return True, val, ""
    if stype == "integer":
        lo, hi = spec.get("range", [0, 100000])
        if type(val) is not int or not (lo <= val <= hi):
            return False, None, f"{key} must be an integer between {lo} and {hi}"
        return True, val, ""
    if stype == "number":
        lo_f, hi_f = spec.get("range", [0.0, 100000.0])
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return False, None, f"{key} must be a number between {lo_f} and {hi_f}"
        fval = float(val)
        if not (lo_f <= fval <= hi_f):
            return False, None, f"{key} must be between {lo_f} and {hi_f}"
        return True, round(fval, 2), ""
    if not isinstance(val, str):
        return False, None, f"{key} must be a string"
    return True, val.strip(), ""


def detect_extended_sensitive_changes(current_ext: Mapping[str, Any], patch: Mapping[str, Any]) -> list[str]:
    hits: list[str] = []
    for enable_key in (
        "microphone.enabled",
        "camera.enabled",
        "camera.continuous_perception",
        "security.owner_autonomy",
        "permissions.auto_review_enabled",
        "remote_access.diagnostics_token_enabled",
        "remote_access.lan_read_only",
    ):
        if enable_key in patch and patch[enable_key] is True and not current_ext.get(enable_key, False):
            hits.append(f"{enable_key}=true")
    for disable_key in ("privacy.local_first", "privacy.raw_media_local_only"):
        if disable_key in patch and patch[disable_key] is False and current_ext.get(disable_key, True):
            hits.append(f"{disable_key}=false (relaxes local privacy protection)")
    if "permissions.approval_mode" in patch:
        rank = {"ask_on_write": 0, "auto_accept_edits": 1, "workspace_sandbox": 2, "full_access": 3}
        cur_m = str(current_ext.get("permissions.approval_mode") or "workspace_sandbox")
        new_m = str(patch["permissions.approval_mode"])
        if rank.get(new_m, 0) > rank.get(cur_m, 0):
            hits.append(f"permissions.approval_mode: {cur_m} -> {new_m} (relaxes approval boundary)")
    return hits


def _apply_awake_updates(rt: Any, updates: Mapping[str, Any]) -> None:
    awake = getattr(getattr(rt, "store", None), "awake", None)
    if awake is None:
        return
    if hasattr(awake, "apply") and hasattr(awake, "snapshot"):
        snap = awake.snapshot()
        if snap.get("saved_custom") is not None:
            snap = awake.apply({
                "action": "custom",
                "revision": int(snap["revision"]),
                "operation_id": str(uuid.uuid4()),
            })
        awake.apply({
            "action": "configure",
            "revision": int(snap["revision"]),
            "operation_id": str(uuid.uuid4()),
            "settings": dict(updates),
        })
    elif hasattr(awake, "update_chat_settings"):
        awake.update_chat_settings(**updates)


def _apply_perception_patch(state_dir: Path, patch: Mapping[str, Any]) -> None:
    perc_keys = {
        "microphone.enabled",
        "microphone.speaker_identification",
        "voice.duplex_voice",
        "camera.enabled",
        "camera.rolling_buffer_seconds",
        "camera.continuous_perception",
        "privacy.raw_media_local_only",
    }
    if not perc_keys.intersection(patch):
        return
    p_path = state_dir / "perception_policy.json"
    perc = load_perception_policy(p_path)
    for src, dst in (
        ("microphone.enabled", "microphone_enabled"),
        ("camera.enabled", "camera_enabled"),
        ("camera.rolling_buffer_seconds", "rolling_buffer_seconds"),
        ("privacy.raw_media_local_only", "raw_media_local_only"),
    ):
        if src in patch:
            perc[dst] = patch[src]
    exp = perc.setdefault("experimental_features", {})
    for src, exp_name in (
        ("voice.duplex_voice", "duplex_voice"),
        ("microphone.speaker_identification", "speaker_identification"),
        ("camera.continuous_perception", "continuous_perception"),
    ):
        if src in patch:
            exp.setdefault(exp_name, {"experimental": True})["enabled"] = patch[src]
    perc["voice_face_auth_allowed"] = False
    save_perception_policy(p_path, perc)


def apply_extended_patch(rt: Any, session_id: str, patch: Mapping[str, Any]) -> list[str]:
    """Persist validated extended settings into their authoritative stores; return restart-bound keys."""
    if not patch:
        return []
    state_dir = Path(getattr(rt, "state_dir", Path.home() / ".jaeger"))
    restart_keys = [k for k in patch if EXTENDED_SCHEMA.get(k, {}).get("restart_required")]

    if "models.hide_non_chat" in patch:
        save_model_visibility(state_dir, {"hide_non_chat": bool(patch["models.hide_non_chat"])})

    if "providers.allow_subscription_failover" in patch:
        val_failover = bool(patch["providers.allow_subscription_failover"])
        _write_json_file(state_dir / "plan_access_policy.json", {"allow_subscription_failover": val_failover})
        mgr = getattr(getattr(rt, "plan_access", None), "manager", None)
        if mgr is not None and hasattr(mgr, "update_policy"):
            mgr.update_policy(allow_subscription_failover=val_failover)

    ident_fields = {
        "behavior.mission": "mission",
        "behavior.custom_instructions": "custom_instructions",
        "personality.ai_name": "ai_name",
        "personality.style": "personality",
        "voice.voice_id": "voice_id",
        "privacy.local_first": "privacy_local_first",
    }
    ident_updates = {attr: patch[k] for k, attr in ident_fields.items() if k in patch}
    ident_store = getattr(rt, "identity", None)
    if ident_updates and ident_store is not None and hasattr(ident_store, "update"):
        ident_store.update(**ident_updates)
    if "personality.active_character_id" in patch and ident_store is not None:
        raw_cid = str(patch["personality.active_character_id"] or "").strip()
        target_cid = None if raw_cid in ("", "default") else raw_cid
        if hasattr(ident_store, "set_active_character"):
            ident_store.set_active_character(target_cid, allow_external=True)
        elif hasattr(ident_store, "update"):
            ident_store.update(active_character_id=raw_cid or "default")

    awake_updates = {dst: patch[src] for src, dst in _AWAKE_SETTING_MAP.items() if src in patch}
    if awake_updates:
        _apply_awake_updates(rt, awake_updates)

    if "memory.project_scope" in patch:
        scope_mode = str(patch["memory.project_scope"])
        tx_path = state_dir / "memory_transparency_config.json"
        cur_tx = _read_json_file(tx_path, {})
        cur_tx["project_memory_scope"] = scope_mode
        _write_json_file(tx_path, cur_tx)
        ws = str(getattr(rt, "workspace", "") or "").strip()
        if ws and getattr(rt, "memory", None) is not None and hasattr(rt.memory, "_connect"):
            from jaeger_memory.transparency import MemoryTransparencyService

            MemoryTransparencyService(
                memory_store=rt.memory,
                learning_store=getattr(rt, "learning", None),
                state_dir=state_dir,
            ).set_project_memory_scope(ws, scope_mode)

    sess_patch: dict[str, Any] = {}
    if "context.session_execution_mode" in patch:
        mode_str = str(patch["context.session_execution_mode"])
        sess_patch["execution_mode"] = mode_str
        if hasattr(rt, "_session_modes") and hasattr(rt, "_agent_mode") and hasattr(rt, "global_bus"):
            set_session_mode(rt, session_id, mode_str)
    if "context.session_privacy_scope" in patch:
        sess_patch["privacy_scope"] = patch["context.session_privacy_scope"]
        sess_patch["local_only"] = patch["context.session_privacy_scope"] == "local_only"
    if sess_patch and hasattr(rt.store, "patch_session_metadata"):
        rt.store.patch_session_metadata(session_id, sess_patch)

    if "skills.session_index_enabled" in patch or "context.workspace_intelligence_enabled" in patch:
        all_ov = _load_all_overrides(state_dir)
        s_entry = dict(all_ov.get(session_id) or {"disabled_ids": [], "attached_files": []})
        dis = set(s_entry.get("disabled_ids") or ())
        if "skills.session_index_enabled" in patch:
            dis.discard("skills:index") if patch["skills.session_index_enabled"] else dis.add("skills:index")
        if "context.workspace_intelligence_enabled" in patch:
            (
                dis.discard("workspace:intelligence")
                if patch["context.workspace_intelligence_enabled"]
                else dis.add("workspace:intelligence")
            )
        s_entry["disabled_ids"] = sorted(dis)
        all_ov[session_id] = s_entry
        _save_all_overrides(state_dir, all_ov)

    _apply_perception_patch(state_dir, patch)

    mod_updates = {m_id: bool(patch[k]) for k, m_id in _MODULE_SETTING_MAP.items() if k in patch}
    if mod_updates:
        _resolve_modules_registry(rt, state_dir).update_many(mod_updates)

    if "mcp.enabled" in patch:
        set_mcp_globally_enabled(rt, bool(patch["mcp.enabled"]))

    init_kwargs: dict[str, Any] = {}
    if "automation.initiative_enabled" in patch:
        init_kwargs["enabled"] = bool(patch["automation.initiative_enabled"])
    if "scheduling.auto_goal_mode" in patch:
        init_kwargs["auto_goal_mode"] = str(patch["scheduling.auto_goal_mode"])
    if "scheduling.cooldown_seconds" in patch:
        init_kwargs["cooldown_s"] = float(patch["scheduling.cooldown_seconds"])
    if init_kwargs:
        _resolve_initiative_engine(rt, state_dir).update_config(**init_kwargs)

    if "security.direct_chat" in patch or "security.owner_autonomy" in patch:
        grants = getattr(rt, "authorized_grants", None)
        if grants is not None and hasattr(grants, "update_settings"):
            kw = {
                dst: patch[src]
                for src, dst in (("security.direct_chat", "direct_chat"), ("security.owner_autonomy", "owner_autonomy"))
                if src in patch
            }
            grants.update_settings(**kw)

    if "permissions.approval_mode" in patch or "permissions.auto_review_enabled" in patch:
        target_mode = str(patch["permissions.approval_mode"]) if "permissions.approval_mode" in patch else None
        ar_patch = {"enabled": bool(patch["permissions.auto_review_enabled"])} if "permissions.auto_review_enabled" in patch else None
        res_mode = set_execution_mode(rt, target_mode, auto_review=ar_patch)
        if not res_mode.get("ok"):
            raise ValueError(str(res_mode.get("error") or "Could not update execution mode"))

    if "remote_access.diagnostics_token_enabled" in patch:
        if patch["remote_access.diagnostics_token_enabled"]:
            ensure_diagnostics_token(state_dir)
        else:
            diagnostics_token_path(state_dir).unlink(missing_ok=True)

    if "resource_limits.memory_cap_gb" in patch:
        gov = getattr(rt, "governor", None)
        if gov is not None and hasattr(gov, "_memory_cap_gb"):
            gov._memory_cap_gb = float(patch["resource_limits.memory_cap_gb"])  # noqa: SLF001

    if "remote_access.lan_read_only" in patch or "developer.portable_core" in patch:
        cur_startup = load_startup_settings(state_dir)
        if "remote_access.lan_read_only" in patch:
            cur_startup["lan_read_only"] = bool(patch["remote_access.lan_read_only"])
        if "developer.portable_core" in patch:
            cur_startup["portable_core"] = bool(patch["developer.portable_core"])
        _write_json_file(state_dir / "startup_settings.json", cur_startup)

    return restart_keys


__all__ = [
    "ENV_OVERRIDES_MAP",
    "EXTENDED_SCHEMA",
    "apply_extended_patch",
    "compare_snapshots",
    "detect_extended_sensitive_changes",
    "detect_setting_source",
    "inspect_capabilities_truth",
    "load_startup_settings",
    "read_extended_snapshot",
    "validate_extended_value",
]

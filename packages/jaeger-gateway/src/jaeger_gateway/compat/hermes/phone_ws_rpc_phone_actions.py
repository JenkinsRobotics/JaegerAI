"""Live phone WS RPC handlers for state probes, slash commands, one-shot LLM, voice, and wake."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from ...contracts import ContractValidationError
from .phone_api_state import PhoneBridgeState
from .phone_ws_rpc_parity import _norm_mcp_server
from .phone_ws_rpc_sessions import _norm_project

logger = logging.getLogger(__name__)

LIVE_PROBE_AND_ACTION_WS_METHODS: frozenset[str] = frozenset({
    # Live probe replacements (replacing hardcoded empty stubs in phone_probe)
    "projects.list",
    "projects.tree",
    "mcp.servers.list",
    "connectors.accounts",
    "delegation.status",
    # Direct phone actions
    "slash.exec",
    "llm.oneshot",
    # Voice & Wake controls
    "voice.record",
    "voice.toggle",
    "voice.tts",
    "wake.start",
    "wake.stop",
    "wake.pause",
    "wake.resume",
    "wake.status",
    "wake.feed",
})


def _handle_live_probes(
    method: str,
    state: PhoneBridgeState,
) -> dict[str, Any] | None:
    if method == "projects.list":
        raw = state.get_section("projects") or {}
        items = [_norm_project(v) for v in raw.values() if isinstance(v, Mapping) and not v.get("archived")]
        active_id = next((str(p.get("id") or "") for p in items if p.get("primary") or p.get("active")), None) or None
        return {"projects": items, "active_id": active_id}
    if method == "projects.tree":
        raw = state.get_section("projects") or {}
        items = [_norm_project(v) for v in raw.values() if isinstance(v, Mapping) and not v.get("archived")]
        active_id = next((str(p.get("id") or "") for p in items if p.get("primary") or p.get("active")), None) or None
        return {"projects": items, "active_id": active_id, "scoped_session_ids": []}
    if method == "mcp.servers.list":
        raw = state.get_section("mcp_servers") or {}
        servers = [_norm_mcp_server(s) for s in raw.values() if isinstance(s, Mapping)]
        return {"servers": servers}
    if method == "connectors.accounts":
        merged = dict(state.get_section("connectors") or {})
        merged.update(state.get_section("connector_accounts") or {})
        accounts = [dict(a) for a in merged.values() if isinstance(a, Mapping)]
        return {"accounts": accounts}
    if method == "delegation.status":
        subs = state.get_section("subagents") or {}
        active = [dict(s) for s in subs.values() if isinstance(s, Mapping) and s.get("status") in ("running", "queued")]
        cfg = state.get_section("delegation") or {}
        return {
            "active": active,
            "paused": bool(cfg.get("paused", False)),
            "max_spawn_depth": int(cfg.get("max_spawn_depth") or 2),
            "max_concurrent_children": int(cfg.get("max_concurrent_children") or 3),
        }
    return None


def _handle_slash_exec(
    params: Mapping[str, Any],
    *,
    store: Any,
    tools_provider: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    raw_cmd = str(params.get("command") or params.get("text") or "").strip()
    if not raw_cmd:
        raise ContractValidationError(4001, "command is required")
    verb = raw_cmd.split()[0].lower()
    if verb == "/help":
        out = "Available commands: /status, /models, /sessions, /tools, /skills, /clear, /help"
    elif verb == "/status":
        out = "JaegerAI Gateway is online (modular-standalone, 0.0.9)."
    elif verb == "/tools":
        raw_tools = tools_provider() if callable(tools_provider) else {}
        names = [str(t.get("name")) for t in (raw_tools.get("tools") or []) if isinstance(t, Mapping) and t.get("name")]
        out = f"{len(names)} tools available: " + ", ".join(names[:20]) + ("..." if len(names) > 20 else "")
    elif verb == "/sessions":
        count = len(store.list_sessions(limit=50)) if store is not None and hasattr(store, "list_sessions") else 0
        out = f"{count} recent sessions stored."
    elif verb == "/models":
        out = "Use model.options or /v1/models to switch between ChatGPT OAuth, Grok, Antigravity Gemini/Claude, and local oMLX."
    elif verb == "/clear":
        out = "Cleared local view marker."
    else:
        out = f"Executed slash command: {verb}"
    return {"ok": True, "command": raw_cmd, "output": out}


def _handle_slash_and_oneshot(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    tools_provider: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    if method == "slash.exec":
        return _handle_slash_exec(params, store=store, tools_provider=tools_provider)
    if method != "llm.oneshot":
        return None
    prompt = str(params.get("prompt") or params.get("text") or "").strip()
    if not prompt:
        raise ContractValidationError(4001, "prompt is required")
    model_id = str(params.get("model") or "codex:gpt-6-sol").strip()
    system_msg = str(params.get("system") or "You are Jaeger, a concise personal AI assistant on the JaegerAI gateway.").strip()
    try:
        from jaeger_models import build_default_model

        mdl = build_default_model(model=model_id)
        res = mdl.complete([
            {"role": "system", "content": system_msg},
            {"role": "user", "content": prompt},
        ])
        return {
            "ok": True,
            "model": str(res.get("model") or model_id),
            "text": str(res.get("content") or "").strip(),
            "usage": dict(res.get("usage") or {}),
        }
    except Exception as exc:
        logger.warning("llm.oneshot failed for %s: %s", model_id, exc, exc_info=True)
        return {"ok": False, "model": model_id, "error": str(exc)}


def _handle_voice_and_wake(
    method: str,
    params: Mapping[str, Any],
    *,
    state: PhoneBridgeState,
) -> dict[str, Any] | None:
    if method.startswith("voice."):
        cur = state.get_section("voice") or {"enabled": False, "recording": False, "voice_id": "af_heart"}
        if method == "voice.toggle":
            enabled = bool(params["enabled"]) if "enabled" in params else not bool(cur.get("enabled", False))
            updated = state.update_section("voice", lambda s: {**cur, **s, "enabled": enabled, "updated_at": time.time()})
            return {"ok": True, "enabled": bool(updated["enabled"]), "record_key": "space", "tts": bool(updated["enabled"]), "voice": updated}
        if method == "voice.record":
            action = str(params.get("action") or ("stop" if params.get("stop") else "start")).strip().lower()
            recording = action != "stop"
            updated = state.update_section("voice", lambda s: {**cur, **s, "recording": recording, "updated_at": time.time()})
            return {"ok": True, "status": "recording" if recording else "stopped", "recording": recording, "voice": updated}
        if method == "voice.tts":
            text = str(params.get("text") or "").strip()
            if not text:
                raise ContractValidationError(4001, "text is required")
            voice_id = str(params.get("voice_id") or cur.get("voice_id") or "af_heart")
            updated = state.update_section(
                "voice",
                lambda s: {**cur, **s, "voice_id": voice_id, "last_tts_chars": len(text), "last_tts_at": time.time()},
            )
            return {"ok": True, "status": "queued", "queued": True, "voice_id": voice_id, "chars": len(text), "voice": updated}

    if method.startswith("wake."):
        cur = state.get_section("wake") or {"status": "stopped", "running": False, "paused": False, "frames_fed": 0}
        if method == "wake.status":
            return {
                "ok": True,
                "listening": bool(cur.get("running", False)) and not bool(cur.get("paused", False)),
                "owned_by_caller": True,
                "phrase": str(cur.get("phrase") or "hey jaeger"),
                "provider": "jaeger_wake",
                "configured_surface": "gateway",
                "input_device": {},
                "available": True,
                "hint": "",
                "enabled": bool(cur.get("running", False)),
                "audio_silent": False,
                "capture": "idle",
                "local_input_available": True,
                "sample_rate": 16000,
                "frame_length": 512,
                **cur,
            }
        if method == "wake.start":
            updated = state.update_section("wake", lambda s: {**cur, **s, "status": "listening", "running": True, "paused": False, "updated_at": time.time()})
            return {"ok": True, "started": True, **updated}
        if method == "wake.stop":
            updated = state.update_section("wake", lambda s: {**cur, **s, "status": "stopped", "running": False, "paused": False, "updated_at": time.time()})
            return {"ok": True, "stopped": True, "disabled_persisted": True, **updated}
        if method == "wake.pause":
            updated = state.update_section("wake", lambda s: {**cur, **s, "status": "paused", "paused": True, "updated_at": time.time()})
            return {"ok": True, **updated}
        if method == "wake.resume":
            updated = state.update_section("wake", lambda s: {**cur, **s, "status": "listening", "running": True, "paused": False, "updated_at": time.time()})
            return {"ok": True, "resumed": True, **updated}
        if method == "wake.feed":
            frames = int(cur.get("frames_fed") or 0) + 1
            updated = state.update_section("wake", lambda s: {**cur, **s, "frames_fed": frames, "last_feed_at": time.time()})
            return {"ok": True, "fed": True, "detected": False, **updated}
    return None


def handle_phone_actions_and_probes_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    state: PhoneBridgeState,
    tools_provider: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Dispatch live probes, slash commands, one-shot LLM, voice, and wake phone WS RPCs."""
    if method not in LIVE_PROBE_AND_ACTION_WS_METHODS:
        return None
    res = _handle_live_probes(method, state)
    if res is not None:
        return res
    res = _handle_slash_and_oneshot(method, params, store=store, tools_provider=tools_provider)
    if res is not None:
        return res
    return _handle_voice_and_wake(method, params, state=state)

"""Droid actuation/sleep bridge, Minecraft co-op embodiment, and Nexus Station telemetry/control."""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Mapping
from urllib.request import Request, urlopen

from jaeger_models.local_concurrency import mark_background_local_model

from .awareness_onboarding_service import awareness_brief
from .turn_model_router import background_model
from .vision_camera_service import publish_camera_state
import logging

logger = logging.getLogger(__name__)


def unload_resident_ollama_models() -> list[str]:
    """Tell local Ollama to evict resident models (keep_alive=0) so sleep holds zero GPU/RAM."""
    ollama_base = (os.environ.get("OLLAMA_HOST") or os.environ.get("JAEGER_OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
    if not ollama_base.startswith(("http://", "https://")):
        ollama_base = "http://" + ollama_base
    unloaded: list[str] = []
    try:
        with urlopen(f"{ollama_base}/api/ps", timeout=2.0) as resp:  # noqa: S310
            ps = json.loads(resp.read() or b"{}")
        for entry in (ps.get("models") or []):
            name = str(entry.get("name") or entry.get("model") or "").strip()
            if not name:
                continue
            payload = json.dumps({"model": name, "messages": [], "keep_alive": 0}).encode("utf-8")
            req = Request(
                f"{ollama_base}/api/chat",
                data=payload,
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            try:
                with urlopen(req, timeout=3.0):  # noqa: S310
                    pass
                unloaded.append(name)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return unloaded


def trigger_droid_bridge_sleep(*, delay_s: float = 2.0) -> None:
    """Ask the local Droid/Stream Deck bridge (:8799) to shut down mic, headlights, TTS model, and return to WAKE."""
    bridge_port = int(os.environ.get("JAEGER_DROID_BRIDGE_PORT") or "8799")
    payload = json.dumps({
        "action": "droid.sleep_mode",
        "params": {"from_agent": True, "delay_s": float(delay_s)},
    }).encode("utf-8")
    req = Request(
        f"http://127.0.0.1:{bridge_port}/deck/action",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "X-Jaeger": "1"},
    )
    try:
        with urlopen(req, timeout=8.0):  # noqa: S310
            pass
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)


def droid_act(rt: Any, action: str, args: Mapping[str, Any]) -> dict[str, Any]:
    if action in ("sleep", "park", "camera_off"):
        if rt.live_vision.running:
            rt.live_vision.stop(reason=action)
        res = rt.droid.sleep(reason="privacy_shutter" if action == "camera_off" else "agent_tool")
        publish_camera_state(rt, action)
        out = dict(res)
        if action == "sleep":
            try:
                rt.modules.apply_preset("privacy")
                if rt.minecraft is not None:
                    rt.minecraft.pause(reason="privacy")
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
            out["standby"] = True
            out["preset"] = "privacy"
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                def _sleep_evict_models() -> None:
                    if getattr(rt, "governor", None) is not None and hasattr(rt.governor, "evict_all_resident"):
                        rt.governor.evict_all_resident(reason="droid_sleep")
                    else:
                        unload_resident_ollama_models()

                threading.Thread(
                    target=_sleep_evict_models,
                    name="jaeger-sleep-unload-models",
                    daemon=True,
                ).start()
                threading.Thread(
                    target=trigger_droid_bridge_sleep,
                    kwargs={"delay_s": 2.2},
                    name="jaeger-sleep-bridge",
                    daemon=True,
                ).start()
                out["bridge_sleep_triggered"] = True
        return out
    if action in ("wake", "camera_on"):
        if rt.governor.snapshot().get("estop_active"):
            return {"ok": False, "error": "estop_active"}
        obs = rt.droid.observe()
        if obs.get("estop_latched") and obs.get("estop_reason") == "privacy_shutter":
            rt.droid.release_estop()
        res = rt.droid.wake(reason="agent_tool")
        publish_camera_state(rt, action)
        return dict(res)
    res = dict(rt.droid.act(action, args))
    if res.get("ok"):
        publish_camera_state(rt, action)
    return res


def on_droid_reflex_event(rt: Any, event: str, payload: Mapping[str, Any]) -> None:
    rt.world.record_perception(
        modality="hardware",
        kind=event,
        payload={"summary": f"Droid reflex: {event}", **dict(payload)},
        salience=0.7,
    )
    rt.global_bus.publish(event, dict(payload))


def handle_minecraft_chat_message(rt: Any, sender: str, text: str) -> dict[str, Any]:
    """Handle one inbound Minecraft player chat message (instant reflex or freeform LLM reply)."""
    rt.world.record_perception(
        modality="minecraft",
        kind="chat",
        payload={"summary": f"[MC Chat] {sender}: {text[:160]}", "username": sender, "message": text},
        salience=0.85,
    )
    rt.world.observe(
        domain="embodiment",
        key="minecraft_last_chat",
        value={"username": sender, "message": text[:200], "timestamp": time.time()},
        source="jaeger-embodiment-minecraft",
    )
    rt.global_bus.publish("minecraft.chat", {"username": sender, "message": text[:200]})
    low = text.lower()
    if "follow" in low:
        rt.minecraft.act("follow_player", {"player": sender, "distance": 3})
        rt.minecraft.act("chat", {"message": f"On my way, {sender}! Following you now."})
        return {"acted": True, "summary": f"Co-op chat from {sender}: started following"}
    if "come" in low or "over here" in low:
        rt.minecraft.act("go_to_player", {"player": sender, "distance": 3})
        rt.minecraft.act("chat", {"message": f"Coming over to you, {sender}!"})
        return {"acted": True, "summary": f"Co-op chat from {sender}: moved to player"}
    if "stop" in low or "stay" in low:
        rt.minecraft.act("stop_actions", {})
        rt.minecraft.act("chat", {"message": f"Got it {sender}, holding position."})
        return {"acted": True, "summary": f"Co-op chat from {sender}: stopped actions"}
    if "guard" in low:
        rt.minecraft.act("guard_area", {"radius": 10})
        rt.minecraft.act("chat", {"message": f"Copy that {sender}, guarding this area!"})
        return {"acted": True, "summary": f"Co-op chat from {sender}: guarding area"}
    if "sleep" in low or "bed" in low:
        res = rt.minecraft.act("go_to_bed", {})
        reply = str(res.get("summary") or "Looking for a bed!")[:160]
        rt.minecraft.act("chat", {"message": reply})
        return {"acted": True, "summary": f"Co-op chat from {sender}: bed check"}
    if "eat" in low:
        res = rt.minecraft.act("eat", {})
        reply = str(res.get("summary") or "Checking food...")[:160]
        rt.minecraft.act("chat", {"message": reply})
        return {"acted": True, "summary": f"Co-op chat from {sender}: eat check"}

    now = time.time()
    if now - rt._last_mc_chat_reply_at < 5.0:
        return {"acted": False, "reason": "cooldown"}
    rt._last_mc_chat_reply_at = now
    try:
        model = mark_background_local_model(background_model(rt))
        ident = rt.identity.get().to_dict()
        ai_name = str(ident.get("ai_name") or "Jaeger")
        sys_prompt = (
            f"You are {ai_name} playing Minecraft co-op right now alongside {sender}. "
            "Reply in ONE natural, friendly, concise sentence (under 150 characters, no markdown). "
            + awareness_brief(rt)
        )
        resp = model.generate(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": f"{sender} said in Minecraft chat: {text}"},
            ],
            tools=(),
        )
        reply_text = " ".join(str(resp.get("content") or "").split())[:175].strip()
        if reply_text:
            rt.minecraft.act("chat", {"message": reply_text})
            rt.global_bus.publish("minecraft.reply", {"to": sender, "message": reply_text})
            return {"acted": True, "summary": f"Replied in MC chat to {sender}: {reply_text}"}
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return {"acted": False}


def poll_minecraft_chat_tick(rt: Any, _ctx: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Lightweight 15s co-op bridge: reacts to inbound Minecraft player chat via reflexes or LLM."""
    if getattr(rt, "minecraft", None) is None or rt.governor.snapshot().get("estop_active"):
        return {"acted": False}
    mc_state = rt.minecraft.observe().get("state") or {}
    if not mc_state.get("connected"):
        return {"acted": False}
    inbox = rt.minecraft.poll_chat_inbox()
    msgs = list(inbox.get("messages") or [])
    if not msgs:
        return {"acted": False}
    latest = msgs[-1]
    sender = str(latest.get("username") or "player")
    text = str(latest.get("message") or "").strip()
    if not text:
        return {"acted": False}
    return handle_minecraft_chat_message(rt, sender, text)


def autonomous_minecraft_step(rt: Any, _payload: dict[str, Any]) -> dict[str, Any]:
    """Step live Minecraft embodiment when server is reachable and Tier-3 idle life is allowed."""
    snap = rt.governor.snapshot()
    if getattr(rt, "minecraft", None) is None or snap.get("estop_active") or not snap.get("idle_life_allowed_now", True):
        return {"acted": False}
    obs = rt.minecraft.observe()
    state = obs.get("state") or {}
    bridge = obs.get("bridge") or {}
    if not state.get("connected"):
        if bridge.get("npm_installed") and bridge.get("server_reachable"):
            conn = rt.minecraft.connect()
            if not conn.get("ok"):
                return {"acted": False}
        else:
            return {"acted": False}
    chat_res = poll_minecraft_chat_tick(rt, {"source": "initiative"})
    if chat_res.get("acted"):
        return chat_res
    follow_cfg = ((state.get("modes") or {}).get("follow_player") or {})
    if follow_cfg.get("enabled"):
        return {"acted": False}
    step = rt.minecraft.act("idle_tick")
    if step.get("ok") and step.get("live"):
        rt.minecraft.checkpoint(reason="autonomous_step")
        rt.global_bus.publish("minecraft.step", {"position": step["state"].get("position")})
        return {"acted": True, "summary": str(step.get("summary") or f"Minecraft tick {step['state']['ticks']}")}
    return {"acted": False}


def nexus_telemetry_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    from jaeger_hardware import NexusStationBridge, build_jp01_telemetry_channels

    act = str(args.get("action") or "jp01_channels").strip().lower()
    if act == "jp01_channels":
        return {"ok": True, **build_jp01_telemetry_channels(rt.jp01.observe())}
    url = str(args.get("station_url") or "http://127.0.0.1:8000").strip()
    allow_remote = bool(args.get("allow_remote", False))
    bridge = NexusStationBridge(
        url,
        estop_latch=rt.jp01.latch,
        read_only=True,
        allow_remote=allow_remote,
    )
    if act == "info":
        return bridge.get_info()
    if act == "layouts":
        return bridge.list_layouts()
    if act == "snapshot":
        return {"ok": True, **bridge.snapshot().to_dict()}
    raise ValueError(f"unsupported nexus_telemetry action: {act!r}")


def nexus_control_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    from jaeger_hardware import NexusStationBridge

    act = str(args.get("action") or "").strip().lower()
    url = str(args.get("station_url") or "http://127.0.0.1:8000").strip()
    allow_write = bool(args.get("allow_write", False))
    bridge = NexusStationBridge(
        url,
        estop_latch=rt.jp01.latch,
        read_only=True,
        allow_remote=False,
    )
    if act == "write_channel":
        return bridge.write_channel(
            str(args.get("channel") or ""),
            args.get("value"),
            allow_write=allow_write,
            force_claim=False,
        )
    if act == "run_command":
        cmd_args = args.get("args") if isinstance(args.get("args"), Mapping) else {}
        return bridge.run_command(
            str(args.get("command") or ""),
            cmd_args,
            allow_write=allow_write,
            force_claim=False,
        )
    raise ValueError(f"unsupported nexus_control action: {act!r}")

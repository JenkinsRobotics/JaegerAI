"""Headlights status lamp controller and Screen lifecycle/voice compatibility helpers for Nexus."""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from typing import Any

from .capture_indicator import HeadlightsController
import logging

logger = logging.getLogger(__name__)


def screen_wear(screen: Any, face_id: str, shell_mod: Any) -> dict[str, Any]:
    clean = (face_id or "jaeger").strip() or "jaeger"
    f = next((f for f in screen.config["faces"] if f["id"] == clean), None)
    screen.bridge.persona = None
    screen.bridge.character_id = clean
    screen.bridge.embodiment = (f.get("kind") if f is not None else "flat") or "flat"
    screen.config["worn"] = clean
    shell_mod.save(face=clean)
    try:
        screen.bridge.gw.call("POST", f"/v1/characters/{clean}/activate", timeout=2.0)
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return {"worn": clean}


def screen_live_config(screen: Any) -> dict[str, Any]:
    now = time.monotonic()
    ts, name = screen._identity_name_cache
    if now - ts > 10.0:
        try:
            st, data = screen.bridge.gw.call("GET", "/v1/identity", timeout=1.2)
            ai = str(((data.get("identity") or {}) if st == 200 and isinstance(data, dict) else {}).get("ai_name") or "").strip()
            if ai:
                name = ai
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        screen._identity_name_cache = (now, name)
    return {**screen.config, "name": name, "platform": "JaegerAI"}


def screen_health(screen: Any) -> dict[str, Any]:
    b, v = screen.bridge, screen.bridge.voice
    model = (b.report.get("agent") or {}).get("model")
    part = lambda k: (lambda r: f"{r.get('module') or ''} · {r.get('model')} ({r.get('compute')})" if r else None)((v.report or {}).get(k) if v else None)
    return {
        "ready": bool(b.ready),
        "brain": f"Jaeger Gateway{f' · {model}' if model else ''}" if b.ready else "Connecting to the Gateway…",
        "voice": part("voice") or (v.why if v else None),
        "hearing": part("hearing") or "Gateway /v1/droid/transcribe",
        "why": b.why,
        "session": b.session,
    }


def screen_voice_engines(screen: Any, shell_mod: Any) -> dict[str, Any]:
    v, saved = screen.bridge.voice, shell_mod.load()
    if v is None or not v.ready:
        return {"ok": False, "ready": False, "why": (v.why if v else "Voice worker disabled"), "saved": saved, "engines": []}
    return {"ok": True, "ready": True, "saved": saved, **(v.engines().get("voice") or {})}


def screen_set_voice_engine(screen: Any, shell_mod: Any, engine: str, *, voice: str | None = None, instruct: str | None = None, ref_audio: str | None = None, test_phrase: str = "") -> dict[str, Any]:
    v = screen.bridge.voice
    if v is None or not v.ready:
        raise RuntimeError(v.why if v else "Voice worker is not running.")
    res = v.set_engine(engine, voice=voice, instruct=instruct, ref_audio=ref_audio)
    rep = res.get("voice") or {}
    ce, cv, ci = str(rep.get("engine") or engine), str(rep.get("voice") or voice or "default"), str(rep.get("instruct") or instruct or "")
    shell_mod.save(voice_engine=ce, voice_id=cv, voice_instruct=ci)
    try:
        screen.bridge.gw.call("PUT", "/v1/identity", {"voice_engine": ce, "voice_id": cv}, timeout=2.0)
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    sample = (screen.host_duplex.speak_direct(test_phrase) if screen.host_duplex.running else screen.speak(test_phrase, voice=cv)) if test_phrase else None
    return {"ok": True, "voice": rep, "ms": res.get("ms"), "sample": sample}


def screen_active_voice_id(screen: Any, shell_mod: Any) -> str:
    cid = screen.bridge.character_id or screen.config.get("worn") or "jaeger"
    try:
        st, d = screen.bridge.gw.call("GET", "/v1/characters", timeout=2.0)
        if st == 200 and isinstance(d, dict):
            if cid == "jaeger" and (d.get("identity") or {}).get("voice_id"):
                return str(d["identity"]["voice_id"])
            for c in (d.get("characters") or []):
                if c.get("character_id") == cid and c.get("voice_id"):
                    return str(c["voice_id"])
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return str(shell_mod.load().get("voice_id") or "").strip() or str((next((f for f in screen.config.get("faces", []) if f.get("id") == cid), None) or {}).get("voice") or "default")


def screen_speak(screen: Any, text: str, *, voice: str | None = None, generation: int | None = None, engine: str | None = None, instruct: str | None = None) -> dict[str, Any]:
    if screen.cancel_scope.is_stale(generation):
        screen.cancel_scope.note_stale_drop()
        screen.live_metrics.record("stale_speech_dropped", stage="pre_tts", generation=generation)
        return {"ok": True, "cancelled": True, "rate": 24000, "pcm": "", "ms": 0, "generation": screen.cancel_scope.generation}
    v = screen.bridge.voice
    if v is None or not v.ready:
        raise RuntimeError((v.why or "Local neural voice is warming up — try again in a few seconds.") if v else "Local neural voice worker is not enabled.")
    chosen = (voice or "").strip() or screen.active_voice_id()
    res = v.say(text, voice=chosen, engine=engine, instruct=instruct)
    if screen.cancel_scope.is_stale(generation):
        screen.cancel_scope.note_stale_drop()
        screen.live_metrics.record("stale_speech_dropped", stage="post_tts", generation=generation)
        return {"ok": True, "cancelled": True, "rate": 24000, "pcm": "", "ms": 0, "generation": screen.cancel_scope.generation}
    screen.live_metrics.record("tts_ready", tts_first_audio_ms=res.get("ms"), chars=len(text), engine=res.get("engine"))
    return {
        "ok": True, "cancelled": False, "rate": res["rate"], "pcm": res["pcm"],
        "engine": res.get("engine"), "voice": res.get("voice", chosen), "ms": res.get("ms"),
        "generation": screen.cancel_scope.generation,
    }


def screen_transcribe(screen: Any, pcm_b64: str, wav_fn: Any) -> str:
    t0, v = time.monotonic(), screen.bridge.voice
    if v is not None and v.ready and (v.report or {}).get("hearing"):
        try:
            text = v.hear(pcm_b64).strip()
            screen.live_metrics.record("stt_done", stt_ms=round((time.monotonic() - t0) * 1000.0, 1), backend="voice_worker")
            return text
        except RuntimeError:
            logger.debug("Suppressed exception", exc_info=True)
    req = screen.bridge.gw._req("POST", "/v1/droid/transcribe?speaker_gate=0")
    req.data = wav_fn(base64.b64decode(pcm_b64))
    req.add_header("Content-Type", "audio/wav")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
            p = json.loads(r.read() or b"{}")
            text = str(p.get("transcript") or "").strip()
            screen.live_metrics.record("stt_done", stt_ms=round((time.monotonic() - t0) * 1000.0, 1), backend="gateway_whisper", notice=str(p.get("notice") or ""))
            return text
    except urllib.error.HTTPError as e:
        raise RuntimeError((json.loads(e.read() or b"{}") or {}).get("error") or f"hearing failed ({e.code})") from e


__all__ = [
    "HeadlightsController",
    "screen_active_voice_id",
    "screen_health",
    "screen_live_config",
    "screen_set_voice_engine",
    "screen_speak",
    "screen_transcribe",
    "screen_voice_engines",
    "screen_wear",
]

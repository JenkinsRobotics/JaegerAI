"""Headlights status lamp controller and Screen lifecycle/voice compatibility helpers for Nexus."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


class HeadlightsController:
    """Opt-in physical 'I'm Live' status lamp scoped strictly to the desk light plug."""

    def __init__(self) -> None:
        self.on_name = (os.environ.get("JAEGER_HEADLIGHTS_ON_SHORTCUT") or "Desk Light On").strip()
        self.off_name = (os.environ.get("JAEGER_HEADLIGHTS_OFF_SHORTCUT") or "Desk Light Off").strip()
        self.accessory = (os.environ.get("JAEGER_HEADLIGHTS_ACCESSORY") or "Computer").strip()
        self._lock = threading.Lock()
        self._probe_at = 0.0
        self._installed: dict[str, bool] = {self.on_name: False, self.off_name: False}
        self._homeclaw_cli: str = ""
        self._homeclaw_reachable: bool = False
        self.lit = False
        self.last_reason = ""
        self.last_error = ""

    def _find_homeclaw_cli(self) -> str:
        for cand in (shutil.which("homeclaw-cli"), "/usr/local/bin/homeclaw-cli", "/opt/homebrew/bin/homeclaw-cli"):
            if cand and Path(cand).is_file():
                return cand
        return ""

    def probe_shortcuts(self, *, force: bool = False) -> bool:
        now = time.monotonic()
        with self._lock:
            if not force and (now - self._probe_at) < 15.0:
                return bool(self._installed.get(self.on_name) and self._installed.get(self.off_name))
        found: set[str] = set()
        if sys.platform == "darwin" and shutil.which("shortcuts"):
            try:
                proc = subprocess.run(["shortcuts", "list"], capture_output=True, text=True, timeout=3.0, check=False)
                if proc.returncode == 0:
                    found = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
            except (OSError, subprocess.SubprocessError):
                pass
        hc_cli = self._find_homeclaw_cli() if sys.platform == "darwin" else ""
        hc_reach = False
        hc_lit: bool | None = None
        if hc_cli and self.accessory:
            try:
                proc = subprocess.run(
                    [hc_cli, "get", self.accessory, "--no-refresh", "--json"],
                    capture_output=True, text=True, timeout=4.0, check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
                    info = json.loads(proc.stdout)
                    hc_reach = bool(info.get("reachable"))
                    for svc in info.get("services") or []:
                        for ch in svc.get("characteristics") or []:
                            if ch.get("name") == "power":
                                hc_lit = str(ch.get("value")).lower() in ("true", "1", "on")
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
        with self._lock:
            self._probe_at = now
            self._installed = {self.on_name: self.on_name in found, self.off_name: self.off_name in found}
            self._homeclaw_cli = hc_cli
            self._homeclaw_reachable = hc_reach
            if hc_lit is not None and not (self._installed[self.on_name] and self._installed[self.off_name]):
                self.lit = hc_lit
            return bool(self._installed[self.on_name] and self._installed[self.off_name])

    def _active_backend(self) -> str:
        if self.probe_shortcuts():
            return "shortcuts"
        with self._lock:
            if self._homeclaw_cli:
                return "homeclaw"
        return "none"

    def is_ready(self) -> bool:
        if self.probe_shortcuts():
            return True
        with self._lock:
            return bool(self._homeclaw_cli and self._homeclaw_reachable)

    def set_power(self, on: bool, *, reason: str = "operator", estop_latched: bool = False) -> dict[str, Any]:
        if on and estop_latched:
            return {"ok": False, "error": "estop_active", "lit": self.lit}
        if self.probe_shortcuts():
            target = self.on_name if on else self.off_name
            try:
                proc = subprocess.run(["shortcuts", "run", target], capture_output=True, text=True, timeout=8.0, check=False)
            except (OSError, subprocess.SubprocessError) as exc:
                self.last_error = str(exc)
                return {"ok": False, "error": str(exc), "lit": self.lit}
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or f"shortcuts exited {proc.returncode}").strip()
                self.last_error = err
                return {"ok": False, "error": err, "lit": self.lit}
            self.lit = bool(on)
            self.last_reason = reason
            self.last_error = ""
            return {"ok": True, "backend": "shortcuts", "lit": self.lit, "shortcut": target, "reason": reason}

        with self._lock:
            hc_cli = self._homeclaw_cli
        if hc_cli and self.accessory:
            val = "true" if on else "false"
            try:
                proc = subprocess.run(
                    [hc_cli, "set", self.accessory, "power", val, "--json"],
                    capture_output=True, text=True, timeout=10.0, check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                self.last_error = str(exc)
                return {"ok": False, "backend": "homeclaw", "error": str(exc), "lit": self.lit}
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or f"homeclaw-cli exited {proc.returncode}").strip()
                self.last_error = err
                self.probe_shortcuts(force=True)
                return {"ok": False, "backend": "homeclaw", "accessory": self.accessory, "error": err, "lit": self.lit}
            self.lit = bool(on)
            self.last_reason = reason
            self.last_error = ""
            return {"ok": True, "backend": "homeclaw", "accessory": self.accessory, "lit": self.lit, "reason": reason}

        return {"ok": False, "error": "shortcuts_not_installed", "needed": [self.on_name, self.off_name], "lit": self.lit}

    def status(self, *, enabled: bool = False) -> dict[str, Any]:
        sc = self.probe_shortcuts()
        with self._lock:
            hc_cli = bool(self._homeclaw_cli)
            hc_reach = bool(self._homeclaw_reachable)
        backend = "shortcuts" if sc else ("homeclaw" if hc_cli else "none")
        return {
            "enabled": bool(enabled), "backend": backend, "ready": bool(sc or (hc_cli and hc_reach)),
            "shortcuts_installed": sc, "homeclaw_available": hc_cli, "homeclaw_reachable": hc_reach,
            "accessory": self.accessory, "lit": bool(self.lit),
            "on_shortcut": self.on_name, "off_shortcut": self.off_name,
            "last_reason": self.last_reason, "last_error": self.last_error,
        }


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
        pass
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
            pass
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
        pass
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
        pass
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
            pass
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

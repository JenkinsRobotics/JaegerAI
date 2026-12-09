"""Stream Deck button action dispatcher and detached app restart helper for Nexus compat."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .nexus_deck_service import audio_output_snapshot, autonomy_and_approvals_snapshot


def schedule_app_restart(*, reason: str = "estop") -> dict[str, Any]:
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("JAEGER_DISABLE_APP_RESTART") == "1":
        return {"scheduled": False, "reason": "test_environment"}
    app_bundle = next((p for p in (Path.home() / "Applications/Jaeger AI.app", Path("/Applications/Jaeger AI.app")) if p.is_dir()), None)
    app_str = str(app_bundle) if app_bundle is not None else ""
    repo_root = str(Path(__file__).resolve().parents[4])
    helper_code = (
        "import os, signal, socket, subprocess, sys, time\n"
        f"app = {app_str!r}\n"
        f"repo = {repo_root!r}\n"
        "my_pid = os.getpid()\n"
        "time.sleep(0.35)\n"
        "def port_open(p):\n"
        "    try:\n"
        "        with socket.create_connection(('127.0.0.1', p), timeout=0.25):\n"
        "            return True\n"
        "    except OSError:\n"
        "        return False\n"
        "def find_pids():\n"
        "    out = subprocess.run(['ps', '-ax', '-o', 'pid=,command='], capture_output=True, text=True).stdout\n"
        "    needles = ('Jaeger AI.app/Contents/MacOS/Jaeger AI', 'jaeger_ai.interfaces.studio', 'jaeger_ai.interfaces.nexus', 'jaeger_ai.core.gateway.server', 'jaeger_ai/interfaces/nexus/voice_worker.py')\n"
        "    pids = []\n"
        "    for line in out.splitlines():\n"
        "        parts = line.strip().split(None, 1)\n"
        "        if len(parts) != 2:\n"
        "            continue\n"
        "        try:\n"
        "            pid = int(parts[0])\n"
        "        except ValueError:\n"
        "            continue\n"
        "        if pid == my_pid:\n"
        "            continue\n"
        "        if any(n in parts[1] for n in needles):\n"
        "            pids.append(pid)\n"
        "    return pids\n"
        "if app:\n"
        "    subprocess.run(['/usr/bin/osascript', '-e', 'tell application \"Jaeger AI\" to quit'], capture_output=True, timeout=3)\n"
        "for pid in find_pids():\n"
        "    try: os.kill(pid, signal.SIGTERM)\n"
        "    except OSError: pass\n"
        "deadline = time.monotonic() + 5.0\n"
        "while time.monotonic() < deadline:\n"
        "    if not any(port_open(p) for p in (33418, 8798, 8799)) and not find_pids(): break\n"
        "    time.sleep(0.2)\n"
        "for pid in find_pids():\n"
        "    try: os.kill(pid, signal.SIGKILL)\n"
        "    except OSError: pass\n"
        "time.sleep(0.6)\n"
        "if app and os.path.isdir(app):\n"
        "    subprocess.Popen(['/usr/bin/open', '-n', '-a', app], start_new_session=True, close_fds=True)\n"
        "else:\n"
        "    subprocess.Popen([sys.executable, '-B', '-m', 'jaeger_ai.interfaces.nexus'], cwd=repo, start_new_session=True, close_fds=True)\n"
    )
    try:
        subprocess.Popen(
            [sys.executable, "-B", "-c", helper_code], start_new_session=True, close_fds=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        return {"scheduled": True, "reason": reason, "target": app_str or "module"}
    except OSError as exc:
        return {"scheduled": False, "reason": reason, "error": str(exc)}


def _wake_ritual(screen: Any, act: str, params: dict[str, Any]) -> dict[str, Any]:
    first_boot = bool(params.get("first_boot")) or act == "droid.first_boot"
    with_camera = bool(params.get("with_camera")) or act == "droid.first_boot"
    estop = bool(screen.deck_state().get("estop_latched"))
    try:
        payload = {"modules": {"voice_duplex": True, "camera_gimbal": True, "people_recognition": True}} if with_camera else {"preset": "voice"}
        screen.bridge.gw.call("POST", "/v1/system/modules", payload, timeout=3.0)
    except Exception:  # noqa: BLE001
        pass
    hl_res = screen.headlights.set_power(True, reason="droid.wake_ritual", estop_latched=estop) if screen._is_module_enabled("headlights", default=False) else None
    try:
        screen.bridge.gw.call("POST", "/v1/system/warm", {"keep_alive": "15m"}, timeout=1.5)
    except Exception:  # noqa: BLE001
        pass
    duplex_res = screen.host_duplex.start() if not screen.host_duplex.running else screen.host_duplex.status()
    screen.host_duplex.play_wake_chime()
    custom_line = str(params.get("prompt") or "").strip()
    if not with_camera:
        line = custom_line or "Hey, I'm here. What's on your mind?"
        return {"ok": True, "action": "droid.wake_ritual", "mode": "voice_chat", "line": line,
                "spoken": screen.host_duplex.speak_direct(line), "headlights": hl_res, "duplex": duplex_res}
    code_w, wake_d = screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "camera_on"}, timeout=6.0)
    if custom_line:
        screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "track_person", "enabled": True}, timeout=4.0)
        return {"ok": code_w == 200, "action": "droid.wake_ritual", "mode": "custom", "line": custom_line,
                "spoken": screen.host_duplex.speak_direct(custom_line), "wake": wake_d, "headlights": hl_res, "duplex": duplex_res}
    beat1 = "Hey... okay, I'm here. Give me a second to focus..."
    spoken_1 = screen.host_duplex.speak_direct(beat1)
    scan: dict[str, Any] = {"total_faces": 0, "known_names": [], "unknown_count": 0, "faces": []}
    for idx_pan, pan in enumerate((None, -18.0, 18.0, 0.0)):
        if pan is not None:
            screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "look_at", "pan_deg": pan, "tilt_deg": 2.0}, timeout=3.0)
            time.sleep(0.65)
        else:
            time.sleep(1.05 if idx_pan == 0 else 0.45)
        st_s, s_data = screen.bridge.gw.call("POST", "/v1/droid/people/scan", {"center_on_primary": True}, timeout=5.0)
        if st_s == 200 and isinstance(s_data, dict):
            scan = s_data
            if int(scan.get("total_faces") or 0) > 0:
                break
    screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "track_person", "enabled": True}, timeout=4.0)
    total_faces = int(scan.get("total_faces") or 0)
    known = [str(n) for n in (scan.get("known_names") or []) if str(n).strip()]
    unknown = int(scan.get("unknown_count") or 0)
    if total_faces == 0:
        beat2 = "Hmm... I'm looking around and I don't actually see anyone in frame yet. Where are you?"
    elif known and unknown == 0:
        beat2 = f"There you are, {known[0]}. How are you doing?" if len(known) == 1 else f"There you are — hey {', '.join(known[:-1])} and {known[-1]}. How are you all doing?"
    elif known and unknown > 0:
        beat2 = f"There you are, {known[0]}. Looks like you've got company — who's with you?" if unknown == 1 else f"There you are, {known[0]}. Looks like you've got {unknown} new faces with you — who's in the room?"
    elif total_faces == 1:
        beat2 = "There you are. How are you doing?"
    else:
        beat2 = f"There you all are — looks like {total_faces} of you in here. How are you doing? Who am I talking to first?"
    spoken_2 = screen.host_duplex.speak_direct(beat2)
    full_line = f"{beat1} {beat2}"
    try:
        sid = screen.bridge.session or "sess_jaeger_chat"
        screen.bridge.gw.call("POST", f"/v1/sessions/{sid}/messages", {
            "role": "assistant", "content": full_line,
            "metadata": {"source": "droid.wake_ritual", "room_scan": scan, "room_summary": str(scan.get("summary") or "").strip()},
        }, timeout=2.0)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": code_w == 200, "action": "droid.wake_ritual", "mode": "first_boot" if first_boot else "live_wake",
            "line": full_line, "beat1": beat1, "beat2": beat2, "scan": scan,
            "spoken": {"beat1": spoken_1, "beat2": spoken_2}, "wake": wake_d, "headlights": hl_res, "duplex": duplex_res}


def _estop_restart(screen: Any, params: dict[str, Any]) -> dict[str, Any]:
    for fn in (
        lambda: screen.host_duplex.running and screen.host_duplex.interrupt(defer_gateway=False),
        screen.host_duplex.stop,
        screen.watch_live.stop,
    ):
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass
    hl_res = None
    try:
        hl_res = screen.headlights.set_power(False, reason="estop")
    except Exception:  # noqa: BLE001
        pass
    for ep, body, to in (
        ("/v1/droid/live-vision/stop", {}, 2.5),
        ("/v1/droid/act", {"action": "camera_off"}, 4.0),
    ):
        try:
            screen.bridge.gw.call("POST", ep, body, timeout=to)
        except Exception:  # noqa: BLE001
            pass
    code, data = screen.bridge.gw.call("POST", "/v1/system/estop", {"active": True, "reason": str(params.get("reason") or "estop_reset")}, timeout=4.0)
    try:
        screen.bridge.gw.call("POST", "/v1/system/modules", {"preset": "privacy", "modules": {"minecraft": False}}, timeout=3.0)
    except Exception:  # noqa: BLE001
        pass
    if screen.native_deck is not None:
        try:
            screen.native_deck.stop()
        except Exception:  # noqa: BLE001
            pass
    want_restart = params.get("restart") is not False
    restart_info = schedule_app_restart(reason="estop") if want_restart else {"scheduled": False, "reason": "disabled_by_param"}
    return {"ok": code == 200 or bool(restart_info.get("scheduled")), "action": "estop.restart", "estop_latched": True,
            "standby_reset": True, "restarting": bool(restart_info.get("scheduled")), "restart": restart_info, "headlights": hl_res, "result": data}


def execute_deck_action(screen: Any, action: str, args: dict[str, Any] | None = None, *, shell_save_fn: Any = None) -> dict[str, Any]:
    act = (action or "").strip().lower()
    params = args if isinstance(args, dict) else {}
    save_fn = shell_save_fn or (lambda **_kw: None)
    if act not in ("estop.toggle", "estop", "system.status", "droid.sysmon"):
        if not screen._is_module_enabled("stream_deck", default=True):
            return {"ok": False, "error": "stream_deck_disabled", "action": act}
    if act in ("mode.cycle", "preset.cycle"):
        return {**screen.set_modules({"cycle_preset": True}), "action": "mode.cycle"}
    if act == "preset.apply":
        return {**screen.set_modules({"preset": str(params.get("preset") or "assistant")}), "action": "preset.apply"}
    if act in ("module.toggle", "module.set"):
        body: dict[str, Any] = {"module": str(params.get("module") or "").strip()}
        if "enabled" in params:
            body["enabled"] = bool(params["enabled"])
        return {**screen.set_modules(body), "action": act}
    if act in ("voice.interrupt", "interrupt", "stop"):
        if screen.host_duplex.running:
            return screen.host_duplex.interrupt()
        new_gen = screen.cancel_scope.cancel()
        screen.live_metrics.record("barge_in", generation=new_gen, trigger="stream_deck")
        return {"ok": True, "action": "voice.interrupt", "generation": new_gen, "bridge": screen.bridge.send({"op": "interrupt"})}
    if act in ("duplex.toggle", "host_duplex.toggle"):
        return screen.host_duplex.toggle()
    if act in ("duplex.start", "host_duplex.start"):
        return screen.host_duplex.start()
    if act in ("duplex.stop", "host_duplex.stop"):
        return screen.host_duplex.stop()
    if act in ("droid.look_now", "look", "what_holding"):
        prompt = str(params.get("prompt") or "What am I holding right now? Check your camera.").strip()
        return {"ok": True, "action": "droid.look_now", "prompt": prompt, "bridge": screen.bridge.send({"op": "text", "text": prompt})}
    if act in ("autonomy.cycle", "autonomy.set"):
        st = screen.deck_state()
        cur_lvl = int((st.get("autonomy") or {}).get("level") or 1)
        target_lvl = max(1, min(4, int(params["level"]))) if (act == "autonomy.set" and "level" in params) else ((cur_lvl % 4) + 1)
        cfg = {
            1: {"idle": False, "enabled": False, "auto_goal_mode": "off", "label": "PASSIVE"},
            2: {"idle": False, "enabled": True, "auto_goal_mode": "conservative", "label": "ASSIST"},
            3: {"idle": False, "enabled": True, "auto_goal_mode": "balanced", "label": "COPILOT"},
            4: {"idle": True, "enabled": True, "auto_goal_mode": "proactive", "label": "IDLE"},
        }[target_lvl]
        c1, d1 = screen.bridge.gw.call("POST", "/v1/system/idle-life", {"enabled": cfg["idle"]}, timeout=4.0)
        c2, d2 = screen.bridge.gw.call("POST", "/v1/cognition/autonomy", {"enabled": cfg["enabled"], "auto_goal_mode": cfg["auto_goal_mode"]}, timeout=4.0)
        screen._autonomy_cache = (0.0, {})
        auto_snap, ap_snap = autonomy_and_approvals_snapshot(screen, awake=bool(st.get("droid_awake")), estop=bool(st.get("estop_latched")), active_senses=int((st.get("autonomy") or {}).get("active_senses") or 0), force=True)
        return {"ok": (c1 == 200 or c2 == 200), "action": act, "level": target_lvl, "label": cfg["label"], "autonomy": auto_snap, "approvals": ap_snap, "idle_res": d1, "cog_res": d2}
    if act in ("approvals.approve_next", "approvals.deny_next"):
        decision = "deny" if act == "approvals.deny_next" else "approve"
        _, ap = screen.bridge.gw.call("GET", "/v1/approvals", timeout=2.0)
        items = ap.get("approvals") if isinstance(ap, dict) and isinstance(ap.get("approvals"), list) else []
        if not items:
            return {"ok": True, "action": act, "resolved": False, "pending_count": 0}
        aid = str((items[0] if isinstance(items[0], dict) else {}).get("approval_id") or (items[0] if isinstance(items[0], dict) else {}).get("id") or "").strip()
        if not aid:
            return {"ok": False, "action": act, "error": "approval_id missing"}
        code, data = screen.bridge.gw.call("POST", f"/v1/approvals/{aid}/resolve", {"decision": decision}, timeout=5.0)
        screen._autonomy_cache = (0.0, {})
        return {"ok": code == 200, "action": act, "resolved": code == 200, "approval_id": aid, "decision": decision, "result": data}
    if act in ("droid.eyes_cycle", "droid.eyes_set"):
        st = screen.deck_state()
        cur_mode = str(st.get("eyes_mode") or ("tracking" if (st.get("camera_awake") and st.get("tracking")) else ("fixed" if st.get("camera_awake") else "parked")))
        target_mode = str(params["mode"]).strip().lower() if (act == "droid.eyes_set" and params.get("mode")) else ("parked", "tracking", "fixed")[(("parked", "tracking", "fixed").index(cur_mode) + 1) % 3 if cur_mode in ("parked", "tracking", "fixed") else 1]
        if target_mode in ("tracking", "fixed"):
            c1, d1 = screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "camera_on"}, timeout=6.0)
            c2, d2 = screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "track_person", "enabled": target_mode == "tracking"}, timeout=6.0)
            return {"ok": c1 == 200 and c2 == 200, "action": act, "eyes_mode": target_mode, "camera": d1, "track": d2}
        c1, d1 = screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "track_person", "enabled": False}, timeout=6.0)
        c2, d2 = screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "camera_off"}, timeout=6.0)
        return {"ok": c2 == 200, "action": act, "eyes_mode": "parked", "track": d1, "camera": d2}
    if act in ("screen.toggle", "screen.set"):
        screen._screen_input_enabled = bool(params["enabled"]) if (act == "screen.set" and "enabled" in params) else (not bool(screen._screen_input_enabled))
        save_fn(screen_input_enabled=bool(screen._screen_input_enabled))
        return {"ok": True, "action": act, "screen_input_enabled": bool(screen._screen_input_enabled)}
    if act in ("audio.output_toggle", "audio.output_set"):
        try:
            from jaeger_droid import find_internal_speaker_device, list_coreaudio_devices, set_default_coreaudio_output
            info = list_coreaudio_devices()
            outputs = [d for d in (info.get("devices") or []) if isinstance(d, dict) and d.get("has_output")]
            if act == "audio.output_set" and params.get("device_id") is not None:
                target_id = int(params["device_id"])
            else:
                internal = find_internal_speaker_device(info)
                int_id = internal.get("id") if isinstance(internal, dict) else None
                physical_ext = [d for d in outputs if not d.get("is_virtual") and d.get("id") != int_id]
                if info.get("default_output") == int_id:
                    pick = next((d for d in physical_ext if any(k in str(d.get("name") or "").lower() for k in ("display", "monitor", "lg", "hdmi"))), None) or (physical_ext[0] if physical_ext else None)
                    target_id = int(pick["id"]) if pick else (int(int_id) if int_id is not None else None)
                else:
                    target_id = int(int_id) if int_id is not None else (int(physical_ext[0]["id"]) if physical_ext else None)
            if target_id is None:
                return {"ok": False, "action": act, "error": "No alternate audio output device found"}
            return {"ok": bool(set_default_coreaudio_output(target_id).get("ok")), "action": act, "audio_output": audio_output_snapshot(screen, force=True)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "action": act, "error": str(exc)}
    simple_droid = {
        "droid.camera_on": ("camera_on", {"action": "camera_on"}), "droid.wake": ("camera_on", {"action": "camera_on"}), "camera_on": ("camera_on", {"action": "camera_on"}),
        "droid.camera_off": ("camera_off", {"action": "camera_off"}), "droid.park": ("camera_off", {"action": "camera_off"}), "camera_off": ("camera_off", {"action": "camera_off"}),
        "droid.center": ("center", {"action": "center"}), "center": ("center", {"action": "center"}),
        "droid.look_left": ("look_left", {"action": "look_at", "pan_delta": -25.0}), "look_left": ("look_left", {"action": "look_at", "pan_delta": -25.0}),
        "droid.look_right": ("look_right", {"action": "look_at", "pan_delta": 25.0}), "look_right": ("look_right", {"action": "look_at", "pan_delta": 25.0}),
        "droid.look_around": ("look_around", {"action": "look_around"}), "look_around": ("look_around", {"action": "look_around"}),
    }
    if act in simple_droid:
        label, payload = simple_droid[act]
        code, data = screen.bridge.gw.call("POST", "/v1/droid/act", payload, timeout=6.0)
        return {"ok": code == 200, "action": label, "result": data}
    if act in ("droid.camera_toggle", "camera_toggle"):
        target = "camera_off" if screen.deck_state().get("camera_awake") else "camera_on"
        code, data = screen.bridge.gw.call("POST", "/v1/droid/act", {"action": target}, timeout=6.0)
        return {"ok": code == 200, "action": target, "result": data}
    if act in ("droid.track_toggle", "track_toggle"):
        enabled = not bool(screen.deck_state().get("tracking"))
        code, data = screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "track_person", "enabled": enabled}, timeout=6.0)
        return {"ok": code == 200, "action": "track_person", "enabled": enabled, "result": data}
    if act in ("deck.settings", "deck.brightness"):
        if screen.native_deck is None:
            return {"ok": False, "error": "native_deck_unavailable"}
        allowed_keys = ("awake_brightness", "idle_brightness", "quiet_brightness", "wallpaper_path", "wallpaper_mode", "standby_mode", "slideshow_interval_s", "wallpaper_gallery", "key_layout")
        allowed = {k: params[k] for k in allowed_keys if k in params}
        if params.get("reset_key_layout"):
            from jaeger_hardware import DEFAULT_KEY_LAYOUT
            allowed["key_layout"] = list(DEFAULT_KEY_LAYOUT)
        if "wallpaper_mode" in allowed and str(allowed["wallpaper_mode"]).strip().lower() in ("auto", "on", "off"):
            screen._deck_wallpaper_mode = str(allowed["wallpaper_mode"]).strip().lower()
            save_fn(deck_wallpaper_mode=screen._deck_wallpaper_mode)
        if "quiet_start_hour" in params:
            screen._quiet_start_override = max(0, min(23, int(params["quiet_start_hour"])))
            save_fn(quiet_start_hour=screen._quiet_start_override)
        if "quiet_end_hour" in params:
            screen._quiet_end_override = max(0, min(23, int(params["quiet_end_hour"])))
            save_fn(quiet_end_hour=screen._quiet_end_override)
        return {"ok": True, "action": "deck.settings", "native_deck": screen.native_deck.update_settings(**allowed)}
    if act in ("deck.wallpaper", "wallpaper", "deck.wallpaper_mode"):
        order = ("auto", "on", "off")
        req_mode = str(params.get("mode") or "").strip().lower() or order[((order.index(screen._deck_wallpaper_mode) + 1) % 3) if screen._deck_wallpaper_mode in order else 0]
        if req_mode not in order:
            return {"ok": False, "error": f"Invalid wallpaper mode: {req_mode!r}. Use auto, on, or off."}
        screen._deck_wallpaper_mode = req_mode
        save_fn(deck_wallpaper_mode=req_mode)
        st = screen.deck_state()
        return {"ok": True, "action": "deck.wallpaper", "deck_wallpaper_mode": req_mode, "deck_wallpaper_visible": bool(st.get("deck_wallpaper_visible")), "quiet_hours": bool(st.get("quiet_hours"))}
    if act in ("droid.headlights_toggle", "headlights.toggle", "headlights", "droid.headlights_on", "headlights.on", "droid.headlights_off", "headlights.off"):
        st = screen.deck_state()
        hl = st.get("headlights") or {}
        want_on = False if act.endswith("_off") or act.endswith(".off") else (True if act.endswith("_on") or act.endswith(".on") else not bool(hl.get("lit")))
        canon = "droid.headlights_off" if not want_on and (act.endswith("_off") or act.endswith(".off")) else ("droid.headlights_on" if act.endswith("_on") or act.endswith(".on") else "droid.headlights_toggle")
        if want_on and not bool(hl.get("enabled")):
            return {"ok": False, "error": "headlights_disabled", "action": canon, "headlights": hl}
        return {**screen.headlights.set_power(want_on, reason="stream_deck", estop_latched=bool(st.get("estop_latched"))), "action": canon}
    if act in ("droid.wake_ritual", "wake_ritual", "c3po_wake", "droid.first_boot"):
        return _wake_ritual(screen, act, params)
    if act in ("droid.os1_calibration_start", "os1_calibration"):
        duplex_res = screen.host_duplex.start() if not screen.host_duplex.running else screen.host_duplex.status()
        screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "camera_on"}, timeout=6.0)
        screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "track_person", "enabled": True}, timeout=4.0)
        prompt = (
            "Begin a warm, understated Her OS1 + B-Bot style first-time operator registration right now. "
            "First call identify_room_people to see who is actually in front of you. Then speak naturally in 1-2 short sentences: "
            "greet whoever is there, ask for their name, and lock in preferences with remember_person and save_operator_calibration."
        )
        return {"ok": True, "action": "droid.os1_calibration_start", "duplex": duplex_res, "bridge": screen.bridge.send({"op": "text", "text": prompt})}
    if act in ("droid.sleep_mode", "sleep_mode"):
        if params.get("from_agent"):
            ws = time.monotonic()
            d = min(3.0, max(0.0, float(params.get("delay_s") or 1.8)))
            if d > 0:
                time.sleep(d)
            while screen.host_duplex.running and screen.host_duplex.is_speaking and (time.monotonic() - ws) < 6.0:
                time.sleep(0.15)
        screen.host_duplex.stop()
        screen.watch_live.stop()
        if screen.headlights.lit or screen._is_module_enabled("headlights", default=False):
            screen.headlights.set_power(False, reason="droid.sleep_mode")
        screen.bridge.gw.call("POST", "/v1/droid/live-vision/stop", {}, timeout=3.0)
        code_p, park_d = screen.bridge.gw.call("POST", "/v1/droid/act", {"action": "camera_off"}, timeout=6.0)
        try:
            screen.bridge.gw.call("POST", "/v1/system/modules", {"preset": "privacy", "modules": {"minecraft": False}}, timeout=3.0)
        except Exception:  # noqa: BLE001
            pass
        voice_sleep = None
        if screen.bridge.voice is not None and screen.bridge.voice.ready:
            try:
                voice_sleep = screen.bridge.voice.sleep()
            except Exception:  # noqa: BLE001
                voice_sleep = {"ok": False}
        return {"ok": code_p == 200, "action": "droid.sleep_mode", "standby": True, "park": park_d, "voice_sleep": voice_sleep,
                "headlights": screen.headlights.status(enabled=screen._is_module_enabled("headlights", default=False))}
    if act in ("droid.live_vision_toggle", "live_vision.toggle"):
        st = screen.deck_state()
        ep = "/v1/droid/live-vision/stop" if st.get("live_vision_running") else "/v1/droid/live-vision/start"
        code_lv, lv_d = screen.bridge.gw.call("POST", ep, {"interval_s": 4.0}, timeout=5.0)
        return {"ok": code_lv == 200, "action": "droid.live_vision_toggle", "running": not st.get("live_vision_running"), "result": lv_d}
    if act in ("webui.toggle", "droid.webui_toggle"):
        screen._webui_enabled = not screen._webui_enabled
        if screen._webui_enabled:
            import webbrowser as _wb
            try:
                _wb.open(str(params.get("url") or screen.url or "http://127.0.0.1:8799/").strip())
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "action": "webui.toggle", "webui_live": screen._webui_enabled}
    if act in ("system.status", "droid.sysmon"):
        st = screen.deck_state()
        r = st.get("resources") or {}
        live_in = [k for k, v in (st.get("inputs") or {}).items() if isinstance(v, dict) and v.get("live")]
        line = f"{st.get('ai_name') or 'Jaeger'} {st.get('unit_id') or ''} {'awake' if st.get('droid_awake') else 'in standby'}. RAM {r.get('ram_used_gb', 0)} of {int(r.get('ram_total_gb', 32))} gigabytes, {r.get('pressure_level', 'nominal')} pressure. Active inputs: {', '.join(live_in) if live_in else 'none'}.".strip()
        return {"ok": True, "action": "system.status", "summary": line, "spoken": screen.host_duplex.speak_direct(line) if screen.host_duplex.running else None, "state": st}
    if act in ("droid.snap_note", "snap_note", "daily.brief", "brief", "watch.recap", "recap"):
        defaults = {
            "droid.snap_note": "Look through your camera right now using droid_look and save a concise summary of what you see into memory.",
            "snap_note": "Look through your camera right now using droid_look and save a concise summary of what you see into memory.",
            "daily.brief": "Give me a concise 3-sentence spoken briefing of my schedule and top reminders today.",
            "brief": "Give me a concise 3-sentence spoken briefing of my schedule and top reminders today.",
            "watch.recap": "Use watch_along_recall and give a quick one-sentence recap of what we were just watching.",
            "recap": "Use watch_along_recall and give a quick one-sentence recap of what we were just watching.",
        }
        canon = "droid.snap_note" if "snap" in act else ("daily.brief" if "brief" in act else "watch.recap")
        return {"ok": True, "action": canon, "bridge": screen.bridge.send({"op": "text", "text": str(params.get("prompt") or defaults[act]).strip()})}
    if act in ("chat.new_topic", "new_topic"):
        return {"ok": True, "action": "chat.new_topic", "bridge": screen.bridge.send({"op": "new"})}
    if act == "watch.toggle":
        if screen.watch_live.status().get("running"):
            return screen.watch_live.stop()
        pid = int(params.get("pid") or 0)
        if pid <= 1:
            from jaeger_droid import list_audio_playback_processes
            active = next((p for p in list_audio_playback_processes() if p.get("running_output") and int(p.get("pid") or 0) > 1), None)
            if active is None:
                return {"ok": False, "error": "No active Mac audio playback app detected. Start YouTube/TV playback or pass an explicit PID."}
            pid = int(active["pid"])
        return screen.watch_live.start(pid)
    if act == "watch.start":
        return screen.watch_live.start(int(params.get("pid") or 0))
    if act == "watch.stop":
        return screen.watch_live.stop()
    if act in ("estop.toggle", "estop", "estop.restart"):
        return _estop_restart(screen, params)
    raise ValueError(f"Unknown deck action: {action!r}")


__all__ = ["execute_deck_action", "schedule_app_restart"]

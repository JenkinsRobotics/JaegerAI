"""Headlights, Stream Deck state, module enrichment, and wallpaper management for Nexus compat & Gateway."""

from __future__ import annotations

import base64
import io
import time
from pathlib import Path
from typing import Any

from .nexus_screen_helpers import HeadlightsController
import logging

logger = logging.getLogger(__name__)


def _wallpapers_dir(state_dir: Path) -> Path:
    d = state_dir / "deck-wallpapers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_wallpaper_name(raw_name: str) -> str:
    base = Path(str(raw_name or "wallpaper.png")).name
    cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in base).strip("._")
    if not cleaned:
        cleaned = f"wallpaper_{int(time.time())}.png"
    if Path(cleaned).suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        cleaned = Path(cleaned).stem + ".png"
    return cleaned[:80]


def list_wallpapers(state_dir: Path, native_deck: Any = None) -> dict[str, Any]:
    wdir = _wallpapers_dir(state_dir)
    nd = native_deck.status() if native_deck is not None else {}
    nd_s = nd.get("settings") if isinstance(nd.get("settings"), dict) else {}
    active_path = str(nd_s.get("wallpaper_path") or "")
    gallery_set = set(nd_s.get("wallpaper_gallery") or [])
    items: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    legacy = state_dir / "deck-wallpaper.png"
    candidates: list[tuple[str, Path, bool]] = []
    if legacy.is_file():
        candidates.append(("deck-wallpaper.png", legacy, True))
    for p in sorted(wdir.iterdir(), key=lambda x: x.stat().st_mtime if x.is_file() else 0, reverse=True):
        if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            candidates.append((p.name, p, False))
    active_resolved = str(Path(active_path).expanduser().resolve()) if active_path and Path(active_path).expanduser().exists() else ""
    for name, p, is_legacy in candidates:
        sp = str(p.resolve())
        if sp in seen_paths:
            continue
        seen_paths.add(sp)
        items.append({
            "name": name, "path": str(p), "size_bytes": p.stat().st_size,
            "url": f"/deck/wallpaper-file/{name}",
            "active": (str(p) == active_path or (bool(active_resolved) and sp == active_resolved)),
            "in_gallery": (str(p) in gallery_set), "legacy": is_legacy,
        })
    return {
        "ok": True, "wallpapers": items, "active_path": active_path,
        "gallery": list(nd_s.get("wallpaper_gallery") or []),
        "standby_mode": str(nd_s.get("standby_mode") or "photo"),
        "slideshow_interval_s": int(nd_s.get("slideshow_interval_s") or 300),
    }


def upload_wallpaper(state_dir: Path, body: dict[str, Any], native_deck: Any = None) -> dict[str, Any]:
    from PIL import Image

    raw_b64 = str(body.get("data_base64") or "").strip()
    if "," in raw_b64 and raw_b64.startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]
    if not raw_b64:
        return {"ok": False, "error": "data_base64 is required"}
    try:
        raw = base64.b64decode(raw_b64, validate=False)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Handled exception", exc_info=True)
        return {"ok": False, "error": f"Invalid base64 image: {exc}"}
    if len(raw) > 15 * 1024 * 1024:
        return {"ok": False, "error": "Image exceeds 15 MB limit"}
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.verify()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Handled exception", exc_info=True)
        return {"ok": False, "error": f"Unsupported or corrupt image: {exc}"}

    wdir = _wallpapers_dir(state_dir)
    safe_name = _safe_wallpaper_name(str(body.get("filename") or "wallpaper.png"))
    if safe_name == "deck-wallpaper.png":
        safe_name = f"custom_{int(time.time())}.png"
    dest = (wdir / safe_name).resolve()
    if wdir.resolve() not in dest.parents:
        return {"ok": False, "error": "Invalid filename"}
    if dest.exists():
        dest = (wdir / f"{dest.stem}_{int(time.time())}{dest.suffix}").resolve()
    dest.write_bytes(raw)

    if native_deck is not None:
        nd_s = native_deck.status().get("settings") or {}
        gallery = list(nd_s.get("wallpaper_gallery") or [])
        cur_wp = str(nd_s.get("wallpaper_path") or "").strip()
        if cur_wp and Path(cur_wp).expanduser().is_file() and cur_wp not in gallery:
            gallery.append(cur_wp)
        if str(dest) not in gallery:
            gallery.append(str(dest))
        updates: dict[str, Any] = {"wallpaper_gallery": gallery}
        if body.get("set_active", True):
            updates["wallpaper_path"] = str(dest)
        native_deck.invalidate_wallpaper_cache(str(dest))
        native_deck.update_settings(**updates)
    return {"ok": True, "name": dest.name, "path": str(dest), "url": f"/deck/wallpaper-file/{dest.name}", **list_wallpapers(state_dir, native_deck)}


def delete_wallpaper(state_dir: Path, name: str, native_deck: Any = None) -> dict[str, Any]:
    clean = Path(str(name or "")).name
    if not clean or clean in (".", "..") or clean == "deck-wallpaper.png":
        return {"ok": False, "error": "Cannot delete default or invalid wallpaper name"}
    wdir = _wallpapers_dir(state_dir).resolve()
    target = (wdir / clean).resolve()
    if wdir not in target.parents or not target.is_file():
        return {"ok": False, "error": "Wallpaper not found"}
    t_str = str(target)
    target.unlink()
    if native_deck is not None:
        nd_s = native_deck.status().get("settings") or {}
        gallery = [p for p in (nd_s.get("wallpaper_gallery") or []) if p != t_str]
        updates: dict[str, Any] = {"wallpaper_gallery": gallery}
        if str(nd_s.get("wallpaper_path") or "") == t_str:
            updates["wallpaper_path"] = gallery[0] if gallery else ""
        native_deck.invalidate_wallpaper_cache(t_str)
        native_deck.update_settings(**updates)
    return {"ok": True, "deleted": clean, **list_wallpapers(state_dir, native_deck)}


def resolve_wallpaper_file(state_dir: Path, name: str) -> Path | None:
    clean = Path(str(name or "")).name
    if not clean or clean in (".", ".."):
        return None
    if clean == "deck-wallpaper.png":
        legacy = (state_dir / "deck-wallpaper.png").resolve()
        return legacy if legacy.is_file() else None
    wdir = _wallpapers_dir(state_dir).resolve()
    target = (wdir / clean).resolve()
    if wdir in target.parents and target.is_file() and target.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
        return target
    return None


def enrich_modules_snapshot(screen: Any, raw: Any) -> dict[str, Any]:
    data = dict(raw) if isinstance(raw, dict) else {"ok": False, "preset": "assistant", "presets": [], "modules": {}}
    mods = data.get("modules") if isinstance(data.get("modules"), dict) else {}
    enriched: dict[str, Any] = {k: (dict(v) if isinstance(v, dict) else {"id": k, "enabled": bool(v)}) for k, v in mods.items()}
    duplex_st = screen.host_duplex.status()
    duplex_audio = duplex_st.get("audio") if isinstance(duplex_st.get("audio"), dict) else {}
    if "voice_duplex" in enriched:
        enriched["voice_duplex"]["available"] = bool(duplex_audio.get("available", True))
        enriched["voice_duplex"]["running"] = bool(screen.host_duplex.running)
    watch_st = screen.watch_live.status()
    if "watch_with_me" in enriched:
        enriched["watch_with_me"]["running"] = bool(watch_st.get("running"))
    if "webui_surface" in enriched:
        enriched["webui_surface"]["available"] = True
        enriched["webui_surface"]["running"] = bool(screen._webui_enabled or len(screen.bridge.subs) > 0)
    if "stream_deck" in enriched:
        enriched["stream_deck"]["available"] = True
        enriched["stream_deck"]["running"] = bool(enriched["stream_deck"].get("enabled", True))
    if "menubar_app" in enriched:
        enriched["menubar_app"]["available"] = True
    if "headlights" in enriched:
        hl_st = screen.headlights.status(enabled=bool(enriched["headlights"].get("enabled", False)))
        enriched["headlights"]["available"] = bool(hl_st.get("ready"))
        enriched["headlights"]["running"] = bool(hl_st.get("lit"))
        if not hl_st.get("ready"):
            enriched["headlights"]["reason"] = "plug_unreachable" if hl_st.get("homeclaw_available") else "homeclaw_not_installed"
    data["modules"] = enriched
    return data


def set_screen_modules(screen: Any, payload: dict[str, Any]) -> dict[str, Any]:
    code, data = screen.bridge.gw.call("POST", "/v1/system/modules", payload, timeout=8.0)
    if code != 200 or not isinstance(data, dict):
        err = data.get("error") if isinstance(data, dict) else f"HTTP {code}"
        return {"ok": False, "error": str(err or "Failed to update modules")}
    changed = data.get("changed") if isinstance(data.get("changed"), dict) else {}
    local_effects: dict[str, Any] = {}
    if "voice_duplex" in changed:
        try:
            if changed["voice_duplex"] and not screen.host_duplex.running:
                local_effects["voice_duplex"] = screen.host_duplex.start()
            elif not changed["voice_duplex"] and screen.host_duplex.running:
                local_effects["voice_duplex"] = screen.host_duplex.stop()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            local_effects["voice_duplex"] = {"ok": False, "error": str(exc)}
    if "watch_with_me" in changed and not changed["watch_with_me"]:
        try:
            local_effects["watch_with_me"] = screen.watch_live.stop()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            local_effects["watch_with_me"] = {"ok": False, "error": str(exc)}
    if "webui_surface" in changed:
        screen._webui_enabled = bool(changed["webui_surface"])
        local_effects["webui_surface"] = {"ok": True, "webui_live": screen._webui_enabled}
    out = enrich_modules_snapshot(screen, data)
    out["local_effects"] = local_effects
    return out


def autonomy_and_approvals_snapshot(screen: Any, *, awake: bool, estop: bool, active_senses: int, force: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    now = time.monotonic()
    cached_ts, cached = screen._autonomy_cache
    if not force and cached and (now - cached_ts) < 2.0:
        raw = cached
    else:
        _, cog = screen.bridge.gw.call("GET", "/v1/cognition/state", timeout=1.2)
        _, ap = screen.bridge.gw.call("GET", "/v1/approvals", timeout=1.2)
        raw = {"cog": cog if isinstance(cog, dict) else {}, "ap": ap if isinstance(ap, dict) else {}}
        screen._autonomy_cache = (now, raw)
    cog = raw.get("cog") or {}
    approvals_list = (raw.get("ap") or {}).get("approvals")
    approvals_list = approvals_list if isinstance(approvals_list, list) else []
    pending_items = [
        {"id": str(item.get("approval_id") or item.get("id") or ""), "tool_name": str(item.get("tool_name") or "action"), "prompt": str(item.get("prompt") or "")[:140]}
        for item in approvals_list[:8] if isinstance(item, dict)
    ]
    res = cog.get("resources") if isinstance(cog.get("resources"), dict) else {}
    auto_cfg = (cog.get("autonomy") or {}).get("config") if isinstance(cog.get("autonomy"), dict) else {}
    auto_cfg = auto_cfg if isinstance(auto_cfg, dict) else {}
    mind = cog.get("mind") if isinstance(cog.get("mind"), dict) else {}
    idle_enabled = bool(res.get("idle_life_enabled", False))
    init_enabled = bool(auto_cfg.get("enabled", False))
    goal_mode = str(auto_cfg.get("auto_goal_mode") or ("off" if not init_enabled else "balanced")).strip().lower()
    mind_mode = str(mind.get("mode") or ("estop" if estop else ("serving_owner" if awake else "observing")))
    if estop:
        level, base_score, label = 0, 0, "E-STOP"
    elif not awake and not idle_enabled:
        level, base_score, label = 0, 0, "STANDBY"
    elif idle_enabled:
        level, base_score, label = 4, 82, "IDLE"
    elif init_enabled and goal_mode in ("balanced", "proactive"):
        level, base_score, label = 3, 60 if goal_mode == "balanced" else 70, "COPILOT"
    elif init_enabled and goal_mode == "conservative":
        level, base_score, label = 2, 38, "ASSIST"
    else:
        level, base_score, label = 1, 16, "PASSIVE"
    sense_bonus = 0 if (estop or level == 0) else min(18, active_senses * 3 + (3 if active_senses >= 3 else 0))
    return {
        "score": max(0, min(100, base_score + sense_bonus)), "level": level, "label": label,
        "auto_goal_mode": goal_mode, "initiative_enabled": init_enabled, "idle_life_enabled": idle_enabled,
        "mind_mode": mind_mode, "active_senses": active_senses,
    }, {"pending_count": len(approvals_list), "items": pending_items}


def audio_output_snapshot(screen: Any, *, force: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    cached_ts, cached = screen._audio_out_cache
    if not force and cached and (now - cached_ts) < 3.0:
        return cached
    snap: dict[str, Any] = {"ok": False, "default_id": None, "default_name": "", "is_internal": False, "short_label": "MONITOR", "outputs": []}
    try:
        from jaeger_droid import find_internal_speaker_device, list_coreaudio_devices
        info = list_coreaudio_devices()
        outputs = [d for d in (info.get("devices") or []) if isinstance(d, dict) and d.get("has_output")]
        def_id = info.get("default_output")
        cur = next((d for d in outputs if d.get("id") == def_id), None)
        internal = find_internal_speaker_device(info)
        is_internal = bool(cur and internal and cur.get("id") == internal.get("id"))
        name = str((cur or {}).get("name") or "")
        short = "MAC SPK" if is_internal else ("LG DISP" if "lg" in name.lower() else ("JUMP" if "jump" in name.lower() else "MONITOR"))
        snap = {
            "ok": bool(info.get("ok")), "default_id": def_id, "default_name": name, "is_internal": is_internal,
            "short_label": short, "internal_id": internal.get("id") if isinstance(internal, dict) else None,
            "outputs": [{"id": d.get("id"), "name": d.get("name"), "transport": d.get("transport"), "is_virtual": bool(d.get("is_virtual")), "is_default": d.get("id") == def_id} for d in outputs],
        }
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    screen._audio_out_cache = (now, snap)
    return snap


def build_deck_state(screen: Any) -> dict[str, Any]:
    from datetime import datetime as _dt

    _, droid = screen.bridge.gw.call("GET", "/v1/droid/status", timeout=1.5)
    _, watch = screen.bridge.gw.call("GET", "/v1/watch/status", timeout=1.5)
    _, lv = screen.bridge.gw.call("GET", "/v1/droid/live-vision", timeout=1.5)
    _, det = screen.bridge.gw.call("GET", "/v1/droid/detections", timeout=1.0)
    _, sysm = screen.bridge.gw.call("GET", "/v1/system/monitor", timeout=1.5)
    _, ident = screen.bridge.gw.call("GET", "/v1/identity", timeout=1.5)
    _, mods_raw = screen.bridge.gw.call("GET", "/v1/system/modules", timeout=1.0)
    _, gw_health = screen.bridge.gw.call("GET", "/health", timeout=1.0)
    routing_d = gw_health.get("routing") if isinstance(gw_health, dict) and isinstance(gw_health.get("routing"), dict) else {}
    q_start = int(screen._quiet_start_override if screen._quiet_start_override is not None else routing_d.get("quiet_start_hour", 22))
    q_end = int(screen._quiet_end_override if screen._quiet_end_override is not None else routing_d.get("quiet_end_hour", 6))
    cur_hour = _dt.now().hour
    quiet_hours = ((cur_hour >= q_start) or (cur_hour < q_end)) if q_start > q_end else (q_start <= cur_hour < q_end if q_start < q_end else False)
    gw_online = bool(screen.bridge.ready or (isinstance(gw_health, dict) and gw_health.get("ok")))
    wallpaper_visible = True if screen._deck_wallpaper_mode == "on" else (False if screen._deck_wallpaper_mode == "off" else bool(gw_online and not quiet_hours))
    mods_snap = enrich_modules_snapshot(screen, mods_raw) if isinstance(mods_raw, dict) and mods_raw.get("ok") else {}
    mods_map = mods_snap.get("modules") if isinstance(mods_snap.get("modules"), dict) else {}
    droid_d = droid if isinstance(droid, dict) else {}
    pose = droid_d.get("pose") if isinstance(droid_d.get("pose"), dict) else {}
    streams = (watch.get("audio_streams") if isinstance(watch, dict) else {}) or {}
    lv_status = (lv.get("status") if isinstance(lv, dict) else {}) or {}
    det_d = det if isinstance(det, dict) else {}
    cur_sys = (sysm.get("current") if isinstance(sysm, dict) else {}) or {}
    act_sys = (sysm.get("agent_activity") if isinstance(sysm, dict) else {}) or {}
    id_obj = (ident.get("identity") if isinstance(ident, dict) and isinstance(ident.get("identity"), dict) else ident) if isinstance(ident, dict) else {}
    cam_awake = bool(droid_d.get("awake"))
    duplex_audio = (screen.host_duplex.status().get("audio") or {}) if isinstance(screen.host_duplex.status(), dict) else {}
    duplex_running = bool(screen.host_duplex.running)
    duplex_aec = bool(duplex_audio.get("voice_processing_aec"))
    live_vision_running = bool(lv_status.get("running"))
    watch_st = screen.watch_live.status()
    webui_clients = len(screen.bridge.subs)
    webui_live = bool(screen._webui_enabled or webui_clients > 0)
    droid_awake = bool(cam_awake or duplex_running or live_vision_running)
    estop_now = bool(droid_d.get("estop_active") or (droid_d.get("estop_latched") and droid_d.get("estop_reason") != "privacy_shutter"))
    eyes_mode = "tracking" if (cam_awake and bool(pose.get("tracking"))) else ("fixed" if cam_awake else "parked")
    active_senses = sum([1 if duplex_running else 0, 1 if cam_awake else 0, 1 if live_vision_running else 0, 1 if screen._screen_input_enabled else 0, 1 if bool(watch_st.get("running")) else 0])
    autonomy_snap, approvals_snap = autonomy_and_approvals_snapshot(screen, awake=droid_awake, estop=estop_now, active_senses=active_senses)
    return {
        "ok": True, "session": screen.bridge.session, "ready": bool(screen.bridge.ready),
        "ai_name": str(id_obj.get("ai_name") or "Jaeger").strip() or "Jaeger", "unit_id": str(id_obj.get("unit_id") or "").strip(),
        "droid_awake": droid_awake, "camera_awake": cam_awake, "camera_sleeping": bool(droid_d.get("sleeping")),
        "tracking": bool(pose.get("tracking")), "eyes_mode": eyes_mode, "live_vision_running": live_vision_running,
        "screen_input_enabled": bool(screen._screen_input_enabled), "webui_live": webui_live, "webui_clients": webui_clients,
        "camera_privacy_parked": bool(droid_d.get("estop_latched") and droid_d.get("estop_reason") == "privacy_shutter"),
        "estop_latched": estop_now, "pose": pose,
        "watch_media_segments": int(streams.get("media_segments_buffered") or 0), "watch_live": watch_st,
        "room_bleed_suppressed": int(streams.get("room_bleed_suppressed") or 0),
        "host_duplex_running": duplex_running, "host_duplex_aec": duplex_aec,
        "vad_state": str(duplex_audio.get("vad_state") or "off"), "mic_rms": round(float(duplex_audio.get("last_rms") or 0.0), 4),
        "speaking": bool(duplex_audio.get("playing")),
        "objects_count": len(det_d.get("objects") or []) + len(det_d.get("semantic_objects") or []),
        "faces_count": len(det_d.get("faces") or []),
        "resources": {
            "ram_used_gb": round(float(cur_sys.get("ram_used_gb") or 0.0), 1), "ram_total_gb": round(float(cur_sys.get("ram_total_gb") or 32.0), 0),
            "ram_pct": round(float(cur_sys.get("ram_used_pct") or 0.0), 0), "gpu_pct": round(float(cur_sys.get("gpu_utilization_pct") or 0.0), 0),
            "cpu_pct": round(float(cur_sys.get("cpu_pct") or 0.0), 0), "pressure_level": str(cur_sys.get("pressure_level") or "nominal"),
            "active_model": str(act_sys.get("active_model") or ""), "thinking": bool(act_sys.get("thinking")),
        },
        "autonomy": autonomy_snap, "approvals": approvals_snap, "audio_output": audio_output_snapshot(screen),
        "inputs": {
            "webui": {"live": webui_live, "clients": webui_clients}, "camera": {"live": cam_awake, "tracking": bool(pose.get("tracking"))},
            "eyes": {"live": cam_awake, "tracking": bool(pose.get("tracking")), "mode": eyes_mode},
            "mic": {"live": duplex_running, "aec": duplex_aec}, "live_vision": {"live": live_vision_running},
            "screen": {"live": bool(screen._screen_input_enabled)}, "watch_audio": {"live": bool(watch_st.get("running"))},
        },
        "preset": str(mods_snap.get("preset") or "assistant"), "modules": mods_map,
        "stream_deck_enabled": bool((mods_map.get("stream_deck") or {}).get("enabled", True)),
        "quiet_hours": quiet_hours, "quiet_window": {"start_hour": q_start, "end_hour": q_end},
        "deck_wallpaper_mode": screen._deck_wallpaper_mode, "deck_wallpaper_visible": wallpaper_visible,
        "native_deck": screen.native_deck.status() if screen.native_deck is not None else {"owner": "none"},
        "headlights": screen.headlights.status(enabled=bool((mods_map.get("headlights") or {}).get("enabled", False))),
        "cancel_generation": screen.cancel_scope.generation,
    }


__all__ = [
    "HeadlightsController",
    "audio_output_snapshot",
    "autonomy_and_approvals_snapshot",
    "build_deck_state",
    "delete_wallpaper",
    "enrich_modules_snapshot",
    "list_wallpapers",
    "resolve_wallpaper_file",
    "set_screen_modules",
    "upload_wallpaper",
]

"""Native Elgato Stream Deck action dispatcher for Gateway `/deck/action` and `/v1/deck/action`."""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Mapping

from .routes_helpers import governor_estop_active


def _call_ctrl(ctrl: Mapping[str, Callable[..., Any]] | None, key: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
    fn = ctrl.get(key) if isinstance(ctrl, Mapping) else None
    if not callable(fn):
        return {"ok": False, "error": f"{key}_unavailable"}
    res = fn(*args, **kwargs)
    return dict(res) if isinstance(res, Mapping) else {"ok": True, "result": res}


async def dispatch_deck_action(
    act: str,
    args: Mapping[str, Any],
    *,
    droid_actor: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None,
    droid_embodiment: Any = None,
    headless_voice: Any = None,
    headlights: Any = None,
    governor: Any = None,
    live_vision_controller: Mapping[str, Callable[..., Any]] | None = None,
    watch_along_controller: Mapping[str, Callable[..., Any]] | None = None,
    system_monitor_getter: Callable[[], dict[str, Any]] | None = None,
    camera_allowed: Callable[[], bool] | None = None,
    mic_allowed: Callable[[], bool] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Execute one Stream Deck plugin action and return `(http_status, json_payload)`."""
    estop = governor_estop_active(governor)

    async def _droid(name: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if droid_actor is not None:
            return dict(await asyncio.to_thread(droid_actor, name, dict(payload or {})))
        if droid_embodiment is not None:
            if name in ("wake", "camera_on"):
                return dict(await asyncio.to_thread(droid_embodiment.wake, reason="stream_deck"))
            if name in ("sleep", "camera_off"):
                return dict(await asyncio.to_thread(droid_embodiment.sleep, reason="stream_deck"))
            return dict(await asyncio.to_thread(droid_embodiment.act, name, dict(payload or {})))
        return {"ok": False, "error": "droid_unavailable"}

    if act in ("droid.camera_on", "droid.camera_off", "droid.center"):
        if act == "droid.camera_on" and camera_allowed is not None and not camera_allowed():
            return 403, {"ok": False, "error": "camera_disabled"}
        return 200, await _droid(act.removeprefix("droid."), args)

    if act == "droid.camera_toggle":
        obs = droid_embodiment.observe() if droid_embodiment is not None else {}
        nxt = "camera_off" if bool(obs.get("awake")) else "camera_on"
        if nxt == "camera_on" and camera_allowed is not None and not camera_allowed():
            return 403, {"ok": False, "error": "camera_disabled"}
        return 200, await _droid(nxt)

    if act == "droid.look_left":
        return 200, await _droid("look", {"pan_deg": float(args.get("pan_deg", -35.0))})

    if act == "droid.look_right":
        return 200, await _droid("look", {"pan_deg": float(args.get("pan_deg", 35.0))})

    if act == "droid.track_toggle":
        obs = droid_embodiment.observe() if droid_embodiment is not None else {}
        tracking = bool((obs.get("pose") or {}).get("tracking"))
        return 200, await _droid("track_off" if tracking else "track_on")

    if act == "droid.headlights_toggle":
        if headlights is None:
            return 200, {"ok": False, "error": "headlights_unavailable"}
        return 200, {"ok": True, "automatic": True, "headlights": headlights.status()}

    if act == "duplex.toggle":
        if headless_voice is None:
            return 200, {"ok": False, "error": "voice_unavailable"}
        if bool(headless_voice.running):
            res = dict(await asyncio.to_thread(headless_voice.stop, reason="stream_deck"))
        else:
            if mic_allowed is not None and not mic_allowed():
                return 403, {"ok": False, "error": "microphone_disabled"}
            res = dict(await asyncio.to_thread(headless_voice.start, reason="stream_deck"))
        return 200, res

    if act == "voice.interrupt":
        if headless_voice is None:
            return 200, {"ok": False, "error": "voice_unavailable"}
        return 200, dict(await asyncio.to_thread(headless_voice.interrupt, "stream_deck"))

    if act == "droid.wake_ritual":
        if estop:
            return 200, {"ok": False, "error": "estop_active"}
        droid_res = (
            {"ok": False, "error": "camera_disabled"}
            if (camera_allowed is not None and not camera_allowed())
            else await _droid("wake")
        )
        if headless_voice is None:
            voice_res = None
        elif mic_allowed is not None and not mic_allowed():
            voice_res = {"ok": False, "error": "microphone_disabled"}
        else:
            voice_res = dict(await asyncio.to_thread(headless_voice.start, reason="wake_ritual"))
        ok_both = bool(droid_res.get("ok", True)) and (voice_res is None or bool(voice_res.get("ok", True)))
        return (200 if ok_both else 403), {"ok": ok_both, "droid": droid_res, "voice": voice_res}

    if act == "droid.sleep_mode":
        voice_res = dict(await asyncio.to_thread(headless_voice.stop, reason="sleep_mode")) if headless_voice is not None else None
        vision_res = await asyncio.to_thread(_call_ctrl, live_vision_controller, "stop", reason="sleep_mode") if live_vision_controller else None
        droid_res = await _droid("camera_off")
        return 200, {"ok": True, "droid": droid_res, "voice": voice_res, "live_vision": vision_res}

    if act == "droid.live_vision_toggle":
        if not live_vision_controller:
            return 200, {"ok": False, "error": "live_vision_unavailable"}
        st = await asyncio.to_thread(_call_ctrl, live_vision_controller, "status")
        running = bool(st.get("running"))
        if not running and camera_allowed is not None and not camera_allowed():
            return 403, {"ok": False, "error": "camera_disabled"}
        res = await asyncio.to_thread(_call_ctrl, live_vision_controller, "stop" if running else "start")
        return 200, res

    if act == "estop.toggle":
        if governor is None:
            return 200, {"ok": False, "error": "governor_unavailable"}
        if estop:
            await asyncio.to_thread(governor.release_estop, source="stream_deck")
            active = governor_estop_active(governor)
            return 200, {"ok": not active, "estop_latched": active}
        await asyncio.to_thread(governor.trigger_estop, reason="stream_deck")
        if headless_voice is not None:
            await asyncio.to_thread(headless_voice.stop, reason="estop")
        await _droid("camera_off")
        active = governor_estop_active(governor)
        return 200, {"ok": active, "estop_latched": active}

    if act in ("watch.toggle", "watch.recap"):
        if not watch_along_controller:
            return 200, {"ok": False, "error": "watch_along_unavailable"}
        if act == "watch.recap":
            return 200, await asyncio.to_thread(_call_ctrl, watch_along_controller, "recap")
        st = await asyncio.to_thread(_call_ctrl, watch_along_controller, "status")
        return 200, await asyncio.to_thread(_call_ctrl, watch_along_controller, "stop" if st.get("running") else "start")

    if act == "system.status":
        cur = (system_monitor_getter() or {}).get("current", {}) if system_monitor_getter is not None else {}
        return 200, {"ok": True, "resources": cur}

    if act in ("webui.toggle", "droid.look_now", "droid.snap_note", "daily.brief"):
        return 200, {"ok": True, "action": act, "accepted": True}

    return 400, {"ok": False, "error": f"Unsupported gateway deck action: {act}"}


__all__ = ["dispatch_deck_action"]

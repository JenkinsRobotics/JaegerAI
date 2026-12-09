"""Avatar actions, HUD events, AvatarLink mirroring, and cognition state expression."""

from __future__ import annotations

from datetime import datetime
import time
from typing import Any, Mapping

from jaeger_avatar import discover_avatar_packs
from jaeger_cognition import AVATAR_EMOTIONS, AVATAR_GESTURES, AVATAR_MOVES

from ..coordinator import ACTIVE_RUN_CONTEXT


def normalize_avatar_action(args: Mapping[str, Any]) -> dict[str, str]:
    move_aliases = {
        "raise_hands": "raise_hands",
        "hands_up": "raise_hands",
        "raise_both_hands": "raise_hands",
        "arms_up": "raise_hands",
        "put_hands_up": "raise_hands",
        "cheer": "celebrate",
        "celebrate": "celebrate",
        "jump": "hop",
        "hop": "hop",
        "spin": "spin",
        "twirl": "spin",
        "dance": "dance",
        "clap": "clap",
        "applaud": "clap",
        "bow": "bow",
        "heart": "heart",
        "point": "point",
    }
    gesture_aliases = {
        "wave": "wave",
        "wave_hand": "wave",
        "hi": "wave",
        "hello": "wave",
        "nod": "nod",
        "yes": "nod",
        "shake": "shake",
        "no": "shake",
        "wink": "wink",
        "shrug": "shrug",
        "tilt": "tilt",
        "bounce": "bounce",
        "gasp": "gasp",
        "sigh": "sigh",
        "think": "think",
    }
    emotion_aliases = {
        "happy": "joy",
        "joy": "joy",
        "smile": "joy",
        "excited": "excited",
        "cheerful": "excited",
        "love": "love",
        "sad": "sad",
        "angry": "angry",
        "surprised": "surprised",
        "shocked": "surprised",
        "scared": "scared",
        "thinking": "thinking",
        "confused": "confused",
        "shy": "shy",
        "smug": "smug",
        "sleepy": "sleepy",
        "laughing": "laughing",
        "laugh": "laughing",
        "singing": "singing",
        "sing": "singing",
        "neutral": "neutral",
    }
    raw_move = str(args.get("move") or args.get("pose") or "").strip().lower().replace(" ", "_").replace("-", "_")
    raw_gesture = str(args.get("gesture") or "").strip().lower().replace(" ", "_").replace("-", "_")
    raw_emotion = str(args.get("emotion") or args.get("expression") or "").strip().lower().replace(" ", "_").replace("-", "_")
    out: dict[str, str] = {}
    if raw_move in move_aliases:
        out["move"] = move_aliases[raw_move]
    elif raw_move in gesture_aliases and not raw_gesture:
        out["gesture"] = gesture_aliases[raw_move]
    if raw_gesture in gesture_aliases:
        out["gesture"] = gesture_aliases[raw_gesture]
    elif raw_gesture in move_aliases and "move" not in out:
        out["move"] = move_aliases[raw_gesture]
    if raw_emotion in emotion_aliases:
        out["emotion"] = emotion_aliases[raw_emotion]
    return out


def publish_session_ui_event(rt: Any, event_name: str, payload: dict[str, Any], *, session_id: str = "") -> str:
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    sid = str(session_id or run_ctx.get("session_id") or "").strip()
    gen = int(run_ctx.get("generation") or 0)
    hub = run_ctx.get("hub") or rt.hub
    if not sid:
        try:
            sess = rt.store.main_chat_session()
            sid = str(sess.get("session_id") or "")
        except Exception:
            sid = ""
    if sid and hub is not None:
        try:
            if gen > 0:
                hub.publish(sid, event_name, payload, generation=gen)
            else:
                hub.publish(sid, event_name, payload)
        except Exception:
            pass
    return sid


def avatar_perform_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    action = normalize_avatar_action(args)
    if not action:
        return {
            "ok": False,
            "error": (
                f"Specify at least one valid move ({', '.join(AVATAR_MOVES)}), "
                f"gesture ({', '.join(AVATAR_GESTURES)}), or emotion ({', '.join(AVATAR_EMOTIONS)})."
            ),
        }
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    sid = str(args.get("session_id") or run_ctx.get("session_id") or "").strip()
    gen = int(run_ctx.get("generation") or 0)
    hub = run_ctx.get("hub") or rt.hub
    if not sid:
        try:
            sess = rt.store.main_chat_session()
            sid = str(sess.get("session_id") or "")
        except Exception:
            sid = ""
    payload = {**action, "ts": time.time()}
    if sid and hub is not None:
        try:
            if gen > 0:
                hub.publish(sid, "avatar.action", payload, generation=gen)
            else:
                hub.publish(sid, "avatar.action", payload)
        except Exception:
            pass
    return {
        "ok": True,
        "performed": action,
        "session_id": sid,
        "visible_on_screen": True,
    }


def avatar_hud_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    kind = str(args.get("kind") or "status").strip().lower()
    if kind not in {"clock", "status", "metric", "timer", "checkpoint"}:
        kind = "status"
    duration_ms = int(args.get("duration_ms") or 5200)
    duration_ms = max(1500, min(15000, duration_ms))
    title = str(args.get("title") or "").strip()[:32]
    value = str(args.get("value") or "").strip()[:28]
    unit = str(args.get("unit") or "").strip()[:10]
    detail = str(args.get("detail") or "").strip()[:64]
    if kind == "clock" and not value:
        now = datetime.now().astimezone()
        tz = now.tzname() or "local"
        value = now.strftime("%I:%M").lstrip("0") or "12:00"
        unit = unit or now.strftime("%p")
        title = title or "LOCAL TIME"
        detail = detail or f"{now.strftime('%a, %b %d').replace(' 0', ' ')} · {tz}"
    elif not title:
        title = kind.upper()
    if not value:
        return {"ok": False, "error": "Provide a non-empty value for avatar_hud (or use kind='clock')."}
    payload: dict[str, Any] = {
        "kind": kind,
        "title": title,
        "value": value,
        "unit": unit,
        "detail": detail,
        "duration_ms": duration_ms,
        "ts": time.time(),
    }
    accent = args.get("accent")
    if isinstance(accent, list) and len(accent) >= 3:
        try:
            payload["accent"] = [max(0, min(255, int(accent[i]))) for i in range(3)]
        except (TypeError, ValueError):
            pass
    sid = publish_session_ui_event(
        rt,
        "avatar.hud",
        payload,
        session_id=str(args.get("session_id") or ""),
    )
    return {"ok": True, "hud": payload, "session_id": sid, "visible_on_screen": True}


def avatar_packs_info(rt: Any) -> dict[str, Any]:
    packs = [p.to_dict() for p in discover_avatar_packs(state_dir=rt.state_dir)]
    return {"ok": True, "packs": packs, "count": len(packs)}


def mirror_living_avatar(rt: Any, emotion: str | None) -> None:
    """Best-effort mirror to sibling JaegerAvatar stage when configured; never raises."""
    if not emotion or not rt.avatar_link.token:
        return
    try:
        rt.avatar_link.feel(str(emotion))
    except Exception:  # noqa: BLE001
        pass


def on_cognition_state_change(rt: Any, st: Mapping[str, Any]) -> None:
    emotion = str(st.get("emotion") or "warm")
    rt.avatars.set_live_state(
        "jaeger",
        emotion=emotion,
        state=str(st.get("mode") or "observing"),
    )
    mirror_living_avatar(rt, emotion)
    rt.global_bus.publish(
        "cognition.state",
        {"mode": str(st.get("mode") or "observing"), "emotion": emotion, "focus": str(st.get("focus") or "")[:100]},
    )


def express_avatar(
    rt: Any,
    *,
    emotion: Any = None,
    state: Any = None,
    intensity: Any = None,
) -> dict[str, Any]:
    live = rt.avatars.set_live_state(
        "jaeger",
        emotion=emotion,
        state=state,
        intensity=intensity,
    )
    if emotion:
        mirror_living_avatar(rt, str(emotion))
    return live

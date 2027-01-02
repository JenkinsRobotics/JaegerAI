"""Avatar actions, HUD events, AvatarLink mirroring, and cognition state expression."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from datetime import datetime
from typing import Any

try:
    from jaeger_avatar import (
        SafeAvatarGate,
        StaleGenerationError,
        VirtualPerformer,
        build_coarticulated_rhubarb_track,
        discover_avatar_packs,
    )
except ImportError:  # Optional add-on absent in Portable Core installs
    SafeAvatarGate = None  # type: ignore[assignment]
    VirtualPerformer = None  # type: ignore[assignment]

    class StaleGenerationError(RuntimeError):  # type: ignore[no-redef]
        """Fallback error type when optional jaeger-avatar package is not installed."""

    def build_coarticulated_rhubarb_track(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:  # type: ignore[misc]
        return []

    def discover_avatar_packs(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:  # type: ignore[misc]
        return []
from jaeger_cognition import AVATAR_EMOTIONS, AVATAR_GESTURES, AVATAR_MOVES

from ..coordinator import ACTIVE_RUN_CONTEXT

logger = logging.getLogger(__name__)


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
            logger.debug("Unable to resolve main chat session for avatar event %s", event_name, exc_info=True)
            sid = ""
    if sid and hub is not None:
        try:
            if gen > 0:
                hub.publish(sid, event_name, payload, generation=gen)
            else:
                hub.publish(sid, event_name, payload)
        except Exception:
            logger.debug("Failed to publish session UI event %s for %s", event_name, sid, exc_info=True)
    return sid


def _ensure_avatar_performer(rt: Any) -> tuple[VirtualPerformer, SafeAvatarGate]:
    performer = getattr(rt, "avatar_performer", None)
    if performer is None:
        performer = VirtualPerformer()
        try:
            rt.avatar_performer = performer
        except (AttributeError, TypeError) as exc:
            logger.debug("Could not cache avatar_performer on runtime: %s", exc)
    gate = getattr(rt, "avatar_gate", None)
    if gate is None:
        gate = SafeAvatarGate(getattr(rt, "avatar_link", None), performer)
        try:
            rt.avatar_gate = gate
        except (AttributeError, TypeError) as exc:
            logger.debug("Could not cache avatar_gate on runtime: %s", exc)
    return performer, gate


def _handle_performer_op(rt: Any, op: str, args: Mapping[str, Any]) -> dict[str, Any]:
    performer, gate = _ensure_avatar_performer(rt)
    session_id = str(args.get("session_id") or "")
    try:
        if op == "state":
            return {"ok": True, "performer": performer.state()}
        if op == "set_mode":
            st = performer.set_mode(str(args.get("mode") or ""))
            publish_session_ui_event(rt, "avatar.performer", {"op": "set_mode", **st}, session_id=session_id)
            return {"ok": True, "performer": st}
        if op == "set_tracking":
            sig = performer.update_tracking_signal(
                str(args.get("channel") or ""),
                source=str(args.get("source") or ""),
                confidence=float(args.get("confidence", 0.0)),
                device=str(args.get("device") or ""),
            )
            return {"ok": True, "signal": sig, "performer": performer.state()}
        if op == "override":
            res = gate.stop(reason=str(args.get("reason") or "human_override"))
            publish_session_ui_event(rt, "avatar.override", res, session_id=session_id)
            return {"ok": True, **res, "performer": performer.state()}
        if op == "resume":
            res = gate.resume(human_confirmed=bool(args.get("human_confirmed") is True))
            publish_session_ui_event(rt, "avatar.performer", res, session_id=session_id)
            return {"ok": True, **res, "performer": performer.state()}
        if op == "propose":
            started_gen = int(args.get("generation", performer.generation))
            res = performer.propose_speech(
                str(args.get("text") or ""),
                started_generation=started_gen,
                expression=str(args.get("expression") or "neutral"),
                gesture=str(args.get("gesture") or "none"),
                source=str(args.get("source") or "ai_proposal"),
            )
            return {"ok": True, **res}
        if op == "approve":
            pid = int(args.get("proposal_id", -1))
            exp = args.get("generation")
            res = performer.approve_proposal(pid, expected_generation=int(exp) if exp is not None else None)
            return {"ok": True, **res}
        if op == "enqueue":
            exp = args.get("generation")
            res = performer.enqueue_speech(
                str(args.get("text") or ""),
                expected_generation=int(exp) if exp is not None else None,
                expression=str(args.get("expression") or "neutral"),
                gesture=str(args.get("gesture") or "none"),
                approved=bool(args.get("approved", True)),
            )
            return {"ok": True, **res}
        if op == "next":
            return {"ok": True, **performer.next_cue()}
        if op == "plan_episode":
            return {"ok": True, **performer.plan_episode(str(args.get("title") or ""), str(args.get("script") or ""))}
        if op == "rhubarb_track":
            cues = args.get("cues")
            if not isinstance(cues, list):
                raise ValueError("cues must be a list of {start, end, value} objects")
            gen = int(args.get("generation", performer.generation))
            cue_id = int(args.get("cue_id", 0))
            track = build_coarticulated_rhubarb_track(
                cues,
                generation=gen,
                cue_id=cue_id,
                fps=int(args.get("fps", 30)),
                max_blend_ms=int(args.get("max_blend_ms", 80)),
            )
            attached = performer.attach_expression_track(track)
            return {"ok": True, "attached": attached, "track": track}
        if op == "batch":
            cmds = args.get("commands")
            if not isinstance(cmds, list):
                raise ValueError("commands must be a list of command objects")
            outcome = gate.apply_state_update(cmds)
            if outcome.get("stop_won"):
                publish_session_ui_event(rt, "avatar.override", outcome["result"], session_id=session_id)
            return {"ok": True, **outcome}
        return {"ok": False, "status_code": 400, "error": f"Unknown avatar performer op: {op}"}
    except StaleGenerationError as exc:
        return {
            "ok": False,
            "status_code": 409,
            "error": str(exc),
            "expected_generation": exc.expected_generation,
            "actual_generation": exc.actual_generation,
        }
    except PermissionError as exc:
        return {"ok": False, "status_code": 403, "error": str(exc)}
    except KeyError as exc:
        return {"ok": False, "status_code": 404, "error": str(exc)}
    except (ValueError, TypeError) as exc:
        return {"ok": False, "status_code": 400, "error": str(exc)}


def avatar_perform_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    raw_op = str(args.get("op") or "").strip().lower()
    if raw_op:
        return _handle_performer_op(rt, raw_op, args)
    action = normalize_avatar_action(args)
    if not action:
        return {
            "ok": False,
            "error": (
                f"Specify at least one valid move ({', '.join(AVATAR_MOVES)}), "
                f"gesture ({', '.join(AVATAR_GESTURES)}), or emotion ({', '.join(AVATAR_EMOTIONS)})."
            ),
        }
    performer = getattr(rt, "avatar_performer", None)
    if performer is not None and performer.muted:
        return {
            "ok": False,
            "status_code": 409,
            "error": "Avatar performance muted by human override latch; call op='resume' with human_confirmed=true.",
            "generation": performer.generation,
            "muted": True,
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
            logger.debug("Unable to resolve main chat session for avatar_perform_tool", exc_info=True)
            sid = ""
    payload = {**action, "ts": time.time()}
    if sid and hub is not None:
        try:
            if gen > 0:
                hub.publish(sid, "avatar.action", payload, generation=gen)
            else:
                hub.publish(sid, "avatar.action", payload)
        except Exception:
            logger.debug("Failed to publish avatar.action event for %s", sid, exc_info=True)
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
        except (TypeError, ValueError) as exc:
            logger.debug("Ignoring invalid avatar_hud accent %r: %s", accent, exc)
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
    performer = getattr(rt, "avatar_performer", None)
    if performer is not None and (performer.muted or performer.mode == "human_pilot"):
        return
    try:
        rt.avatar_link.feel(str(emotion))
    except Exception:
        logger.debug("Best-effort avatar_link.feel(%r) skipped", emotion, exc_info=True)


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
        if not getattr(getattr(rt, "avatar_performer", None), "muted", False):
            aliases = {"warm": "joy", "calm": "neutral", "focused": "thinking", "curious": "thinking", "concerned": "sad"}
            action = normalize_avatar_action({"emotion": aliases.get(str(emotion), emotion)})
            if action:
                publish_session_ui_event(rt, "avatar.action", action)
    return live

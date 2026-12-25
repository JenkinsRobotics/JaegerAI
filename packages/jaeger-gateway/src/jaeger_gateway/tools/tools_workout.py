"""Typed conversational agent tools for Project Presence workout sessions.

Registered on-demand (outside static ``DEFAULT_DOMAIN_TOOLSETS``) so adding workout
management adds zero static system-prompt bloat and keeps ``scripts/prompt_surface.py check``
100% unchanged while remaining discoverable and callable via Jaeger's ToolRegistry.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from jaeger_tools.registry import current_tool_session

from ..runtime_modules.workout_session import (
    WorkoutConflictError,
    WorkoutNotFoundError,
    WorkoutSessionService,
)
from . import ToolRegFn


def _resolve_service(runtime: Any, explicit: WorkoutSessionService | None = None) -> WorkoutSessionService:
    if explicit is not None:
        return explicit
    existing = getattr(runtime, "workout_service", None)
    if isinstance(existing, WorkoutSessionService):
        return existing
    svc = WorkoutSessionService(runtime.store)
    runtime.workout_service = svc
    return svc


def _default_owner_profile(runtime: Any, args: Mapping[str, Any]) -> tuple[str, str]:
    owner_id = str(args.get("owner_id") or getattr(runtime, "default_owner_id", None) or "owner").strip()
    profile = str(args.get("profile") or "default").strip()
    return owner_id, profile


def _handle_workout_status(
    runtime: Any,
    service: WorkoutSessionService | None,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    svc = _resolve_service(runtime, service)
    owner_id, profile = _default_owner_profile(runtime, args)
    wid = str(args.get("workout_id") or "").strip()
    title = str(args.get("title") or "").strip()
    try:
        if wid:
            return {"ok": True, "workout": svc.get_workout(wid, owner_id=owner_id, profile=profile)}
        if title:
            found = svc.find_by_title(title, owner_id=owner_id, profile=profile)
            if found is None:
                return {"ok": False, "error": f"Workout {title!r} not found"}
            return {"ok": True, "workout": found}
        items = svc.list_workouts(
            owner_id=owner_id,
            profile=profile,
            session_id=str(args.get("session_id") or "").strip() or None,
            include_terminal=bool(args.get("include_terminal", True)),
            limit=int(args.get("limit") or 20),
        )
        return {"ok": True, "workouts": items, "count": len(items)}
    except (PermissionError, WorkoutNotFoundError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}


def _handle_workout_manage(
    runtime: Any,
    service: WorkoutSessionService | None,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    svc = _resolve_service(runtime, service)
    owner_id, profile = _default_owner_profile(runtime, args)
    action = str(args.get("action") or "").strip().lower()
    surface = str(args.get("surface") or "chat").strip()
    try:
        if action == "propose":
            sid = str(
                args.get("session_id")
                or current_tool_session()
                or runtime.store.main_chat_session()["session_id"]
            ).strip()
            wk = svc.create_workout(
                owner_id=owner_id,
                profile=profile,
                session_id=sid,
                title=args.get("title") or "Workout",
                duration_s=args.get("duration_s", 300.0),
                next_rest_s=args.get("next_rest_s", 60.0),
                cue_mode=args.get("cue_mode", "normal"),
                camera_enabled=False,
                save_memory_authorized=bool(args.get("save_memory_authorized", False)),
                external_playback=args.get("external_playback"),
                surface=surface,
            )
            return {"ok": True, "action": "propose", "workout": wk}

        if action == "recall_preferences":
            return {"ok": True, **svc.recall_approved_preferences(owner_id=owner_id, profile=profile)}

        wid = str(args.get("workout_id") or "").strip()
        if not wid and args.get("title"):
            found = svc.find_by_title(str(args["title"]), owner_id=owner_id, profile=profile)
            if found is not None:
                wid = str(found["workout_id"])
        if not wid:
            return {"ok": False, "error": "workout_id or title is required"}

        if action == "update":
            if "expected_revision" not in args or args.get("expected_revision") is None:
                return {"ok": False, "error": "expected_revision is required for update"}
            wk = svc.update_workout(
                wid,
                owner_id=owner_id,
                profile=profile,
                expected_revision=int(args["expected_revision"]),
                next_rest_s=args.get("next_rest_s"),
                cue_mode=args.get("cue_mode"),
                save_memory_authorized=args.get("save_memory_authorized"),
                external_playback=args.get("external_playback"),
                surface=surface,
            )
            return {"ok": True, "action": "update", "workout": wk}

        if action == "emitter":
            return svc.acquire_emitter(
                wid,
                owner_id=owner_id,
                profile=profile,
                emitter_id=args.get("emitter_id"),
                surface=surface,
                since_revision=args.get("since_revision"),
                release=bool(args.get("release", False)),
            )

        if action in ("ready", "start", "pause", "resume", "finish", "cancel"):
            return svc.transition(
                wid,
                owner_id=owner_id,
                profile=profile,
                action=action,
                action_id=args.get("action_id"),
                expected_revision=args.get("expected_revision"),
                emitter_id=args.get("emitter_id"),
                surface=surface,
                approved_preferences=args.get("approved_preferences"),
            )
        return {"ok": False, "error": f"Unsupported workout action: {action!r}"}
    except (PermissionError, WorkoutConflictError, WorkoutNotFoundError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}


def register_workout_tools(
    runtime: Any,
    reg: ToolRegFn,
    *,
    service: WorkoutSessionService | None = None,
) -> None:
    """Register ``workout_status`` and ``workout_manage`` on the runtime ToolRegistry."""
    reg(
        "workout_status",
        "Inspect the owner's current or saved workout plan, remaining monotonic timer, rest interval, cue mode, camera-off status, and separately observed Apple TV playback state.",
        {
            "type": "object",
            "properties": {
                "workout_id": {"type": "string"},
                "title": {"type": "string"},
                "session_id": {"type": "string"},
                "include_terminal": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
            },
        },
        lambda args: _handle_workout_status(runtime, service, args),
        read_only=True,
        source="jaeger-presence",
    )
    reg(
        "workout_manage",
        "Propose, confirm (ready), start, pause, resume, update rest/cue/memory permissions, transfer cue emitter, finish, cancel, or recall approved workout preferences for the current owner.",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "propose",
                        "ready",
                        "start",
                        "pause",
                        "resume",
                        "update",
                        "emitter",
                        "finish",
                        "cancel",
                        "recall_preferences",
                    ],
                },
                "workout_id": {"type": "string"},
                "title": {"type": "string"},
                "session_id": {"type": "string"},
                "duration_s": {"type": "number"},
                "next_rest_s": {"type": "number"},
                "cue_mode": {"type": "string", "enum": ["quiet", "normal"]},
                "save_memory_authorized": {"type": "boolean"},
                "external_playback": {"type": "object"},
                "expected_revision": {"type": "integer"},
                "action_id": {"type": "string"},
                "emitter_id": {"type": "string"},
                "since_revision": {"type": "integer"},
                "release": {"type": "boolean"},
                "surface": {"type": "string"},
                "approved_preferences": {"type": "object"},
            },
            "required": ["action"],
        },
        lambda args: _handle_workout_manage(runtime, service, args),
        read_only=False,
        source="jaeger-presence",
    )


__all__ = ["register_workout_tools"]

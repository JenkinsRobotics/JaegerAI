# health: allow JH009 -- route registrations kept in one module for the 0.0.9 local autonomy board work; split tracked separately
"""Modular aiohttp route registrations for autonomy, task board, kanban, reminders, work review, agent bus, and cognition."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import wraps
from typing import Any

from aiohttp import web

from . import work_review
from .extensions import ExtensionRegistry
from .routes_helpers import (
    governor_estop_active,
    has_owner_access,
    optional_json_body,
    owner_local_only,
    strict_json_object,
    valid_execution_choice,
)


def register_autonomy_board_routes(
    app: web.Application,
    *,
    store: Any,
    governor: Any = None,
    cognition_loop: Any = None,
    initiative_engine: Any = None,
    world_model: Any = None,
    global_bus: Any = None,
    droid_embodiment: Any = None,
    awareness_provider: Callable[[], dict[str, Any]] | None = None,
    briefing_provider: Callable[[], dict[str, Any]] | None = None,
    cognition_predictions_getter: Callable[[], dict[str, Any]] | None = None,
    autodream_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    elevated_toggler: Callable[[bool], dict[str, Any]] | None = None,
    execution_mode_setter: Callable[..., dict[str, Any]] | None = None,
    decision_digest_getter: Callable[[], dict[str, Any]] | None = None,
    autonomy_grants_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    kanban_board_provider: Callable[[], Any] | None = None,
    extensions: ExtensionRegistry,
    reminder_store: Any = None,
    work_reminders_reader: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    agent_bus_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
    """Register `/v1/autonomy/*`, `/v1/board*`, `/v1/reminders*`, `/v1/work/*`, `/v1/agents/messages*`, and `/v1/cognition/*`."""

    def owner_required(handler):
        @wraps(handler)
        async def checked(request: web.Request) -> web.Response:
            if not has_owner_access(request):
                return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
            return await handler(request)

        return checked

    async def check_board() -> web.Response | None:
        if kanban_board_provider is None:
            return web.json_response({"error": "Work Board is unavailable."}, status=501)
        if not await asyncio.to_thread(extensions.is_enabled, "kanban"):
            return web.json_response({"error": "Enable Work Board in Extensions."}, status=409)
        return None

    async def perform_board_action(method: str, *args: Any, read_only: bool = False, **kwargs: Any) -> Any:
        assert kanban_board_provider is not None
        return await extensions.perform(
            "kanban", lambda: getattr(kanban_board_provider(), method)(*args, **kwargs), read_only=read_only,
        )

    @owner_required
    async def get_board(request: web.Request) -> web.Response:
        if (blocked := await check_board()) is not None:
            return blocked
        return web.json_response(await perform_board_action("summary", read_only=True))

    @owner_required
    async def create_board_card(request: web.Request) -> web.Response:
        if (blocked := await check_board()) is not None:
            return blocked
        body = await request.json()
        try:
            card = await perform_board_action(
                "create_card",
                str(body.get("title") or ""), column=str(body.get("column") or "todo"),
                priority=int(body.get("priority") or 2),
                tags=body.get("tags") if isinstance(body.get("tags"), list) else (),
                notes=str(body.get("notes") or ""),
            )
            return web.json_response({"ok": True, "card": card.to_dict()}, status=201)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    @owner_required
    async def move_board_card(request: web.Request) -> web.Response:
        if (blocked := await check_board()) is not None:
            return blocked
        body = await request.json()
        try:
            card = await perform_board_action(
                "move_card",
                request.match_info["card_id"], str(body.get("column") or "in_progress"),
                notes=str(body["notes"]) if body.get("notes") is not None else None,
            )
            return web.json_response({"ok": True, "card": card.to_dict()})
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    @owner_required
    async def delete_board_card(request: web.Request) -> web.Response:
        if (blocked := await check_board()) is not None:
            return blocked
        cid = request.match_info["card_id"]
        ok = await perform_board_action("delete_card", cid)
        return web.json_response({"ok": ok, "deleted": cid}, status=200 if ok else 404)

    @owner_required
    async def list_reminders_route(request: web.Request) -> web.Response:
        if reminder_store is None:
            return web.json_response({"ok": True, "reminders": [], "count": 0})
        rows = [r.to_dict() for r in reminder_store.list_reminders(status=request.query.get("status", "pending") or None)]
        return web.json_response({"ok": True, "reminders": rows, "count": len(rows)})

    @owner_required
    async def create_reminder_route(request: web.Request) -> web.Response:
        if reminder_store is None:
            return web.json_response({"ok": False, "error": "reminders unavailable"}, status=501)
        body = await request.json()
        try:
            rem = reminder_store.schedule(
                str(body.get("message") or ""),
                in_minutes=float(body["in_minutes"]) if body.get("in_minutes") is not None else None,
                at_iso=str(body["at_iso"]) if body.get("at_iso") else None,
            )
            return web.json_response({"ok": True, "reminder": rem.to_dict()}, status=201)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    @owner_required
    async def cancel_reminder_route(request: web.Request) -> web.Response:
        if reminder_store is None:
            return web.json_response({"ok": False, "error": "reminders unavailable"}, status=501)
        rid = request.match_info["reminder_id"]
        ok = reminder_store.cancel(rid)
        return web.json_response({"ok": ok, "cancelled": rid}, status=200 if ok else 404)

    async def review_work(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Personal Work review requires local owner access."}, status=403)
        if request.method == "GET":
            result = await asyncio.to_thread(work_review.snapshot, store)
        else:
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            try:
                result = await asyncio.to_thread(work_review.change, store, body)
            except ValueError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **result}, headers={"Cache-Control": "no-store"})

    async def work_reminders(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Apple Reminders requires local owner access."}, status=403)
        if work_reminders_reader is None:
            return web.json_response({"ok": False, "error": "Apple Reminders is unavailable on this Gateway."}, status=501)
        name = request.query.get("list", "").strip()
        if len(name) > 200:
            return web.json_response({"ok": False, "error": "Invalid reminder list name."}, status=400)
        args = {"action": "list", "list_name": name} if name else {"action": "list_lists"}
        result = await asyncio.to_thread(work_reminders_reader, args)
        return web.json_response(result, status=200 if result.get("ok") else 503, headers={"Cache-Control": "no-store"})

    @owner_required
    async def get_agent_messages(request: web.Request) -> web.Response:
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        try:
            limit = max(1, min(int(request.query.get("limit") or "50"), 500))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "Invalid 'limit' query parameter."}, status=400)
        payload = {
            "to": request.query.get("to") or "", "from": request.query.get("from") or "",
            "status": request.query.get("status") or "", "kind": request.query.get("kind") or "", "limit": limit,
        }
        try:
            return web.json_response(await asyncio.to_thread(agent_bus_handler, "list", payload))
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    @owner_required
    async def post_agent_message(request: web.Request) -> web.Response:
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        body = await request.json()
        try:
            return web.json_response(await asyncio.to_thread(agent_bus_handler, "send", dict(body or {})))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    @owner_required
    async def post_agent_message_ack(request: web.Request) -> web.Response:
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        body = await optional_json_body(request)
        body["message_id"] = request.match_info["message_id"]
        try:
            res = await asyncio.to_thread(agent_bus_handler, "ack", body)
            return web.json_response(res, status=200 if res.get("ok") else 404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    @owner_required
    async def get_agent_restart_status(request: web.Request) -> web.Response:
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        try:
            return web.json_response(await asyncio.to_thread(agent_bus_handler, "restart_status", {}))
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def post_agent_restart_request(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Restart coordination requires owner access."}, status=403)
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        try:
            return web.json_response(await asyncio.to_thread(agent_bus_handler, "restart_request", await optional_json_body(request)))
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    @owner_required
    async def get_cognition_briefing(request: web.Request) -> web.Response:
        if briefing_provider is None:
            return web.json_response({"ok": True, "summary": "", "recent_actions": [], "active_goals": []})
        return web.json_response({"ok": True, **(await asyncio.to_thread(briefing_provider))})

    @owner_required
    async def get_cognition_predictions(request: web.Request) -> web.Response:
        if cognition_predictions_getter is None:
            return web.json_response({"ok": True, "predictions": []})
        try:
            return web.json_response(await asyncio.to_thread(cognition_predictions_getter))
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    @owner_required
    async def get_autodream_status(request: web.Request) -> web.Response:
        if autodream_handler is None:
            return web.json_response({"ok": False, "error": "autodream unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(autodream_handler, "status", {}))

    @owner_required
    async def post_autodream_run(request: web.Request) -> web.Response:
        if autodream_handler is None:
            return web.json_response({"ok": False, "error": "autodream unavailable"}, status=501)
        res = await asyncio.to_thread(autodream_handler, "run", {})
        return web.json_response(res, status=200 if res.get("ok") else 409)

    @owner_required
    async def post_autodream_proposal_decision(request: web.Request) -> web.Response:
        if autodream_handler is None:
            return web.json_response({"ok": False, "error": "autodream unavailable"}, status=501)
        decision = request.match_info["decision"]
        if decision not in ("approve", "reject"):
            return web.json_response({"ok": False, "error": "decision must be approve or reject"}, status=400)
        res = await asyncio.to_thread(autodream_handler, decision, {"proposal_id": request.match_info["proposal_id"]})
        return web.json_response(res, status=200 if res.get("ok") else 404)

    @owner_required
    async def get_cognition_state(request: web.Request) -> web.Response:
        if cognition_loop is None:
            return web.json_response({"ok": True, "cognition": {}, "world": {}})
        return web.json_response({
            "ok": True,
            "cognition": cognition_loop.state.to_dict(),
            "autonomy": initiative_engine.status() if initiative_engine is not None else {},
            "world": world_model.snapshot() if world_model is not None else {},
            "perceptions": [p.to_dict() for p in (world_model.recent_perceptions(limit=12) if world_model else [])],
        })

    @owner_required
    async def get_cognition_actions(request: web.Request) -> web.Response:
        if initiative_engine is None:
            return web.json_response({"ok": True, "actions": [], "status": {}})
        limit = int(request.query.get("limit", "30"))
        return web.json_response({"ok": True, "status": initiative_engine.status(), "actions": initiative_engine.list_actions(limit=limit)})

    async def post_cognition_autonomy(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Autonomy control requires owner access."}, status=403)
        if initiative_engine is None:
            return web.json_response({"ok": False, "error": "initiative engine unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        elevated_res: dict[str, Any] | None = None
        if "elevated" in body or "autonomy_mode" in body:
            if not owner_local_only(request):
                return web.json_response({"ok": False, "error": "Execution mode toggle is owner-local only."}, status=403)
            if not valid_execution_choice(body):
                return web.json_response({"ok": False, "error": "Specify one autonomy_mode or a boolean elevated."}, status=400)
            if "autonomy_mode" in body and execution_mode_setter is not None:
                elevated_res = execution_mode_setter(mode=body["autonomy_mode"])
            elif "elevated" in body and elevated_toggler is not None:
                elevated_res = elevated_toggler(body["elevated"])
            if elevated_res is None:
                return web.json_response({"ok": False, "error": "execution mode unavailable"}, status=501)
            if not elevated_res.get("ok", True):
                return web.json_response(elevated_res, status=400)
        keys = ("enabled", "cooldown_s", "max_actions_per_hour", "active_start_hour", "active_end_hour", "auto_goal_mode", "auto_goal_cooldown_s", "max_active_goals", "maintenance_interval_s")
        kwargs = {k: body[k] for k in keys if k in body}
        if kwargs:
            initiative_engine.update_config(**kwargs)
        triggered: dict[str, Any] | None = None
        if body.get("trigger_now"):
            if governor_estop_active(governor):
                return web.json_response({"ok": False, "error": "estop_active"}, status=409)
            ctx = {
                "world": world_model.snapshot() if world_model is not None else {},
                "resources": governor.snapshot() if governor is not None else {},
                "trigger": "owner_manual_step",
            }
            triggered = await initiative_engine.evaluate_tick(ctx, force=True)
        return web.json_response({
            "ok": True, "status": initiative_engine.status(),
            **({"execution_mode": elevated_res} if elevated_res is not None else {}),
            **({"triggered": triggered} if triggered is not None else {}),
        })

    @owner_required
    async def post_perception(request: web.Request) -> web.Response:
        if cognition_loop is None:
            return web.json_response({"ok": False, "error": "cognition loop unavailable"}, status=501)
        body = await request.json()
        ev = cognition_loop.ingest_perception(
            modality=str(body.get("modality") or "owner"), kind=str(body.get("kind") or "event"),
            payload=dict(body.get("payload") or {}), salience=float(body.get("salience", 0.6)),
        )
        return web.json_response({"ok": True, "perception": ev.to_dict()}, status=201)

    @owner_required
    async def get_cognition_awareness(request: web.Request) -> web.Response:
        if awareness_provider is not None:
            return web.json_response({"ok": True, **awareness_provider()})
        return web.json_response({
            "ok": True, "brief": "", "recent_reflections": [],
            "droid_reflex": droid_embodiment.reflex.status() if droid_embodiment is not None and hasattr(droid_embodiment, "reflex") else None,
            "world_perceptions": [], "global_event_seq": global_bus.latest_seq() if global_bus is not None else 0,
        })

    @owner_required
    async def autonomy_digest(request: web.Request) -> web.Response:
        if decision_digest_getter is None:
            return web.json_response({"ok": False, "error": "decision digest unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(decision_digest_getter))

    @owner_required
    async def autonomy_grants_get(request: web.Request) -> web.Response:
        if autonomy_grants_handler is None:
            return web.json_response({"ok": False, "error": "standing grants unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(autonomy_grants_handler, "list", {}))

    async def autonomy_grants_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Standing grants require owner access."}, status=403)
        if autonomy_grants_handler is None:
            return web.json_response({"ok": False, "error": "standing grants unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await asyncio.to_thread(autonomy_grants_handler, str(body.get("action") or "upsert").strip().lower(), body)
        except (ValueError, PermissionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    @owner_required
    async def autonomy_subagents_get(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        action = "workbench" if request.query.get("view") == "workbench" else "list"
        data = await asyncio.to_thread(autonomy_subagents_handler, action, {})
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def autonomy_dispatch_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Autonomous dispatch requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        if governor_estop_active(governor):
            return web.json_response(
                {"ok": False, "error": "estop_active", "detail": "Autonomous dispatch is paused while Emergency Stop is active."},
                status=409,
            )
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await asyncio.to_thread(autonomy_subagents_handler, "dispatch", body)
        except (ValueError, RuntimeError, PermissionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def autonomy_subagent_message_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Subagent steering requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            action = "control" if {"started_at", "control_revision"}.intersection(body) else "message"
            res = await asyncio.to_thread(autonomy_subagents_handler, action, {**body, "agent_id": request.match_info["agent_id"]})
            if action == "control" and not res.get("ok"):
                return web.json_response(res, status=409)
        except (ValueError, KeyError, RuntimeError, PermissionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    @owner_required
    async def autonomy_subagent_get(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        data = await asyncio.to_thread(
            autonomy_subagents_handler, "get", {"agent_id": request.match_info["agent_id"]}
        )
        if not data.get("ok"):
            status = 404 if data.get("not_found") else 400
            return web.json_response(
                {"ok": False, "error": data.get("error", "Subagent not found.")},
                status=status,
                headers={"Cache-Control": "no-store"},
            )
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def autonomy_subagent_stop_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Stopping subagents requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        raw = await request.read()
        if raw.strip():
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
        else:
            body = {}
        try:
            res = await asyncio.to_thread(
                autonomy_subagents_handler, "stop", {**body, "agent_id": request.match_info["agent_id"]}
            )
        except (ValueError, KeyError, RuntimeError, PermissionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if not res.get("ok"):
            if res.get("not_found"):
                return web.json_response({"ok": False, "error": res.get("error", "Subagent not found.")}, status=404)
            return web.json_response(
                {k: v for k, v in res.items() if k not in ("not_found", "conflict")},
                status=409,
            )
        return web.json_response(res)

    async def autonomy_subagent_resume_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Resuming subagents requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        if governor_estop_active(governor):
            return web.json_response(
                {"ok": False, "error": "estop_active", "detail": "Subagent resume is paused while Emergency Stop is active."},
                status=409,
            )
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await asyncio.to_thread(
                autonomy_subagents_handler, "resume", {**body, "agent_id": request.match_info["agent_id"]}
            )
        except (ValueError, KeyError, RuntimeError, PermissionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if not res.get("ok"):
            if res.get("not_found"):
                return web.json_response({"ok": False, "error": res.get("error", "Subagent not found.")}, status=404)
            return web.json_response(
                {k: v for k, v in res.items() if k not in ("not_found", "conflict")},
                status=409 if res.get("conflict") else 400,
            )
        return web.json_response(res)

    @owner_required
    async def autonomy_board_get(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        query_payload = {
            k: v
            for k in ("ledger_status", "state", "goal_id", "task_key")
            if (v := request.query.get(k, "").strip())
        }
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_list", query_payload)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    @owner_required
    async def autonomy_board_get_by_key(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "board_get_by_key",
            {"task_key": request.match_info["task_key"]},
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 404))

    async def hermes_backlog(request: web.Request) -> web.Response:
        # Deliberately no move, claim, auto-run or bulk-create operations here.
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Local owner required."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "Task board unavailable."}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        result = await asyncio.to_thread(autonomy_subagents_handler, "hermes_backlog", body)
        return web.json_response(result, status=200 if result.get("ok") else int(result.get("status") or 400))

    async def autonomy_plans(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Work plan review requires the local owner."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        if request.method == "GET":
            result = await asyncio.to_thread(autonomy_subagents_handler, "plan_list", {})
        else:
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            result = await asyncio.to_thread(autonomy_subagents_handler, "plan_move", {"plan_id": request.match_info["plan_id"], "move": body.get("move")})
        return web.json_response(result, status=200 if result.get("ok") else int(result.get("status") or 400))

    async def autonomy_objective_plan_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Objective planning requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "objectives unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        mode = str(body.get("mode") or "agent").strip().lower()
        estop_active = governor_estop_active(governor)
        if mode in ("agent", "build") and estop_active:
            return web.json_response({"ok": False, "code": "estop_active", "error": "estop_active"}, status=409)
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "objective_plan",
            {**body, "estop_active": estop_active},
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_objectives_list_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Objectives require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "objectives unavailable"}, status=501)
        raw_limit = request.query.get("limit")
        try:
            limit = int(raw_limit) if raw_limit is not None else 50
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid limit"}, status=400)
        res = await asyncio.to_thread(autonomy_subagents_handler, "objective_list", {"limit": limit})
        return web.json_response(res, headers={"Cache-Control": "no-store"})

    async def autonomy_objective_rollup_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Objective rollup requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "objectives unavailable"}, status=501)
        objective_id = request.match_info["objective_id"]
        res = await asyncio.to_thread(autonomy_subagents_handler, "objective_rollup", {"objective_id": objective_id})
        return web.json_response(
            res,
            status=200 if res.get("ok") else int(res.get("status") or 404),
            headers={"Cache-Control": "no-store"},
        )

    async def autonomy_objective_advance_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Objective gate advance requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "objectives unavailable"}, status=501)
        if governor_estop_active(governor):
            return web.json_response({"ok": False, "code": "estop_active", "error": "estop_active"}, status=409)
        body = await optional_json_body(request)
        if isinstance(body, web.Response):
            return body
        objective_id = request.match_info["objective_id"]
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "objective_gate_advance",
            {**(body or {}), "objective_id": objective_id},
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_add_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task board writes require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_add", body)
        return web.json_response(res, status=201 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_move_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task board updates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_move", {**body, "item_id": request.match_info["item_id"]})
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_link_message_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task board updates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "board_link_message",
            {**body, "item_id": request.match_info["item_id"]},
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    @owner_required
    async def autonomy_board_comments_get(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        payload: dict[str, Any] = {"item_id": request.match_info["item_id"]}
        if limit := request.query.get("limit", "").strip():
            payload["limit"] = limit
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_comments_list", payload)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_comments_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task board updates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "board_comment_add",
            {**body, "item_id": request.match_info["item_id"]},
        )
        return web.json_response(res, status=201 if res.get("ok") else int(res.get("status") or 400))

    @owner_required
    async def autonomy_board_attachments_get(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        payload: dict[str, Any] = {"item_id": request.match_info["item_id"]}
        if limit := request.query.get("limit", "").strip():
            payload["limit"] = limit
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_attachments_list", payload)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_attachments_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task board updates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "board_attachment_add",
            {**body, "item_id": request.match_info["item_id"]},
        )
        return web.json_response(res, status=201 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_attachment_delete(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task board updates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "board_attachment_delete",
            {
                "item_id": request.match_info["item_id"],
                "attachment_id": request.match_info["attachment_id"],
            },
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    @owner_required
    async def autonomy_board_events_get(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        payload: dict[str, Any] = {}
        if item_id := request.match_info.get("item_id"):
            payload["item_id"] = item_id
        for k in ("event_type", "limit"):
            if v := request.query.get(k, "").strip():
                payload[k] = v
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_events_list", payload)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    @owner_required
    async def autonomy_board_notifications_get(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        payload: dict[str, Any] = {}
        for k in ("recipient", "unread_only", "limit"):
            if v := request.query.get(k, "").strip():
                payload[k] = v
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_notifications_list", payload)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_notification_ack_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task board updates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "board_notification_ack",
            {"notification_id": request.match_info["notification_id"]},
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_notifications_ack_all_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task board updates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body: dict[str, Any] = {}
        if request.can_read_body:
            raw = await request.text()
            if raw.strip():
                parsed = await strict_json_object(request)
                if isinstance(parsed, web.Response):
                    return parsed
                body = parsed
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_notifications_ack_all", body)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    @owner_required
    async def autonomy_board_reviews_get(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        payload: dict[str, Any] = {}
        if item_id := request.match_info.get("item_id"):
            payload["item_id"] = item_id
        for k in ("status", "reviewer", "limit"):
            if v := request.query.get(k, "").strip():
                payload[k] = v
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_reviews_list", payload)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_review_request_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task review actions require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body: dict[str, Any] = {}
        if request.can_read_body:
            raw = await request.text()
            if raw.strip():
                parsed = await strict_json_object(request)
                if isinstance(parsed, web.Response):
                    return parsed
                body = parsed
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "board_review_request",
            {**body, "item_id": request.match_info["item_id"]},
        )
        return web.json_response(res, status=201 if res.get("ok") else int(res.get("status") or 400))

    async def _autonomy_board_review_decide_post(request: web.Request, action_name: str) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task review actions require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body: dict[str, Any] = {}
        if request.can_read_body:
            raw = await request.text()
            if raw.strip():
                parsed = await strict_json_object(request)
                if isinstance(parsed, web.Response):
                    return parsed
                body = parsed
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            action_name,
            {**body, "item_id": request.match_info["item_id"]},
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_review_approve_post(request: web.Request) -> web.Response:
        return await _autonomy_board_review_decide_post(request, "board_review_approve")

    async def autonomy_board_review_request_changes_post(request: web.Request) -> web.Response:
        return await _autonomy_board_review_decide_post(request, "board_review_request_changes")

    async def autonomy_templates(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Task templates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = {}
        if request.method == "PUT":
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
        action = {"GET": "template_list", "PUT": "template_save", "POST": "template_run"}[request.method]
        res = await asyncio.to_thread(autonomy_subagents_handler, action, {**body, "template_id": request.match_info.get("template_id")})
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_workers_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Worker roster edits require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "worker roster unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(autonomy_subagents_handler, "workers_upsert", body)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_assignment_message_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Assignment messaging requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "assignments unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(autonomy_subagents_handler, "assignment_message", {**body, "assignment_id": request.match_info["assignment_id"]})
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_undo_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Undo requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "undo unavailable"}, status=501)
        res = await asyncio.to_thread(autonomy_subagents_handler, "undo_config", {"undo_id": request.match_info["undo_id"]})
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_check_back_cancel_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Check-back cancel requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "check-backs unavailable"}, status=501)
        res = await asyncio.to_thread(autonomy_subagents_handler, "check_back_cancel", {"check_id": request.match_info["check_id"]})
        return web.json_response(res, status=200 if res.get("ok") else 400)

    app.router.add_get("/v1/board", get_board)
    app.router.add_post("/v1/board/cards", create_board_card)
    app.router.add_post("/v1/board/cards/{card_id}/move", move_board_card)
    app.router.add_delete("/v1/board/cards/{card_id}", delete_board_card)
    app.router.add_get("/v1/reminders", list_reminders_route)
    app.router.add_post("/v1/reminders", create_reminder_route)
    app.router.add_delete("/v1/reminders/{reminder_id}", cancel_reminder_route)
    app.router.add_get("/v1/work/review", review_work)
    app.router.add_post("/v1/work/review", review_work)
    app.router.add_get("/v1/work/apple-reminders", work_reminders)
    app.router.add_get("/v1/agents/messages", get_agent_messages)
    app.router.add_post("/v1/agents/messages", post_agent_message)
    app.router.add_post("/v1/agents/messages/{message_id}/ack", post_agent_message_ack)
    app.router.add_get("/v1/agents/restart-status", get_agent_restart_status)
    app.router.add_post("/v1/agents/restart-request", post_agent_restart_request)
    app.router.add_get("/v1/autonomy/digest", autonomy_digest)
    app.router.add_get("/v1/autonomy/grants", autonomy_grants_get)
    app.router.add_post("/v1/autonomy/grants", autonomy_grants_post)
    app.router.add_get("/v1/autonomy/subagents", autonomy_subagents_get)
    app.router.add_post("/v1/autonomy/dispatch", autonomy_dispatch_post)
    app.router.add_get("/v1/autonomy/subagents/{agent_id}", autonomy_subagent_get)
    app.router.add_post("/v1/autonomy/subagents/{agent_id}/message", autonomy_subagent_message_post)
    app.router.add_post("/v1/autonomy/subagents/{agent_id}/stop", autonomy_subagent_stop_post)
    app.router.add_post("/v1/autonomy/subagents/{agent_id}/resume", autonomy_subagent_resume_post)
    app.router.add_get("/v1/autonomy/board", autonomy_board_get)
    app.router.add_post("/v1/autonomy/board/hermes", hermes_backlog)
    app.router.add_get("/v1/autonomy/board/plans", autonomy_plans)
    app.router.add_post("/v1/autonomy/board/plans/{plan_id}", autonomy_plans)
    app.router.add_post("/v1/autonomy/objectives/plan", autonomy_objective_plan_post)
    app.router.add_get("/v1/autonomy/objectives", autonomy_objectives_list_get)
    app.router.add_get("/v1/autonomy/objectives/{objective_id}/rollup", autonomy_objective_rollup_get)
    app.router.add_post("/v1/autonomy/objectives/{objective_id}/advance", autonomy_objective_advance_post)
    app.router.add_post("/v1/autonomy/board/items", autonomy_board_add_post)
    app.router.add_get("/v1/autonomy/board/items/by-key/{task_key}", autonomy_board_get_by_key)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/move", autonomy_board_move_post)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/links", autonomy_board_link_message_post)
    app.router.add_get("/v1/autonomy/board/items/{item_id}/comments", autonomy_board_comments_get)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/comments", autonomy_board_comments_post)
    app.router.add_get("/v1/autonomy/board/items/{item_id}/attachments", autonomy_board_attachments_get)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/attachments", autonomy_board_attachments_post)
    app.router.add_delete("/v1/autonomy/board/items/{item_id}/attachments/{attachment_id}", autonomy_board_attachment_delete)
    app.router.add_get("/v1/autonomy/board/items/{item_id}/events", autonomy_board_events_get)
    app.router.add_get("/v1/autonomy/board/events", autonomy_board_events_get)
    app.router.add_get("/v1/autonomy/board/notifications", autonomy_board_notifications_get)
    app.router.add_post("/v1/autonomy/board/notifications/ack-all", autonomy_board_notifications_ack_all_post)
    app.router.add_post("/v1/autonomy/board/notifications/{notification_id}/ack", autonomy_board_notification_ack_post)
    app.router.add_get("/v1/autonomy/board/reviews", autonomy_board_reviews_get)
    app.router.add_get("/v1/autonomy/board/items/{item_id}/reviews", autonomy_board_reviews_get)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/review/request", autonomy_board_review_request_post)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/review/approve", autonomy_board_review_approve_post)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/review/request-changes", autonomy_board_review_request_changes_post)
    app.router.add_get("/v1/autonomy/board/templates", autonomy_templates)
    app.router.add_put("/v1/autonomy/board/templates/{template_id}", autonomy_templates)
    app.router.add_post("/v1/autonomy/board/templates/{template_id}/run", autonomy_templates)
    app.router.add_post("/v1/autonomy/workers", autonomy_workers_post)
    app.router.add_post("/v1/autonomy/undo/{undo_id}", autonomy_undo_post)
    app.router.add_post("/v1/autonomy/assignments/{assignment_id}/message", autonomy_assignment_message_post)
    app.router.add_post("/v1/autonomy/check-backs/{check_id}/cancel", autonomy_check_back_cancel_post)
    app.router.add_get("/v1/cognition/state", get_cognition_state)
    app.router.add_get("/v1/cognition/actions", get_cognition_actions)
    app.router.add_get("/v1/cognition/briefing", get_cognition_briefing)
    app.router.add_get("/v1/cognition/predictions", get_cognition_predictions)
    app.router.add_get("/v1/cognition/autodream", get_autodream_status)
    app.router.add_post("/v1/cognition/autodream/run", post_autodream_run)
    app.router.add_post("/v1/cognition/autodream/proposals/{proposal_id}/{decision}", post_autodream_proposal_decision)
    app.router.add_post("/v1/cognition/autonomy", post_cognition_autonomy)
    app.router.add_post("/v1/cognition/perceive", post_perception)
    app.router.add_get("/v1/cognition/awareness", get_cognition_awareness)


__all__ = ["register_autonomy_board_routes"]

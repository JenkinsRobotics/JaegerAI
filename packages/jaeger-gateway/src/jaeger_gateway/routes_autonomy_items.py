"""Modular aiohttp route registrations for autonomy subagents, board items, reviews, and events."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from aiohttp import web

from .routes_helpers import (
    governor_estop_active,
    has_owner_access,
    optional_json_body,
    owner_local_only,
    strict_json_object,
)


def register_autonomy_subagent_routes(
    app: web.Application,
    *,
    owner_required: Callable[[Any], Any],
    governor: Any = None,
    decision_digest_getter: Callable[[], dict[str, Any]] | None = None,
    autonomy_grants_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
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
    async def work_profiles(request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({'ok': False, 'error': 'Profiles unavailable'}, status=501)
        action, body = 'profiles', {}
        if request.method == 'POST':
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            action = 'change_profile'
        try:
            data = await asyncio.to_thread(autonomy_subagents_handler, action, body)
        except ValueError as exc:
            return web.json_response({'ok': False, 'error': str(exc)}, status=400)
        return web.json_response(data, headers={'Cache-Control': 'no-store'})

    app.router.add_get('/v1/autonomy/work-profiles', work_profiles)
    app.router.add_post('/v1/autonomy/work-profiles', work_profiles)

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

    app.router.add_get("/v1/autonomy/digest", autonomy_digest)
    app.router.add_get("/v1/autonomy/grants", autonomy_grants_get)
    app.router.add_post("/v1/autonomy/grants", autonomy_grants_post)
    app.router.add_get("/v1/autonomy/subagents", autonomy_subagents_get)
    app.router.add_post("/v1/autonomy/dispatch", autonomy_dispatch_post)
    app.router.add_get("/v1/autonomy/subagents/{agent_id}", autonomy_subagent_get)
    app.router.add_post("/v1/autonomy/subagents/{agent_id}/message", autonomy_subagent_message_post)
    app.router.add_post("/v1/autonomy/subagents/{agent_id}/stop", autonomy_subagent_stop_post)
    app.router.add_post("/v1/autonomy/subagents/{agent_id}/resume", autonomy_subagent_resume_post)


def register_autonomy_item_routes(
    app: web.Application,
    *,
    owner_required: Callable[[Any], Any],
    governor: Any = None,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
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

    app.router.add_get("/v1/autonomy/board", autonomy_board_get)
    app.router.add_post("/v1/autonomy/board/hermes", hermes_backlog)
    from .routes_autonomy_objectives import register_autonomy_objective_routes

    register_autonomy_objective_routes(
        app,
        autonomy_subagents_handler=autonomy_subagents_handler,
        governor=governor,
        has_owner_access=has_owner_access,
        owner_local_only=owner_local_only,
        governor_estop_active=governor_estop_active,
        strict_json_object=strict_json_object,
        optional_json_body=optional_json_body,
    )
    app.router.add_post("/v1/autonomy/board/items", autonomy_board_add_post)
    app.router.add_get("/v1/autonomy/board/items/by-key/{task_key}", autonomy_board_get_by_key)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/move", autonomy_board_move_post)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/links", autonomy_board_link_message_post)
    app.router.add_get("/v1/autonomy/board/items/{item_id}/comments", autonomy_board_comments_get)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/comments", autonomy_board_comments_post)
    app.router.add_get("/v1/autonomy/board/items/{item_id}/attachments", autonomy_board_attachments_get)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/attachments", autonomy_board_attachments_post)
    app.router.add_delete("/v1/autonomy/board/items/{item_id}/attachments/{attachment_id}", autonomy_board_attachment_delete)


def register_autonomy_review_routes(
    app: web.Application,
    *,
    owner_required: Callable[[Any], Any],
    governor: Any = None,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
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

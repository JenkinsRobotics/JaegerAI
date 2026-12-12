"""Local companion lifecycle and explicit desktop work controls."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from aiohttp import web

from .awake import AwakeConflict, AwakeRepository
from .awake_policy import pause_reason
from .coordinator import RunCoordinator
from .routes_helpers import owner_local_only, strict_json_object


def register_awake_routes(
    app: web.Application,
    repo: AwakeRepository,
    coordinator: RunCoordinator,
    routing: Callable[[], dict[str, Any]] | None,
    governor: Any = None,
    cognition_loop: Any = None,
) -> None:
    def snapshot(*, menu: bool = False):
        state = repo.snapshot()
        state.update(coordinator.activity_counts())
        state["model"] = (routing() if routing else {}).get("active") or None
        if menu:
            assignments = repo.menu_rows()
            for row in assignments:
                if row["state"] in ("working", "waiting") and row["request_id"]:
                    sid = row["session_id"]
                    generation = coordinator.active_generation(sid)
                    if (
                        generation
                        and coordinator.queue_state(sid)["active_request_id"]
                        == row["request_id"]
                    ):
                        row["execution_generation"] = generation
            state["assignments"] = assignments
        reason = pause_reason(state, governor.snapshot() if governor else {})
        if reason == "asleep":
            reason = None
        return {
            **state,
            "engine_running": bool(getattr(cognition_loop, "running", False)),
            "observed": "paused" if reason else state["state"],
            "pause_reason": reason,
        }

    async def handle(request: web.Request) -> web.Response:
        origin = request.headers.get("Origin")
        if not owner_local_only(request) or (
            origin is not None and origin != f"{request.scheme}://{request.host}"
        ):
            return web.json_response(
                {"error": "Local owner access required"}, status=403
            )
        headers = {"Cache-Control": "no-store"}
        if request.path == "/v1/awake/soul":
            return web.json_response(await asyncio.to_thread(repo.soul), headers=headers)
        if request.path.endswith("/journal"):
            try:
                if request.method == "POST":
                    if request.headers.get("Sec-Fetch-Site") != "same-origin":
                        return web.json_response({"error": "Use the local workbench."}, status=403)
                    body = await strict_json_object(request)
                    if isinstance(body, web.Response):
                        return body
                    if body.get("action") != "search":
                        if not await asyncio.to_thread(repo.change_journal, body):
                            return web.json_response(
                                {"error": "Check journal consent and refresh the original source."}, status=409
                            )
                        return web.json_response({"ok": True}, headers=headers)
                    filters = {k: v for k, v in body.items() if k != "action"}
                    if filters.keys() - {"q", "since", "until", "offset"}:
                        raise ValueError("Invalid filters")
                else:
                    filters = {
                        "q": request.query.get("q", ""),
                        "since": float(request.query.get("since", "0")),
                        "until": float(request.query.get("until", "1e12")),
                        "offset": int(request.query.get("offset", "0")),
                    }
                result = await asyncio.to_thread(repo.journal_page, **filters)
            except ValueError:
                return web.json_response({"error": "Invalid journal request."}, status=400)
            return web.json_response(result, headers=headers)
        if request.method == "GET":
            menu = request.path == "/v1/desktop/menu"
            return web.json_response(
                await asyncio.to_thread(snapshot, menu=menu), headers=headers
            )
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if request.path == "/v1/desktop/menu/stop":
            # Match the owner's selection, even after another turn or Gateway restart.
            sid = body.get("session_id")
            rid = body.get("request_id")
            generation = body.get("execution_generation")
            if (
                set(body) != {"session_id", "request_id", "execution_generation"}
                or not isinstance(sid, str)
                or not sid
                or not isinstance(rid, str)
                or not rid
                or type(generation) is not int
                or generation < 1
            ):
                return web.json_response(
                    {"error": "Expected a selected run"}, status=400
                )
            if coordinator.queue_state(sid)["active_request_id"] == rid:
                receipt = coordinator.cancel_active(sid, expected_generation=generation)
                if receipt["cancelled"]:
                    return web.json_response(receipt, headers=headers)
            return web.json_response(
                {"error": "Run changed. Refresh before stopping."}, status=409
            )
        try:
            receipt = await asyncio.to_thread(repo.apply, body)
        except AwakeConflict as exc:
            return web.json_response({"error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response(receipt, headers=headers)

    app.router.add_get("/v1/awake", handle)
    app.router.add_post("/v1/awake", handle)
    app.router.add_get("/v1/awake/soul", handle)
    app.router.add_get("/v1/awake/journal", handle)
    app.router.add_post("/v1/awake/journal", handle)
    app.router.add_get("/v1/desktop/menu", handle)
    app.router.add_post("/v1/desktop/menu/stop", handle)

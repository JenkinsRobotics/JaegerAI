"""Hermes RoomLink peer HTTP server routes (`/v1/room-members/*` and `/v1/runs/*`).

Allows a separate self-hosted Hermes gateway (on the same Mac or Tailnet) to seat Jaeger
into a cross-gateway Group Chat, verify Jaeger's live RoomLink capability catalog, dispatch
idempotent group-chat turns, poll run completion, and stop/revoke grants cleanly.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping

from aiohttp import web

from .phone_api_state import PhoneBridgeState
from .phone_roomlink_runtime import (
    build_room_prompt_with_history,
    extract_artifact_text_links,
    record_room_turn,
    run_jaeger_peer_turn,
)
from .phone_ws_rpc_groups_relay import (
    build_room_link_catalog,
    mint_room_invite_grant,
    revoke_room_invite_grant,
    verify_room_invite_grant,
)

logger = logging.getLogger(__name__)
ROOMLINK_RUNS_KEY = web.AppKey("jaeger_roomlink_runs", dict)


def _extract_room_grant(request: web.Request) -> str:
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.startswith("HermesRoom "):
        return auth[len("HermesRoom "):].strip()
    return ""


def _err(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": {"code": code, "message": message}}, status=status)


def _run_jaeger_peer_turn(prompt: str, state_dir: Path | None) -> str:
    """Backward-compatible wrapper around `run_jaeger_peer_turn`."""
    return run_jaeger_peer_turn(prompt, state_dir)


def register_phone_roomlink_routes(
    app: web.Application,
    *,
    state: PhoneBridgeState,
    install_id: str,
    require_auth: Callable[[web.Request], Awaitable[Any]],
    turn_runner: Callable[[str], str] | None = None,
) -> None:
    """Register `/v1/room-members/*` and `/v1/runs*` for Hermes cross-gateway Group Chats."""
    runs_lock = threading.RLock()
    runs: dict[str, dict[str, Any]] = {}
    idem_to_run: dict[str, str] = {}
    closed_keys: set[str] = set()
    active_tasks: dict[str, asyncio.Task[Any]] = {}
    runner_fn = turn_runner or (lambda prompt: _run_jaeger_peer_turn(prompt, state.state_dir))

    def _check_grant(req: web.Request, permission: str) -> dict[str, Any]:
        token = _extract_room_grant(req)
        if not token:
            raise ValueError("a scoped room grant is required")
        return verify_room_invite_grant(state, token, permission=permission)

    async def _json_body(req: web.Request) -> dict[str, Any]:
        if not req.can_read_body:
            return {}
        try:
            raw = await req.json()
            return raw if isinstance(raw, dict) else {}
        except ValueError:
            logger.debug("Invalid JSON body on RoomLink endpoint", exc_info=True)
            return {}

    async def room_capabilities(req: web.Request) -> web.Response:
        try:
            claims = _check_grant(req, "status")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        profile = str(claims.get("target_profile") or "default")
        target_id = str(claims.get("target_install_id") or install_id or "jaeger-local")
        catalog = build_room_link_catalog(target_id, profile)
        return web.json_response({
            "catalog": catalog,
            "room_id": claims.get("room_id"),
            "home_install_id": claims.get("home_install_id"),
            "authority_gateway_id": claims.get("authority_gateway_id"),
            "authority_epoch": claims.get("authority_epoch"),
            "member_id": claims.get("member_id"),
            "target_install_id": target_id,
            "target_profile": profile,
        }, headers={"Cache-Control": "no-store"})

    async def room_invitations(req: web.Request) -> web.Response:
        await require_auth(req)
        body = await _json_body(req)
        profile = str(body.get("profile") or body.get("target_profile") or "default").strip() or "default"
        info = mint_room_invite_grant(
            state,
            room_id=str(body.get("room_id") or ""),
            authority_gateway_id=str(body.get("authority_gateway_id") or install_id),
            target_install_id=install_id,
            home_install_id=str(body.get("home_install_id") or ""),
            authority_epoch=int(body.get("authority_epoch") or 1),
            member_id=str(body.get("member_id") or "jaeger"),
            grant_id=str(body.get("grant_id") or ""),
            profile=profile,
            ttl_seconds=float(body.get("ttl_seconds") or 3600.0),
            status_ttl_seconds=float(body["status_ttl_seconds"]) if body.get("status_ttl_seconds") is not None else None,
        )
        return web.json_response({
            "grant": info["grant"],
            "target_profile": info["target_profile"],
            "catalog": info["catalog"],
            "endpoint": info["endpoint"],
        }, headers={"Cache-Control": "no-store"})

    async def grant_refresh(req: web.Request) -> web.Response:
        try:
            claims = _check_grant(req, "status")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        body = await _json_body(req)
        info = mint_room_invite_grant(
            state,
            room_id=str(claims.get("room_id") or ""),
            authority_gateway_id=str(claims.get("authority_gateway_id") or install_id),
            target_install_id=str(claims.get("target_install_id") or install_id),
            home_install_id=str(claims.get("home_install_id") or ""),
            authority_epoch=int(claims.get("authority_epoch") or 1),
            member_id=str(claims.get("member_id") or "jaeger"),
            profile=str(claims.get("target_profile") or "default"),
            ttl_seconds=float(body.get("ttl_seconds") or 86400.0),
        )
        return web.json_response({"grant": info["grant"], "catalog": info["catalog"]}, headers={"Cache-Control": "no-store"})

    async def grant_revoke(req: web.Request) -> web.Response:
        token = _extract_room_grant(req)
        try:
            revoke_room_invite_grant(state, token)
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        return web.json_response({"ok": True, "revoked": True}, headers={"Cache-Control": "no-store"})

    async def runs_close(req: web.Request) -> web.Response:
        try:
            _check_grant(req, "stop")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        body = await _json_body(req)
        key = f"room:{body.get('task_id')}:{body.get('execution_generation')}"
        with runs_lock:
            existing_id = idem_to_run.get(key)
            if existing_id:
                return web.json_response({"closed": False, "run_id": existing_id})
            closed_keys.add(key)
        return web.json_response({"closed": True})

    async def create_run(req: web.Request) -> web.Response:
        try:
            claims = _check_grant(req, "dispatch")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        body = await _json_body(req)
        prompt = str(body.get("input") or "").strip()
        dispatch = body.get("hosted_room_dispatch") if isinstance(body.get("hosted_room_dispatch"), Mapping) else {}
        room_id = str(claims.get("room_id") or dispatch.get("room_id") or "default")
        sdir = state.state_dir or (Path.home() / ".jaeger")
        artifact_links = await asyncio.to_thread(extract_artifact_text_links, body, state_dir=sdir, room_id=room_id)
        if not prompt and artifact_links:
            prompt = "Shared artifact(s): " + " · ".join(artifact_links)
        if not prompt:
            return _err(400, "invalid_room_dispatch", "input prompt is required")
        full_prompt = await asyncio.to_thread(
            build_room_prompt_with_history,
            state,
            room_id,
            prompt,
            body=body,
            artifact_links=artifact_links,
        )
        await asyncio.to_thread(record_room_turn, state, room_id, "room", prompt, artifact_links=artifact_links)
        exec_gen = int(dispatch.get("execution_generation") or 1)
        idem = (req.headers.get("Idempotency-Key") or "").strip() or f"room:{dispatch.get('task_id') or uuid.uuid4().hex[:8]}:{exec_gen}"
        with runs_lock:
            if idem in closed_keys:
                return _err(409, "admission_conflict", "admission key was closed")
            if idem in idem_to_run:
                rid = idem_to_run[idem]
                rec = runs[rid]
                return web.json_response({"run_id": rid, "status": rec["status"], "replayed": True, "execution_generation": rec["execution_generation"]})
            rid = f"run_{uuid.uuid4().hex[:12]}"
            rec = {
                "run_id": rid,
                "status": "running",
                "output": "",
                "error": None,
                "execution_generation": exec_gen,
                "progress_at": time.time(),
                "pending_controls": [],
                "room_id": room_id,
                "artifact_links": artifact_links,
            }
            runs[rid] = rec
            idem_to_run[idem] = rid

        async def _heartbeat(run_id: str) -> None:
            while True:
                await asyncio.sleep(5.0)
                with runs_lock:
                    cur = runs.get(run_id)
                    if cur is None or cur["status"] != "running":
                        return
                    cur["progress_at"] = time.time()

        async def _execute() -> None:
            hb = asyncio.create_task(_heartbeat(rid))
            try:
                reply = await asyncio.to_thread(runner_fn, full_prompt)
                if artifact_links and not any(lnk in reply for lnk in artifact_links):
                    reply = reply + "\n\n_Referenced artifacts:_ " + " · ".join(artifact_links)
                await asyncio.to_thread(record_room_turn, state, room_id, "jaeger", reply)
                with runs_lock:
                    if runs[rid]["status"] == "running":
                        runs[rid].update(status="completed", output=reply, progress_at=time.time())
            except asyncio.CancelledError:
                with runs_lock:
                    runs[rid].update(status="interrupted", error="stopped", progress_at=time.time())
            except Exception as exc:
                logger.warning("RoomLink peer turn %s failed: %s", rid, exc, exc_info=True)
                with runs_lock:
                    runs[rid].update(status="failed", error=str(exc), progress_at=time.time())
            finally:
                hb.cancel()
                active_tasks.pop(rid, None)

        active_tasks[rid] = asyncio.create_task(_execute())
        return web.json_response({"run_id": rid, "status": "running", "replayed": False, "execution_generation": exec_gen}, status=202)

    async def get_run(req: web.Request) -> web.Response:
        try:
            _check_grant(req, "status")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        rid = req.match_info.get("run_id") or req.path.removeprefix("/v1/runs/").split("/", 1)[0]
        with runs_lock:
            rec = runs.get(rid)
            if rec is None:
                return _err(404, "run_not_found", f"Run '{rid}' not found")
            return web.json_response(dict(rec), headers={"Cache-Control": "no-store"})

    async def stop_run(req: web.Request) -> web.Response:
        try:
            _check_grant(req, "stop")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        rid = req.match_info["run_id"]
        with runs_lock:
            rec = runs.get(rid)
            if rec is None:
                return _err(404, "run_not_found", f"Run '{rid}' not found")
            task = active_tasks.get(rid)
            if task is not None and not task.done():
                task.cancel()
            rec.update(status="interrupted", error="stopped by room home", progress_at=time.time())
            return web.json_response(dict(rec))

    async def run_approval(req: web.Request) -> web.Response:
        try:
            _check_grant(req, "approve")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        return web.json_response({"ok": True, "resolved": True})

    async def resolve_unknown(req: web.Request) -> web.Response:
        try:
            _check_grant(req, "stop")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        return web.json_response({"ok": True, "status": "interrupted"})

    app[ROOMLINK_RUNS_KEY] = {"create": create_run, "get": get_run}
    app.router.add_get("/v1/room-members/capabilities", room_capabilities)
    app.router.add_post("/v1/room-members/invitations", room_invitations)
    app.router.add_post("/v1/room-members/grants/refresh", grant_refresh)
    app.router.add_post("/v1/room-members/grants/revoke", grant_revoke)
    app.router.add_post("/v1/room-members/runs/close", runs_close)
    app.router.add_post("/v1/runs", create_run)
    app.router.add_get("/v1/runs/{run_id}", get_run)
    app.router.add_post("/v1/runs/{run_id}/stop", stop_run)
    app.router.add_post("/v1/runs/{run_id}/approval", run_approval)
    app.router.add_post("/v1/runs/{run_id}/resolve-unknown", resolve_unknown)

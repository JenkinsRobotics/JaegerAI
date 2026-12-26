"""Hermes RoomLink peer HTTP server routes (`/v1/room-members/*` and `/v1/runs/*`).

Allows a separate self-hosted Hermes gateway (on the same Mac or Tailnet) to seat Jaeger
into a cross-gateway Group Chat, verify Jaeger's live RoomLink capability catalog, dispatch
idempotent group-chat turns, poll run completion, and stop/revoke grants cleanly.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import math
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
    is_roomlink_estop_active,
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
ROOMLINK_KEEPER_TASK_KEY = web.AppKey("jaeger_roomlink_keeper_task", object)


def _extract_room_grant(request: web.Request) -> str:
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.startswith("HermesRoom "):
        return auth[len("HermesRoom "):].strip()
    return ""


def _err(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": {"code": code, "message": message}}, status=status)


def _run_jaeger_peer_turn(prompt: str, state_dir: Path | None, *, governor: Any = None) -> str:
    """Backward-compatible wrapper around `run_jaeger_peer_turn`."""
    return run_jaeger_peer_turn(prompt, state_dir, governor=governor)


def _parse_int(value: Any, default: int, *, name: str) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _parse_pos_float(value: Any, default: float, *, name: str) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive finite number")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive finite number") from exc
    if not math.isfinite(num) or num <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return num


def _req_fingerprint(room_id: str, member_id: str, exec_gen: int, prompt: str, artifact_links: list[str]) -> str:
    body = f"{room_id}\0{member_id}\0{exec_gen}\0{prompt}\0{'|'.join(artifact_links)}"
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class _RoomLinkController:
    """Cohesive RoomLink v2 HTTP handler controller backed by durable `PhoneBridgeState`."""

    def __init__(
        self,
        *,
        state: PhoneBridgeState,
        install_id: str,
        require_auth: Callable[[web.Request], Awaitable[Any]],
        turn_runner: Callable[[str], str] | None = None,
        governor: Any = None,
        runtime_getter: Callable[[], Any] | None = None,
    ) -> None:
        self.state = state
        self.install_id = install_id
        self.require_auth = require_auth
        self.governor = governor
        self._runtime_getter = runtime_getter
        self.runs_lock = threading.RLock()
        self.active_tasks: dict[str, asyncio.Task[Any]] = {}
        self.runner_fn = turn_runner

        persisted_runs = state.get_section("roomlink_runs") or {}
        self.runs: dict[str, dict[str, Any]] = {}
        recovered_unknown = False
        for rid, raw_rec in persisted_runs.items():
            if isinstance(raw_rec, dict):
                rec = dict(raw_rec)
                if rec.get("status") == "running":
                    rec["status"] = "unknown"
                    recovered_unknown = True
                self.runs[str(rid)] = rec
        if recovered_unknown:
            state.update_section("roomlink_runs", lambda s: {**s, **{k: dict(v) for k, v in self.runs.items()}})

        raw_idem = state.get_section("roomlink_idem") or {}
        self.idem_to_run: dict[str, dict[str, str]] = {}
        for k, v in raw_idem.items():
            if isinstance(v, Mapping):
                self.idem_to_run[str(k)] = {"run_id": str(v.get("run_id") or ""), "fingerprint": str(v.get("fingerprint") or "")}
            else:
                self.idem_to_run[str(k)] = {"run_id": str(v), "fingerprint": ""}
        self.closed_keys: set[str] = set((state.get_section("roomlink_closed") or {}).keys())

    def _persist_run(self, rid: str, rec: dict[str, Any]) -> None:
        self.state.update_section("roomlink_runs", lambda s: {**s, rid: dict(rec)})

    def _persist_idem(self, idem_key: str, rid: str, fingerprint: str) -> None:
        self.state.update_section("roomlink_idem", lambda s: {**s, idem_key: {"run_id": rid, "fingerprint": fingerprint}})

    def _persist_closed(self, idem_key: str) -> None:
        self.state.update_section("roomlink_closed", lambda s: {**s, idem_key: time.time()})

    def _check_grant(self, req: web.Request, permission: str, *, expiry_field: str | None = None) -> dict[str, Any]:
        token = _extract_room_grant(req)
        if not token:
            raise ValueError("a scoped room grant is required")
        return verify_room_invite_grant(self.state, token, permission=permission, expiry_field=expiry_field)

    async def _json_body(self, req: web.Request) -> dict[str, Any]:
        if not req.can_read_body:
            return {}
        try:
            raw = await req.json()
            return raw if isinstance(raw, dict) else {}
        except ValueError:
            logger.debug("Invalid JSON body on RoomLink endpoint", exc_info=True)
            return {}

    def _check_idempotency(self, scoped_idem: str, raw_idem: str, fp: str) -> web.Response | None:
        if scoped_idem in self.closed_keys or raw_idem in self.closed_keys:
            return _err(409, "idempotency_key_conflict", "admission key was closed")
        existing = self.idem_to_run.get(scoped_idem) or self.idem_to_run.get(raw_idem)
        if existing is None:
            return None
        prev_fp = existing.get("fingerprint") or ""
        if prev_fp and prev_fp != fp:
            return _err(409, "idempotency_key_conflict", "idempotency key reused with a different request payload")
        rid = existing.get("run_id") or ""
        rec = self.runs.get(rid)
        if rec is None:
            return _err(409, "idempotency_key_conflict", "idempotency key references an unavailable run")
        return web.json_response({"run_id": rid, "status": rec["status"], "replayed": True, "execution_generation": rec["execution_generation"]})

    async def room_capabilities(self, req: web.Request) -> web.Response:
        try:
            claims = self._check_grant(req, "status")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        profile = str(claims.get("target_profile") or "default")
        target_id = str(claims.get("target_install_id") or self.install_id or "jaeger-local")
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

    async def room_invitations(self, req: web.Request) -> web.Response:
        await self.require_auth(req)
        body = await self._json_body(req)
        profile = str(body.get("profile") or body.get("target_profile") or "default").strip() or "default"
        try:
            epoch = _parse_int(body.get("authority_epoch"), 1, name="authority_epoch")
            ttl = _parse_pos_float(body.get("ttl_seconds"), 3600.0, name="ttl_seconds")
            st_ttl = (
                _parse_pos_float(body["status_ttl_seconds"], ttl, name="status_ttl_seconds")
                if body.get("status_ttl_seconds") is not None
                else None
            )
            info = mint_room_invite_grant(
                self.state,
                room_id=str(body.get("room_id") or ""),
                authority_gateway_id=str(body.get("authority_gateway_id") or self.install_id),
                target_install_id=self.install_id,
                home_install_id=str(body.get("home_install_id") or ""),
                authority_epoch=epoch,
                member_id=str(body.get("member_id") or "jaeger"),
                grant_id=str(body.get("grant_id") or ""),
                profile=profile,
                ttl_seconds=ttl,
                status_ttl_seconds=st_ttl,
            )
        except ValueError as exc:
            return _err(400, "invalid_room_invitation", str(exc))
        return web.json_response({
            "grant": info["grant"],
            "target_profile": info["target_profile"],
            "catalog": info["catalog"],
            "endpoint": info["endpoint"],
        }, headers={"Cache-Control": "no-store"})

    async def grant_refresh(self, req: web.Request) -> web.Response:
        # Require live "dispatch" permission (blocks status-only privilege escalation) while
        # honoring the 30-day `status_expires_at` renewal horizon so overnight idle rooms recover cleanly.
        try:
            claims = self._check_grant(req, "dispatch", expiry_field="status_expires_at")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        body = await self._json_body(req)
        now = time.time()
        orig_status_exp = float(claims.get("status_expires_at") or claims.get("expires_at") or 0.0)
        if orig_status_exp <= now:
            return _err(401, "invalid_room_grant", "room grant renewal horizon has expired")
        target_id = str(claims.get("target_install_id") or self.install_id)
        profile = str(claims.get("target_profile") or "default")
        current_catalog = build_room_link_catalog(target_id, profile)
        current_policy_digest = str(current_catalog["execution_policy"].get("policy_digest") or "")
        claimed_policy_digest = str(claims.get("execution_policy_digest") or "")
        if claimed_policy_digest and current_policy_digest and claimed_policy_digest != current_policy_digest:
            return _err(403, "room_reauthorization_required", "room execution policy changed")
        try:
            req_ttl = _parse_pos_float(body.get("ttl_seconds"), 86400.0, name="ttl_seconds")
            info = mint_room_invite_grant(
                self.state,
                room_id=str(claims.get("room_id") or ""),
                authority_gateway_id=str(claims.get("authority_gateway_id") or self.install_id),
                target_install_id=target_id,
                home_install_id=str(claims.get("home_install_id") or ""),
                authority_epoch=int(claims.get("authority_epoch") or 1),
                member_id=str(claims.get("member_id") or "jaeger"),
                grant_id=f"grant-refresh-{uuid.uuid4().hex[:16]}",
                profile=profile,
                ttl_seconds=req_ttl,
                status_expires_at_override=orig_status_exp,
            )
        except ValueError as exc:
            return _err(400, "invalid_refresh_request", str(exc))
        new_claims = info["claims"]
        return web.json_response({
            "object": "hermes.room_member.grant",
            "grant": info["grant"],
            "catalog": info["catalog"],
            "expires_at": new_claims["expires_at"],
            "status_expires_at": new_claims["status_expires_at"],
            "execution_policy": info["catalog"]["execution_policy"],
        }, headers={"Cache-Control": "no-store"})

    async def renew_local(self, req: web.Request) -> web.Response:
        await self.require_auth(req)
        body = await self._json_body(req)
        from .phone_roomlink_keeper import renew_local_hermes_room_links

        result = await renew_local_hermes_room_links(
            state=self.state,
            install_id=self.install_id,
            governor=self.governor,
            force=bool(body.get("force")),
        )
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    async def grant_revoke(self, req: web.Request) -> web.Response:
        token = _extract_room_grant(req)
        try:
            revoke_room_invite_grant(self.state, token)
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        return web.json_response({"ok": True, "revoked": True}, headers={"Cache-Control": "no-store"})

    async def runs_close(self, req: web.Request) -> web.Response:
        try:
            claims = self._check_grant(req, "stop")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        body = await self._json_body(req)
        room_id = str(claims.get("room_id") or "default")
        raw_key = f"room:{body.get('task_id')}:{body.get('execution_generation')}"
        scoped_key = f"{room_id}:{raw_key}"
        with self.runs_lock:
            existing = self.idem_to_run.get(scoped_key) or self.idem_to_run.get(raw_key)
            if existing and existing.get("run_id"):
                return web.json_response({"closed": False, "run_id": existing["run_id"]})
            self.closed_keys.add(scoped_key)
        await asyncio.to_thread(self._persist_closed, scoped_key)
        return web.json_response({"closed": True})

    async def _run_background_turn(self, rid: str, room_id: str, full_prompt: str, artifact_links: list[str]) -> None:
        from jaeger_loop.primitives import TurnMailbox

        mailbox = TurnMailbox()

        def report(fields):
            with self.runs_lock:
                rec = self.runs.get(rid)
                if rec and rec["status"] == "running":
                    rec.update(fields, progress_at=time.time())

        try:
            if self.runner_fn is not None:
                reply = await asyncio.to_thread(self.runner_fn, full_prompt)
            else:
                live_rt = self._runtime_getter() if callable(self._runtime_getter) else None
                reply = await asyncio.to_thread(
                    run_jaeger_peer_turn, full_prompt, self.state.state_dir,
                    governor=self.governor, mailbox=mailbox, report=report, runtime=live_rt,
                )
            if artifact_links and not any(lnk in reply for lnk in artifact_links):
                reply = reply + "\n\n_Referenced artifacts:_ " + " · ".join(artifact_links)
            await asyncio.to_thread(record_room_turn, self.state, room_id, "jaeger", reply)
            snap: dict[str, Any] | None = None
            with self.runs_lock:
                if self.runs[rid]["status"] == "running":
                    self.runs[rid].update(status="completed", output=reply, progress_at=time.time())
                    snap = dict(self.runs[rid])
            if snap is not None:
                await asyncio.to_thread(self._persist_run, rid, snap)
        except asyncio.CancelledError:
            mailbox.abort("Room turn stopped")
            with self.runs_lock:
                self.runs[rid].update(status="interrupted", error="stopped", progress_at=time.time())
                snap = dict(self.runs[rid])
            await asyncio.to_thread(self._persist_run, rid, snap)
        except Exception as exc:
            logger.warning("RoomLink peer turn %s failed: %s", rid, exc, exc_info=True)
            with self.runs_lock:
                self.runs[rid].update(status="failed", error=f"Room execution failed: {type(exc).__name__}", progress_at=time.time())
                snap = dict(self.runs[rid])
            await asyncio.to_thread(self._persist_run, rid, snap)
        finally:
            self.active_tasks.pop(rid, None)

    async def create_run(self, req: web.Request) -> web.Response:
        try:
            claims = self._check_grant(req, "dispatch")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        if is_roomlink_estop_active(self.state.state_dir, governor=self.governor):
            return _err(409, "estop_active", "Emergency Stop is active; external RoomLink execution is blocked.")
        body = await self._json_body(req)
        prompt = str(body.get("input") or "").strip()
        dispatch = body.get("hosted_room_dispatch") if isinstance(body.get("hosted_room_dispatch"), Mapping) else {}
        room_id = str(claims.get("room_id") or dispatch.get("room_id") or "default")
        member_id = str(claims.get("member_id") or dispatch.get("member_id") or "jaeger")
        if dispatch.get("room_id") and str(dispatch["room_id"]) != str(claims.get("room_id") or ""):
            return _err(403, "room_scope_mismatch", "hosted_room_dispatch.room_id does not match grant scope")
        if dispatch.get("member_id") and str(dispatch["member_id"]) != str(claims.get("member_id") or ""):
            return _err(403, "room_scope_mismatch", "hosted_room_dispatch.member_id does not match grant scope")
        try:
            exec_gen = _parse_int(dispatch.get("execution_generation"), 1, name="execution_generation")
        except ValueError as exc:
            return _err(400, "invalid_room_dispatch", str(exc))
        raw_idem = (req.headers.get("Idempotency-Key") or "").strip() or f"room:{dispatch.get('task_id') or uuid.uuid4().hex[:8]}:{exec_gen}"
        scoped_idem = f"{room_id}:{raw_idem}"
        sdir = self.state.state_dir or (Path.home() / ".jaeger")
        artifact_links = await asyncio.to_thread(extract_artifact_text_links, body, state_dir=sdir, room_id=room_id)
        if not prompt and artifact_links:
            prompt = "Shared artifact(s): " + " · ".join(artifact_links)
        if not prompt:
            return _err(400, "invalid_room_dispatch", "input prompt is required")
        fp = _req_fingerprint(room_id, member_id, exec_gen, prompt, artifact_links)
        with self.runs_lock:
            early = self._check_idempotency(scoped_idem, raw_idem, fp)
            if early is not None:
                return early
        full_prompt = await asyncio.to_thread(
            build_room_prompt_with_history, self.state, room_id, prompt, body=body, artifact_links=artifact_links
        )
        with self.runs_lock:
            early = self._check_idempotency(scoped_idem, raw_idem, fp)
            if early is not None:
                return early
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
                "member_id": member_id,
                "artifact_links": artifact_links,
            }
            self.runs[rid] = rec
            self.idem_to_run[scoped_idem] = {"run_id": rid, "fingerprint": fp}
        await asyncio.to_thread(self._persist_run, rid, dict(rec))
        await asyncio.to_thread(self._persist_idem, scoped_idem, rid, fp)
        await asyncio.to_thread(record_room_turn, self.state, room_id, "room", prompt, artifact_links=artifact_links)
        self.active_tasks[rid] = asyncio.create_task(self._run_background_turn(rid, room_id, full_prompt, artifact_links))
        return web.json_response({"run_id": rid, "status": "running", "replayed": False, "execution_generation": exec_gen}, status=202)

    async def get_run(self, req: web.Request) -> web.Response:
        try:
            claims = self._check_grant(req, "status")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        rid = req.match_info.get("run_id") or req.path.removeprefix("/v1/runs/").split("/", 1)[0]
        with self.runs_lock:
            rec = self.runs.get(rid)
            if rec is None:
                return _err(404, "run_not_found", f"Run '{rid}' not found")
            if rec.get("room_id") and claims.get("room_id") and str(rec["room_id"]) != str(claims["room_id"]):
                return _err(403, "room_scope_mismatch", "Grant does not belong to this run's room")
            return web.json_response(dict(rec), headers={"Cache-Control": "no-store"})

    async def stop_run(self, req: web.Request) -> web.Response:
        try:
            claims = self._check_grant(req, "stop")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        rid = req.match_info["run_id"]
        snap: dict[str, Any] | None = None
        with self.runs_lock:
            rec = self.runs.get(rid)
            if rec is None:
                return _err(404, "run_not_found", f"Run '{rid}' not found")
            if rec.get("room_id") and claims.get("room_id") and str(rec["room_id"]) != str(claims["room_id"]):
                return _err(403, "room_scope_mismatch", "Grant does not belong to this run's room")
            if rec.get("status") == "running":
                task = self.active_tasks.get(rid)
                if task is not None and not task.done():
                    task.cancel()
                rec.update(status="interrupted", error="stopped by room home", progress_at=time.time())
                snap = dict(rec)
            out = dict(rec)
        if snap is not None:
            await asyncio.to_thread(self._persist_run, rid, snap)
        return web.json_response(out)

    async def run_approval(self, req: web.Request) -> web.Response:
        try:
            claims = self._check_grant(req, "approve")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        rid = req.match_info.get("run_id") or ""
        with self.runs_lock:
            rec = self.runs.get(rid)
            if rec is not None and rec.get("room_id") and claims.get("room_id") and str(rec["room_id"]) != str(claims["room_id"]):
                return _err(403, "room_scope_mismatch", "Grant does not belong to this run's room")
        return web.json_response({"ok": True, "resolved": True})

    async def resolve_unknown(self, req: web.Request) -> web.Response:
        try:
            claims = self._check_grant(req, "stop")
        except ValueError as exc:
            return _err(401, "invalid_room_grant", str(exc))
        rid = req.match_info.get("run_id") or ""
        with self.runs_lock:
            rec = self.runs.get(rid)
            if rec is None:
                return _err(404, "run_not_found", f"Run '{rid}' not found")
            if rec.get("room_id") and claims.get("room_id") and str(rec["room_id"]) != str(claims["room_id"]):
                return _err(403, "room_scope_mismatch", "Grant does not belong to this run's room")
            if rec.get("status") != "unknown":
                return _err(409, "run_not_unknown", f"Run '{rid}' is in status '{rec.get('status')}', not 'unknown'")
            rec.update(status="interrupted", error="resolved_unknown", progress_at=time.time())
            snap = dict(rec)
        await asyncio.to_thread(self._persist_run, rid, snap)
        return web.json_response({"ok": True, "status": "interrupted", "run_id": rid})


def register_phone_roomlink_routes(
    app: web.Application,
    *,
    state: PhoneBridgeState,
    install_id: str,
    require_auth: Callable[[web.Request], Awaitable[Any]],
    turn_runner: Callable[[str], str] | None = None,
    governor: Any = None,
) -> None:
    """Register `/v1/room-members/*` and `/v1/runs*` for Hermes cross-gateway Group Chats."""
    ctrl = _RoomLinkController(
        state=state,
        install_id=install_id,
        require_auth=require_auth,
        turn_runner=turn_runner,
        governor=governor,
        runtime_getter=lambda: app.get("runtime"),
    )
    app[ROOMLINK_RUNS_KEY] = {"create": ctrl.create_run, "get": ctrl.get_run}
    app.router.add_get("/v1/room-members/capabilities", ctrl.room_capabilities)
    app.router.add_post("/v1/room-members/invitations", ctrl.room_invitations)
    app.router.add_post("/v1/room-members/grants/refresh", ctrl.grant_refresh)
    app.router.add_post("/v1/room-members/grants/revoke", ctrl.grant_revoke)
    app.router.add_post("/v1/room-members/renew-local", ctrl.renew_local)
    app.router.add_post("/v1/room-members/runs/close", ctrl.runs_close)
    app.router.add_post("/v1/runs", ctrl.create_run)
    app.router.add_get("/v1/runs/{run_id}", ctrl.get_run)
    app.router.add_post("/v1/runs/{run_id}/stop", ctrl.stop_run)
    app.router.add_post("/v1/runs/{run_id}/approval", ctrl.run_approval)
    app.router.add_post("/v1/runs/{run_id}/resolve-unknown", ctrl.resolve_unknown)

    from .phone_roomlink_keeper import run_roomlink_keeper_loop, should_run_auto_keeper

    if should_run_auto_keeper(state):
        async def _start_keeper(running_app: web.Application) -> None:
            running_app[ROOMLINK_KEEPER_TASK_KEY] = asyncio.create_task(
                run_roomlink_keeper_loop(state=state, install_id=install_id, governor=governor),
                name="jaeger-hermes-roomlink-keeper",
            )

        async def _stop_keeper(running_app: web.Application) -> None:
            task = running_app.pop(ROOMLINK_KEEPER_TASK_KEY, None)
            if isinstance(task, asyncio.Task) and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

        app.on_startup.append(_start_keeper)
        app.on_cleanup.append(_stop_keeper)

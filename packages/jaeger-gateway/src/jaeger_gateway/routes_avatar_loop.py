"""Thin /v1/avatar/loop/* HTTP + SSE routes backed by AvatarLoopRuntime and VoiceSessionHub."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from collections import deque
from typing import Any

from aiohttp import web
from jaeger_contracts.avatar_loop import AvatarLoopStartResponse
from jaeger_realtime.avatar_loop import (
    AvatarHandoffTracker,
    AvatarLoopRuntime,
    AvatarStreamingStt,
    AvatarTtsVisemeSynthesizer,
    AvatarTurnModel,
)
from jaeger_skills.plugin_catalog import check_weight_fetch

from .auth import GatewayAuthPolicy
from .compat.hermes.phone_ws_rpc_dispatch import PHONE_REQUIRE_AUTH_KEY
from .routes_helpers import ACTOR_KEY, SCOPES_KEY, optional_json_body
from .voice_session_hub import VoiceSessionHub, ensure_voice_session_hub

logger = logging.getLogger(__name__)

AVATAR_LOOP_MANAGER_KEY: web.AppKey[AvatarLoopManager] = web.AppKey("avatar_loop_manager", object)  # type: ignore[arg-type]


class _ManagedLoop:
    """In-memory loop record with bounded event history and live SSE subscriber queues."""

    def __init__(self, runtime: AvatarLoopRuntime) -> None:
        self.runtime = runtime
        self.lock = threading.RLock()
        self.history: deque[tuple[str, dict[str, Any]]] = deque(maxlen=256)
        self.subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[tuple[str, dict[str, Any]] | None]]] = []
        self.closed = False

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        item = (event_type, dict(payload))
        with self.lock:
            self.history.append(item)
            subs = list(self.subscribers)
        for ev_loop, q in subs:
            if not ev_loop.is_closed():
                ev_loop.call_soon_threadsafe(q.put_nowait, item)

    def close(self) -> None:
        with self.lock:
            self.closed = True
            subs = list(self.subscribers)
        for ev_loop, q in subs:
            if not ev_loop.is_closed():
                ev_loop.call_soon_threadsafe(q.put_nowait, None)


class AvatarLoopManager:
    """Manages active Avatar Home fast loops and shares G's VoiceSessionHub when open."""

    def __init__(self, *, voice_hub: VoiceSessionHub) -> None:
        self._voice_hub = voice_hub
        self._lock = threading.RLock()
        self._loops: dict[str, _ManagedLoop] = {}

    def start_loop(
        self,
        *,
        character_id: str = "ares",
        voice_session_id: str | None = None,
        session_id: str | None = None,
    ) -> AvatarLoopStartResponse:
        clean_char = (character_id or "").strip() or "ares"
        active_voice = self._voice_hub.active_session
        if active_voice is not None and (not voice_session_id or active_voice.voice_session_id == voice_session_id):
            vsid = active_voice.voice_session_id
            resolved_sid = session_id or active_voice.session_id
            duplex = active_voice.duplex
        else:
            sess, _joined = self._voice_hub.open_session(door="composer", session_id=session_id)
            vsid = voice_session_id or sess.voice_session_id
            resolved_sid = sess.session_id
            duplex = sess.duplex

        loop_id = f"avloop-{uuid.uuid4().hex[:12]}"
        managed_holder: list[_ManagedLoop] = []

        def _sink(ev_type: str, payload: dict[str, Any]) -> None:
            if managed_holder:
                managed_holder[0].publish(ev_type, payload)

        runtime = AvatarLoopRuntime(
            loop_id=loop_id,
            session_id=resolved_sid,
            character_id=clean_char,
            voice_session_id=vsid,
            duplex=duplex,
            stt=AvatarStreamingStt(weight_license_checker=check_weight_fetch),
            turn_model=AvatarTurnModel(weight_license_checker=check_weight_fetch),
            tts=AvatarTtsVisemeSynthesizer(weight_license_checker=check_weight_fetch),
            handoff=AvatarHandoffTracker(on_event=_sink),
            on_event=_sink,
        )
        managed = _ManagedLoop(runtime)
        managed_holder.append(managed)
        managed.publish("avatar.loop.state", {"state": runtime.state, "loop_id": loop_id})

        with self._lock:
            self._loops[loop_id] = managed

        return AvatarLoopStartResponse(
            loop_id=loop_id,
            character_id=clean_char,
            session_id=resolved_sid,
            duplex=duplex,
            voice_session_id=vsid,
            state=runtime.state,
        )

    def get_loop(self, loop_id: str) -> _ManagedLoop | None:
        with self._lock:
            return self._loops.get(loop_id)

    def update_character(self, loop_id: str, character_id: str) -> str:
        managed = self.get_loop(loop_id)
        if managed is None:
            raise KeyError(loop_id)
        return managed.runtime.set_character(character_id)

    def emit_event(self, loop_id: str, event_type: str, payload: dict[str, Any]) -> None:
        managed = self.get_loop(loop_id)
        if managed is None:
            raise KeyError(loop_id)
        managed.publish(event_type, payload)

    def stop_loop(self, loop_id: str) -> bool:
        with self._lock:
            managed = self._loops.get(loop_id)
        if managed is None:
            return False
        managed.runtime.stop()
        managed.close()
        return True


def ensure_avatar_loop_manager(
    app: web.Application,
    *,
    voice_hub: VoiceSessionHub | None = None,
) -> AvatarLoopManager:
    existing = app.get(AVATAR_LOOP_MANAGER_KEY)
    if existing is not None:
        return existing
    hub = voice_hub or ensure_voice_session_hub(app)
    mgr = AvatarLoopManager(voice_hub=hub)
    app[AVATAR_LOOP_MANAGER_KEY] = mgr
    return mgr


def _format_sse(event_type: str, payload: dict[str, Any]) -> bytes:
    body = json.dumps(payload, separators=(",", ":"))
    return f"event: {event_type}\ndata: {body}\n\n".encode()


def register_avatar_loop_routes(
    app: web.Application,
    *,
    policy: GatewayAuthPolicy,
) -> None:
    """Register /v1/avatar/loop/{start, {id}/stop, {id}/character, {id}/events}."""
    hub = ensure_voice_session_hub(app)
    manager = ensure_avatar_loop_manager(app, voice_hub=hub)

    async def _auth(request: web.Request) -> web.Response | None:
        dec = policy.verify_http(request.headers, remote_addr=request.remote or "")
        if dec.allowed:
            request[ACTOR_KEY] = dec.actor
            request[SCOPES_KEY] = dec.scopes
            return None
        phone_auth = request.app.get(PHONE_REQUIRE_AUTH_KEY)
        if callable(phone_auth):
            try:
                dev_id = await phone_auth(request)
                request[ACTOR_KEY] = f"owner:phone:{dev_id}"
                request[SCOPES_KEY] = frozenset({"chat", "audio"})
                return None
            except web.HTTPException:
                logger.debug("Phone bearer auth rejected for %s", request.path, exc_info=True)
        return web.json_response({"ok": False, "error": dec.reason}, status=401)

    async def start_loop(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        body = await optional_json_body(request)
        character_id = str(body.get("character_id") or "ares").strip() or "ares"
        vsid = str(body.get("voice_session_id") or "").strip() or None
        sid = str(body.get("session_id") or "").strip() or None
        started = manager.start_loop(
            character_id=character_id,
            voice_session_id=vsid,
            session_id=sid,
        )
        return web.json_response({"ok": True, **started.to_dict()})

    async def stop_loop(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        loop_id = request.match_info["loop_id"]
        stopped = manager.stop_loop(loop_id)
        if not stopped:
            return web.json_response({"ok": False, "error": "avatar_loop_not_found"}, status=404)
        return web.json_response({"ok": True, "stopped": True, "loop_id": loop_id, "state": "off"})

    async def set_character(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        loop_id = request.match_info["loop_id"]
        body = await optional_json_body(request)
        character_id = str(body.get("character_id") or "").strip()
        if not character_id:
            return web.json_response({"ok": False, "error": "character_id is required"}, status=400)
        try:
            updated = manager.update_character(loop_id, character_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "avatar_loop_not_found"}, status=404)
        return web.json_response({"ok": True, "loop_id": loop_id, "character_id": updated})

    async def stream_events(request: web.Request) -> web.StreamResponse:
        if (err := await _auth(request)) is not None:
            return err
        loop_id = request.match_info["loop_id"]
        managed = manager.get_loop(loop_id)
        if managed is None:
            return web.json_response({"ok": False, "error": "avatar_loop_not_found"}, status=404)

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        await resp.prepare(request)
        ev_loop = asyncio.get_running_loop()
        q: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        with managed.lock:
            initial = list(managed.history)
            is_closed = managed.closed
            if not is_closed:
                managed.subscribers.append((ev_loop, q))

        try:
            for ev_type, payload in initial:
                await resp.write(_format_sse(ev_type, payload))
            if is_closed or request.query.get("once") in ("1", "true"):
                return resp
            while True:
                item = await q.get()
                if item is None:
                    break
                ev_type, payload = item
                await resp.write(_format_sse(ev_type, payload))
        except (ConnectionResetError, asyncio.CancelledError):
            logger.debug("Avatar loop SSE client disconnected for %s", loop_id)
        finally:
            with managed.lock:
                managed.subscribers = [(lp, sq) for lp, sq in managed.subscribers if sq is not q]
            try:
                await resp.write_eof()
            except (ConnectionResetError, RuntimeError):
                logger.debug("Avatar loop SSE stream already closed for %s", loop_id)
        return resp

    app.router.add_post("/v1/avatar/loop/start", start_loop)
    app.router.add_post("/v1/avatar/loop/{loop_id}/stop", stop_loop)
    app.router.add_put("/v1/avatar/loop/{loop_id}/character", set_character)
    app.router.add_get("/v1/avatar/loop/{loop_id}/events", stream_events)


__all__ = [
    "AVATAR_LOOP_MANAGER_KEY",
    "AvatarLoopManager",
    "ensure_avatar_loop_manager",
    "register_avatar_loop_routes",
]

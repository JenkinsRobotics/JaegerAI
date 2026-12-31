"""Thin /v1/voice/session/* routes backed by the shared VoiceSessionHub."""

from __future__ import annotations

import logging

from aiohttp import web
from jaeger_contracts.voice_session import VALID_VOICE_DOORS

from .auth import GatewayAuthPolicy
from .compat.hermes.phone_ws_rpc_dispatch import PHONE_REQUIRE_AUTH_KEY
from .routes_helpers import ACTOR_KEY, SCOPES_KEY, optional_json_body
from .voice_session_hub import ensure_voice_session_hub

logger = logging.getLogger(__name__)


def register_voice_session_routes(
    app: web.Application,
    *,
    policy: GatewayAuthPolicy,
) -> None:
    """Register /v1/voice/session/{open, {id}/address, {id}/transcript, {id}/close}."""
    hub = ensure_voice_session_hub(app)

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

    async def get_session(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        snap = hub.snapshot()
        return web.json_response({"ok": True, **snap})

    async def open_session(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        body = await optional_json_body(request)
        door = str(body.get("door") or "composer").strip()
        if door not in VALID_VOICE_DOORS:
            return web.json_response({"ok": False, "error": f"Invalid door: {door}"}, status=400)
        req_sid = str(body.get("session_id") or "").strip() or None
        raw_gen = body.get("generation")
        gen = int(raw_gen) if isinstance(raw_gen, int) else None
        sess, joined = hub.open_session(door=door, session_id=req_sid, generation=gen)  # type: ignore[arg-type]
        return web.json_response({
            "ok": True,
            "voice_session_id": sess.voice_session_id,
            "session_id": sess.session_id,
            "generation": sess.generation,
            "agent_id": sess.agent_id,
            "teammate_id": sess.teammate_id,
            "duplex": sess.duplex,
            "state": hub.effective_state(),
            "joined": joined,
            "active_doors": list(sess.active_doors),
        })

    async def address_teammate(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        vsid = request.match_info["voice_session_id"]
        body = await optional_json_body(request)
        teammate_id = str(body.get("teammate_id") or "").strip()
        if not teammate_id:
            return web.json_response({"ok": False, "error": "teammate_id is required"}, status=400)
        try:
            sess = hub.address_teammate(vsid, teammate_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "voice_session_not_found"}, status=404)
        return web.json_response({
            "ok": True,
            "voice_session_id": sess.voice_session_id,
            "session_id": sess.session_id,
            "generation": sess.generation,
            "agent_id": sess.agent_id,
            "teammate_id": sess.teammate_id,
            "state": hub.effective_state(),
        })

    async def append_transcript(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        vsid = request.match_info["voice_session_id"]
        active = hub.active_session
        if active is None or active.voice_session_id != vsid:
            return web.json_response({"ok": False, "error": "voice_session_not_found"}, status=404)
        body = await optional_json_body(request)
        sid = str(body.get("session_id") or active.session_id).strip()
        raw_gen = body.get("generation")
        if raw_gen is None:
            return web.json_response({"ok": False, "error": "generation is required"}, status=400)
        role = str(body.get("role") or "user").strip()
        text = str(body.get("text") or "").strip()
        ok, reason = hub.append_transcript(session_id=sid, generation=int(raw_gen), role=role, text=text)
        if not ok:
            return web.json_response({"ok": False, "error": reason}, status=409)
        return web.json_response({"ok": True, "session_id": sid, "generation": int(raw_gen)})

    async def close_session(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        vsid = request.match_info["voice_session_id"]
        closed = hub.close_session(vsid)
        if not closed:
            return web.json_response({"ok": False, "error": "voice_session_not_found"}, status=404)
        return web.json_response({"ok": True, "closed": True, "voice_session_id": vsid, "state": "off"})

    app.router.add_get("/v1/voice/session", get_session)
    app.router.add_post("/v1/voice/session/open", open_session)
    app.router.add_post("/v1/voice/session/{voice_session_id}/address", address_teammate)
    app.router.add_post("/v1/voice/session/{voice_session_id}/transcript", append_transcript)
    app.router.add_post("/v1/voice/session/{voice_session_id}/close", close_session)


__all__ = ["register_voice_session_routes"]

"""Owner-local aiohttp routes for channel sender authorization and DM pairing (H43)."""

from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from jaeger_channels.pairing import PAIRING_POLICIES, PairingConflict

from .routes_helpers import owner_local_only, strict_json_object


def register_channel_pairing_routes(app: web.Application, *, channel_hub: Any) -> None:
    """Register /v1/channels/pairing* owner-local routes on the Gateway aiohttp app."""

    def _require_pairing(request: web.Request) -> web.Response | Any:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Channel pairing is owner-local only."}, status=403)
        if channel_hub is None or getattr(channel_hub, "pairing", None) is None:
            return web.json_response({"ok": False, "error": "channel pairing unavailable"}, status=501)
        return channel_hub.pairing

    async def pairing_overview(request: web.Request) -> web.Response:
        pairing = _require_pairing(request)
        if isinstance(pairing, web.Response):
            return pairing
        channel = (request.query.get("channel") or "").strip() or None
        try:
            pending = await asyncio.to_thread(pairing.list_pending, channel=channel)
            approved = await asyncio.to_thread(pairing.list_approved, channel=channel)
            policies = await asyncio.to_thread(pairing.list_policies)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(
            {
                "ok": True,
                "policies": policies,
                "supported_policies": list(PAIRING_POLICIES),
                "pending": [p.to_dict() for p in pending],
                "approved": [a.to_dict() for a in approved],
                "pending_count": len(pending),
                "approved_count": len(approved),
            }
        )

    async def pairing_set_policy(request: web.Request) -> web.Response:
        pairing = _require_pairing(request)
        if isinstance(pairing, web.Response):
            return pairing
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if set(body) != {"channel", "policy"} or not isinstance(body["channel"], str) or not isinstance(body["policy"], str):
            return web.json_response({"ok": False, "error": "channel and policy strings are required"}, status=400)
        try:
            updated = await asyncio.to_thread(pairing.set_policy, body["channel"], body["policy"])
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **updated})

    async def pairing_request(request: web.Request) -> web.Response:
        pairing = _require_pairing(request)
        if isinstance(pairing, web.Response):
            return pairing
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if not set(body).issubset({"channel", "sender_id", "display_name", "ttl_seconds"}):
            return web.json_response({"ok": False, "error": "unexpected fields in pairing request"}, status=400)
        channel = body.get("channel")
        sender_id = body.get("sender_id")
        display_name = body.get("display_name", "")
        ttl_seconds = body.get("ttl_seconds")
        if not isinstance(channel, str) or not isinstance(sender_id, str) or not isinstance(display_name, str):
            return web.json_response({"ok": False, "error": "channel and sender_id must be strings"}, status=400)
        if ttl_seconds is not None and (type(ttl_seconds) not in (int, float) or ttl_seconds <= 0):
            return web.json_response({"ok": False, "error": "ttl_seconds must be a positive number"}, status=400)
        try:
            req = await asyncio.to_thread(
                pairing.request_pairing, channel, sender_id, display_name=display_name, ttl_seconds=ttl_seconds,
            )
        except PairingConflict as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=429)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "request": req.to_dict()}, status=201)

    async def pairing_approve(request: web.Request) -> web.Response:
        pairing = _require_pairing(request)
        if isinstance(pairing, web.Response):
            return pairing
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if not set(body).issubset({"code", "label"}) or not isinstance(body.get("code"), str):
            return web.json_response({"ok": False, "error": "code string is required"}, status=400)
        label = body.get("label", "")
        if not isinstance(label, str):
            return web.json_response({"ok": False, "error": "label must be a string"}, status=400)
        try:
            res = await asyncio.to_thread(pairing.approve_code, body["code"], label=label)
        except KeyError:
            return web.json_response({"ok": False, "error": "pairing code not found"}, status=404)
        except PairingConflict as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **res})

    async def pairing_deny(request: web.Request) -> web.Response:
        pairing = _require_pairing(request)
        if isinstance(pairing, web.Response):
            return pairing
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if set(body) != {"code"} or not isinstance(body.get("code"), str):
            return web.json_response({"ok": False, "error": "code string is required"}, status=400)
        try:
            req = await asyncio.to_thread(pairing.deny_code, body["code"])
        except KeyError:
            return web.json_response({"ok": False, "error": "pairing code not found"}, status=404)
        except PairingConflict as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "request": req})

    async def pairing_add_approved(request: web.Request) -> web.Response:
        pairing = _require_pairing(request)
        if isinstance(pairing, web.Response):
            return pairing
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if not set(body).issubset({"channel", "sender_id", "label"}):
            return web.json_response({"ok": False, "error": "unexpected fields"}, status=400)
        channel = body.get("channel")
        sender_id = body.get("sender_id")
        label = body.get("label", "")
        if not isinstance(channel, str) or not isinstance(sender_id, str) or not isinstance(label, str):
            return web.json_response({"ok": False, "error": "channel and sender_id must be strings"}, status=400)
        try:
            approved = await asyncio.to_thread(pairing.add_approved, channel, sender_id, label=label)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "approved": approved.to_dict()}, status=201)

    async def pairing_revoke_approved(request: web.Request) -> web.Response:
        pairing = _require_pairing(request)
        if isinstance(pairing, web.Response):
            return pairing
        channel = request.match_info["channel"]
        sender_id = request.match_info["sender_id"]
        try:
            removed = await asyncio.to_thread(pairing.revoke_approved, channel, sender_id)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if not removed:
            return web.json_response({"ok": False, "error": "approved sender not found"}, status=404)
        return web.json_response({"ok": True, "revoked": {"channel": channel.strip().lower(), "sender_id": sender_id.strip()}})

    app.router.add_get("/v1/channels/pairing", pairing_overview)
    app.router.add_put("/v1/channels/pairing/policy", pairing_set_policy)
    app.router.add_post("/v1/channels/pairing/request", pairing_request)
    app.router.add_post("/v1/channels/pairing/approve", pairing_approve)
    app.router.add_post("/v1/channels/pairing/deny", pairing_deny)
    app.router.add_post("/v1/channels/pairing/approved", pairing_add_approved)
    app.router.add_delete("/v1/channels/pairing/approved/{channel}/{sender_id}", pairing_revoke_approved)


__all__ = ["register_channel_pairing_routes"]

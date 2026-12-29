"""Modular aiohttp route registrations for external messaging channels, remote SSH hosts, and Apple Home."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Any, Callable

from aiohttp import web

from jaeger_channels.relay import DeliveryConflict

from jaeger_channels.pairing import PairingConflict

from .routes_channels_pairing import register_channel_pairing_routes
from .routes_helpers import owner_local_only, strict_json_object
from .store import RequestConflictError
import logging
logger = logging.getLogger(__name__)

SUPPORTED_EXTERNAL_CHANNELS = frozenset({"telegram", "discord", "slack", "imessage", "matrix", "webhook"})


async def channels_reconcile(request: web.Request, *, channel_hub: Any) -> web.Response:
    if not owner_local_only(request):
        return web.json_response({"ok": False, "error": "Delivery reconciliation is owner-local only."}, status=403)
    if channel_hub is None:
        return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
    body = await strict_json_object(request)
    if isinstance(body, web.Response):
        return body
    if set(body) != {"delivered"} or type(body["delivered"]) is not bool:
        return web.json_response({"ok": False, "error": "delivered must be a boolean"}, status=400)
    try:
        msg = await asyncio.to_thread(channel_hub.reconcile_delivery, request.match_info["message_id"], delivered=body["delivered"])
    except KeyError:
        return web.json_response({"ok": False, "error": "message not found"}, status=404)
    except DeliveryConflict as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=409)
    return web.json_response({"ok": True, "message": msg.to_dict()})


async def channels_drafts_list(request: web.Request, *, store: Any, channel_hub: Any) -> web.Response:
    if not owner_local_only(request):
        return web.json_response({"ok": False, "error": "Channel drafts are owner-local only."}, status=403)
    if channel_hub is None:
        return web.json_response({"ok": True, "drafts": [], "pending_count": 0})
    raw_limit = request.query.get("limit")
    limit = 50
    if raw_limit is not None:
        try:
            limit = max(1, min(200, int(raw_limit)))
        except ValueError:
            return web.json_response({"ok": False, "error": "limit must be an integer"}, status=400)
    status_filter = (request.query.get("status") or "queued_for_approval").strip()
    await asyncio.to_thread(store.stage_notification_emails, channel_hub)
    drafts = await asyncio.to_thread(
        channel_hub.list_outbox,
        limit=limit,
        status=None if status_filter == "all" else status_filter,
    )
    return web.json_response({"ok": True, "drafts": [m.to_dict() for m in drafts], "pending_count": len(drafts)})


async def channels_draft_patch(request: web.Request, *, channel_hub: Any) -> web.Response:
    if not owner_local_only(request):
        return web.json_response({"ok": False, "error": "Draft editing is owner-local only."}, status=403)
    if channel_hub is None:
        return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
    body = await strict_json_object(request)
    if isinstance(body, web.Response):
        return body
    if not body or not set(body).issubset({"recipient", "body"}):
        return web.json_response({"ok": False, "error": "Provide recipient and/or body to update a draft."}, status=400)
    recipient = body.get("recipient")
    if "recipient" in body and (not isinstance(recipient, str) or not recipient.strip() or len(recipient) > 512):
        return web.json_response({"ok": False, "error": "recipient must be a non-empty string up to 512 chars"}, status=400)
    content = body.get("body")
    if "body" in body and (not isinstance(content, str) or not content.strip() or len(content) > 20_000):
        return web.json_response({"ok": False, "error": "body must be a non-empty string up to 20000 chars"}, status=400)
    try:
        msg = await asyncio.to_thread(
            channel_hub.update_draft,
            request.match_info["message_id"],
            recipient=recipient if "recipient" in body else None,
            body=content if "body" in body else None,
        )
    except KeyError:
        return web.json_response({"ok": False, "error": "message not found"}, status=404)
    except DeliveryConflict as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=409)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    return web.json_response({"ok": True, "message": msg.to_dict()})


async def channels_draft_discard(request: web.Request, *, channel_hub: Any) -> web.Response:
    if not owner_local_only(request):
        return web.json_response({"ok": False, "error": "Draft discard is owner-local only."}, status=403)
    if channel_hub is None:
        return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
    reason = ""
    raw = await request.text()
    if raw.strip():
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if not set(body).issubset({"reason"}):
            return web.json_response({"ok": False, "error": "Only optional reason is accepted."}, status=400)
        if "reason" in body:
            if not isinstance(body["reason"], str) or len(body["reason"]) > 500:
                return web.json_response({"ok": False, "error": "reason must be a string up to 500 chars"}, status=400)
            reason = body["reason"]
    try:
        msg = await asyncio.to_thread(channel_hub.discard_draft, request.match_info["message_id"], reason=reason)
    except KeyError:
        return web.json_response({"ok": False, "error": "message not found"}, status=404)
    except DeliveryConflict as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=409)
    return web.json_response({"ok": True, "message": msg.to_dict()})


# health: allow JH007 -- pre-existing structure on master; split tracked separately
def register_channels_remote_routes(
    app: web.Application,
    *,
    store: Any,
    channel_hub: Any = None,
    channel_config: Any = None,
    channel_ingress: Any = None,
    remote_hosts: Any = None,
    apple_home_status_getter: Callable[[], dict[str, Any]] | None = None,
    apple_home_setup_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
    """Register `/v1/channels*`, `/v1/sessions/{id}/channel-reply`, `/v1/remote*`, and `/v1/integrations/apple-home*`."""

    async def channels_status(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Channel outbox is owner-local only."}, status=403)
        if channel_hub is None:
            return web.json_response({"ok": True, "channels": {}, "outbox": []})
        await asyncio.to_thread(store.stage_notification_emails, channel_hub)
        return web.json_response({
            "ok": True,
            "email_preferences": store.email_preferences(),
            "channels": channel_hub.status(),
            "config": channel_config.public_summary() if channel_config is not None else {},
            "ingress": channel_ingress.status() if channel_ingress is not None else {"pollers": {}},
            "outbox": [m.to_dict() for m in channel_hub.list_outbox(limit=25)],
        })

    async def email_preferences(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"error": "owner-local settings only"}, status=403)
        data = await strict_json_object(request)
        if isinstance(data, web.Response):
            return data
        if not isinstance(data.get("responses"), bool) or not isinstance(data.get("tasks"), bool):
            return web.json_response({"error": "expected boolean preferences"}, status=400)
        from jaeger_channels.email_transport import mailbox
        try:
            address = mailbox(data["recipient"]) if data.get("recipient") else ""
            if not address and (data["responses"] or data["tasks"]):
                raise ValueError("recipient required")
        except (ValueError, TypeError, AttributeError):
            return web.json_response({"error": "invalid recipient"}, status=400)
        store.save_email_preferences(address, data["responses"], data["tasks"])
        return web.json_response({"ok": True})

    async def channels_send(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Channel send is owner-local only."}, status=403)
        if channel_hub is None:
            return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        channel = str(body.get("channel") or "local_log")
        approved = bool(body.get("approved", False)) and channel == "local_log"
        try:
            msg = await asyncio.to_thread(
                channel_hub.enqueue, channel=channel, recipient=str(body.get("recipient") or "owner"),
                body=str(body.get("body") or ""), approved=approved, dry_run=bool(body.get("dry_run", False)),
                delivery_key=request.headers.get("Idempotency-Key"),
            )
        except DeliveryConflict as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "message": msg.to_dict()}, status=201)

    async def channels_approve(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Message approval is owner-local only."}, status=403)
        if channel_hub is None:
            return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        message_id = request.match_info["message_id"]
        retry = body.get("retry", False)
        if type(retry) is not bool:
            return web.json_response({"ok": False, "error": "retry must be a boolean"}, status=400)
        try:
            msg = await asyncio.to_thread(channel_hub.approve_delivery, message_id, retry=retry)
        except KeyError:
            return web.json_response({"ok": False, "error": "message not found"}, status=404)
        return web.json_response({"ok": True, "message": msg.to_dict()})

    async def channels_inbound(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Inbound channel messages are owner-local only."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        expected = {"channel", "external_thread_id", "external_message_id", "sender", "body"}
        if set(body.keys()) != expected:
            return web.json_response(
                {"ok": False, "error": "body must contain exactly channel, external_thread_id, external_message_id, sender, body"},
                status=400,
            )
        channel = body["channel"]
        if not isinstance(channel, str) or channel not in SUPPORTED_EXTERNAL_CHANNELS:
            return web.json_response(
                {"ok": False, "error": f"channel must be one of {sorted(SUPPORTED_EXTERNAL_CHANNELS)}"}, status=400
            )
        for field in ("external_thread_id", "external_message_id", "sender", "body"):
            if not isinstance(body[field], str):
                return web.json_response({"ok": False, "error": f"{field} must be a string"}, status=400)
        if channel_hub is not None and getattr(channel_hub, "pairing", None) is not None:
            try:
                auth_check = await asyncio.to_thread(channel_hub.pairing.check_inbound, channel, body["sender"])
            except PairingConflict as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=429)
            except ValueError:
                return web.json_response({"ok": False, "error": "invalid inbound channel message"}, status=400)
            if not auth_check.get("authorized"):
                return web.json_response({"ok": False, "error": "sender_not_authorized", **auth_check}, status=403)
        try:
            result = await asyncio.to_thread(
                store.ingest_channel_message, channel, body["external_thread_id"], body["external_message_id"], body["sender"], body["body"],
            )
        except RequestConflictError:
            return web.json_response({"ok": False, "error": "conflicting replay of an already-ingested external message"}, status=409)
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid inbound channel message"}, status=400)
        return web.json_response({"ok": True, "message": result}, status=200 if result.get("replayed") else 201)

    async def channels_reply(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Channel replies are owner-local only."}, status=403)
        if channel_hub is None:
            return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        content = body.get("body")
        if set(body) != {"body"} or not isinstance(content, str) or not content.strip() or len(content) > 20_000:
            return web.json_response({"ok": False, "error": "A nonempty body of up to 20000 characters is required."}, status=400)
        destination = await asyncio.to_thread(store.external_channel_destination, request.match_info["session_id"])
        if destination is None:
            return web.json_response({"ok": False, "error": "External conversation not found."}, status=404)
        channel, recipient = destination
        if channel not in SUPPORTED_EXTERNAL_CHANNELS or channel not in channel_hub.status()["configured_adapters"]:
            return web.json_response({"ok": False, "error": "External channel adapter unavailable."}, status=503)
        try:
            message = await asyncio.to_thread(
                channel_hub.enqueue, channel=channel, recipient=recipient, body=content,
                delivery_key=request.headers.get("Idempotency-Key"),
            )
        except DeliveryConflict as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "message": message.to_dict()}, status=201)

    async def list_remote_hosts(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote hosts are owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": True, "hosts": []})
        return web.json_response({"ok": True, "hosts": remote_hosts.list_public()})

    async def discover_remote_routes_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote discovery is owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": False, "error": "remote hosts unavailable"}, status=501)
        from jaeger_tools import discover_remote_routes
        return web.json_response(await asyncio.to_thread(discover_remote_routes, remote_hosts))

    async def connect_remote_host_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote connect is owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": False, "error": "remote hosts unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        target = str(body.get("target") or "").strip()
        if not target:
            return web.json_response({"ok": False, "error": "target is required"}, status=400)
        from jaeger_tools import RemoteExecError, connect_remote_host
        try:
            res = await asyncio.to_thread(
                connect_remote_host, remote_hosts, target,
                alias=str(body.get("alias") or ""), user=str(body.get("user") or ""), probe=bool(body.get("probe", True)),
            )
            return web.json_response(res, status=200 if res.get("ok") else 404)
        except RemoteExecError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def upsert_remote_host(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote hosts are owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": False, "error": "remote hosts unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        from jaeger_tools import RemoteExecError, RemoteHostConfig
        alias = request.match_info["alias"]
        try:
            cfg = RemoteHostConfig(
                alias=alias,
                hostname=str(body.get("hostname") or "").strip(),
                user=str(body.get("user") or "").strip(),
                port=int(body.get("port") or 22),
                identity_file=str(body.get("identity_file") or "").strip(),
                strict_host_key=str(body.get("strict_host_key") or "accept-new").strip(),
                allowed_prefixes=tuple(str(p).strip() for p in (body.get("allowed_prefixes") or ()) if str(p).strip()),
                enabled=bool(body.get("enabled", True)),
                notes=str(body.get("notes") or "")[:240],
            )
            saved = remote_hosts.upsert(cfg)
        except (RemoteExecError, ValueError, TypeError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "host": saved.to_public_dict()})

    async def delete_remote_host(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote hosts are owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": False, "error": "remote hosts unavailable"}, status=501)
        alias = request.match_info["alias"]
        if not remote_hosts.remove(alias):
            return web.json_response({"ok": False, "error": "host not found"}, status=404)
        return web.json_response({"ok": True, "deleted": alias})

    async def get_apple_home_status(_request: web.Request) -> web.Response:
        if apple_home_status_getter is None:
            return web.json_response({"ok": False, "macos": False, "error": "Apple Home integration requires full macOS mode."})
        try:
            return web.json_response(await asyncio.to_thread(apple_home_status_getter))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def post_apple_home_setup(request: web.Request) -> web.Response:
        if apple_home_setup_runner is None:
            return web.json_response({"ok": False, "error": "Apple Home integration requires full macOS mode."}, status=501)
        body = await request.json()
        try:
            return web.json_response(await asyncio.to_thread(apple_home_setup_runner, dict(body or {})))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    app.router.add_get("/v1/channels/status", channels_status)
    app.router.add_put("/v1/channels/email/preferences", email_preferences)
    app.router.add_post("/v1/channels/send", channels_send)
    app.router.add_get("/v1/channels/drafts", partial(channels_drafts_list, store=store, channel_hub=channel_hub))
    app.router.add_patch("/v1/channels/messages/{message_id}", partial(channels_draft_patch, channel_hub=channel_hub))
    app.router.add_post("/v1/channels/messages/{message_id}/discard", partial(channels_draft_discard, channel_hub=channel_hub))
    app.router.add_post("/v1/channels/messages/{message_id}/approve", channels_approve)
    app.router.add_post("/v1/channels/messages/{message_id}/reconcile", partial(channels_reconcile, channel_hub=channel_hub))
    app.router.add_post("/v1/channels/inbound", channels_inbound)
    register_channel_pairing_routes(app, channel_hub=channel_hub)
    app.router.add_post("/v1/sessions/{session_id}/channel-reply", channels_reply)
    app.router.add_get("/v1/remote/hosts", list_remote_hosts)
    app.router.add_get("/v1/remote/discover", discover_remote_routes_route)
    app.router.add_post("/v1/remote/connect", connect_remote_host_route)
    app.router.add_put("/v1/remote/hosts/{alias}", upsert_remote_host)
    app.router.add_delete("/v1/remote/hosts/{alias}", delete_remote_host)
    app.router.add_get("/v1/integrations/apple-home/status", get_apple_home_status)
    app.router.add_post("/v1/integrations/apple-home/setup", post_apple_home_setup)


__all__ = ["SUPPORTED_EXTERNAL_CHANNELS", "register_channels_remote_routes"]

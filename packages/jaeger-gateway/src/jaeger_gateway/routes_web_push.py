"""Owner-local HTTP routes for G13 Web Push subscriptions, notifications, and inbound wakes."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from typing import Any

from aiohttp import web

from .routes_helpers import owner_local_only, strict_json_object
from .web_push import WebPushService

WEB_PUSH_KEY: web.AppKey[WebPushService] = web.AppKey("web_push", WebPushService)


# health: allow JH007 -- pre-existing structure on master; split tracked separately
def register_web_push_routes(
    app: web.Application,
    *,
    web_push: WebPushService,
    store: Any = None,
    coordinator: Any = None,
    global_bus: Any = None,
) -> None:
    def _require_owner(request: web.Request) -> web.Response | None:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Web Push and inbound wakes are owner-local only."}, status=403)
        return None

    async def get_push_status(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        return web.json_response({"ok": True, **web_push.status_snapshot()})

    async def get_vapid_public_key(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        return web.json_response({"ok": True, **web_push.get_vapid_public_key()})

    async def rotate_vapid_keys(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body: dict[str, Any] = {}
        if request.can_read_body:
            parsed = await strict_json_object(request)
            if isinstance(parsed, web.Response):
                return parsed
            body = parsed
        subject = str(body.get("subject")).strip() if body.get("subject") else None
        return web.json_response({"ok": True, **web_push.rotate_vapid_keys(subject=subject)})

    async def list_push_subscriptions(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        subs = web_push.list_subscriptions()
        return web.json_response({"ok": True, "subscriptions": subs, "count": len(subs)})

    async def upsert_push_subscription(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        keys = body.get("keys")
        if not isinstance(keys, dict):
            return web.json_response({"ok": False, "error": "Subscription must include keys.p256dh and keys.auth."}, status=400)
        try:
            sub = web_push.upsert_subscription(
                endpoint=str(body.get("endpoint") or ""),
                p256dh=str(keys.get("p256dh") or ""),
                auth=str(keys.get("auth") or ""),
                device_label=str(body.get("device_label") or ""),
                user_agent=str(body.get("user_agent") or request.headers.get("User-Agent") or ""),
                categories=body.get("categories") if isinstance(body.get("categories"), list) else None,
                enabled=bool(body.get("enabled", True)),
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "subscription": sub}, status=201)

    async def patch_push_subscription(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        sub_id = request.match_info["subscription_id"]
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        updated = web_push.update_subscription(
            sub_id,
            device_label=str(body["device_label"]) if "device_label" in body else None,
            categories=body["categories"] if isinstance(body.get("categories"), list) else None,
            enabled=bool(body["enabled"]) if "enabled" in body else None,
        )
        if updated is None:
            return web.json_response({"ok": False, "error": "Subscription not found."}, status=404)
        return web.json_response({"ok": True, "subscription": updated})

    async def delete_push_subscription(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        sub_id = request.match_info["subscription_id"]
        deleted = web_push.delete_subscription(sub_id)
        if not deleted:
            return web.json_response({"ok": False, "error": "Subscription not found."}, status=404)
        return web.json_response({"ok": True, "subscription_id": sub_id, "deleted": True})

    async def send_push_notification(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await web_push.send_notification(
                title=str(body.get("title") or ""),
                body=str(body.get("body") or ""),
                category=str(body.get("category") or "system"),
                url=str(body.get("url") or "/"),
                tag=str(body["tag"]) if body.get("tag") else None,
                urgency=str(body.get("urgency") or "normal"),
                ttl_seconds=int(body.get("ttl_seconds") or 3600),
                subscription_id=str(body["subscription_id"]) if body.get("subscription_id") else None,
                dry_run=bool(body.get("dry_run", False)),
                data=body.get("data") if isinstance(body.get("data"), dict) else None,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **res})

    async def list_push_deliveries(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        try:
            limit = int(request.query.get("limit") or "50")
        except ValueError:
            limit = 50
        deliveries = web_push.list_deliveries(limit=limit)
        return web.json_response({"ok": True, "deliveries": deliveries, "count": len(deliveries)})

    async def create_inbound_wake(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        source = str(body.get("source") or "external")
        title = str(body.get("title") or "")
        wake_body = str(body.get("body") or "")
        priority = str(body.get("priority") or "normal")
        session_id = str(body["session_id"]).strip() if body.get("session_id") else None
        metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        trigger_run = bool(body.get("trigger_run", False))
        notify_push = bool(body.get("notify_push", True))
        dry_run = bool(body.get("dry_run", False))

        try:
            wake = web_push.record_wake(
                source=source,
                title=title,
                body=wake_body,
                priority=priority,
                session_id=session_id,
                metadata=metadata,
                status="received",
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

        run_id: str | None = None
        target_sid = session_id
        status = "received"

        if trigger_run and coordinator is not None:
            if not target_sid and store is not None:
                sess = store.create_session(title=f"Wake: {title[:60]}")
                target_sid = str(sess["session_id"])
            if target_sid:
                prompt = f"[Inbound wake from {source}] {title}"
                if wake_body:
                    prompt += f"\n\n{wake_body}"
                try:
                    sub = coordinator.submit(target_sid, prompt)
                    if isinstance(sub, tuple) and sub:
                        run_id = str(sub[0] or "") or None
                    else:
                        run_id = str(getattr(sub, "request_id", None) or (sub.get("request_id") if isinstance(sub, dict) else "")) or None
                    status = "dispatched"
                except Exception:
                    logger.debug("handled exception in routes_web_push", exc_info=True)
                    status = "error"

        push_result: dict[str, Any] | None = None
        push_sent_count = 0
        if notify_push:
            urgency = "high" if priority in ("high", "urgent") else "normal"
            push_result = await web_push.send_notification(
                title=title,
                body=wake_body or f"Inbound wake from {source}",
                category="wakes",
                url=f"/?session={target_sid}" if target_sid else "/",
                tag=wake["wake_id"],
                urgency=urgency,
                dry_run=dry_run,
                data={"wake_id": wake["wake_id"], "source": source, "session_id": target_sid},
            )
            push_sent_count = int(push_result.get("sent") or 0)

        updated = web_push.update_wake(
            wake["wake_id"],
            status=status,
            run_id=run_id,
            session_id=target_sid,
            push_sent_count=push_sent_count,
        ) or wake

        if global_bus is not None:
            try:
                global_bus.publish("wake.received", updated)
            except Exception:
                logger.debug("handled exception in routes_web_push", exc_info=True)
                pass

        return web.json_response({"ok": True, "wake": updated, "push": push_result}, status=201)

    async def list_inbound_wakes(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        source = str(request.query.get("source") or "").strip() or None
        status = str(request.query.get("status") or "").strip() or None
        try:
            limit = int(request.query.get("limit") or "50")
        except ValueError:
            limit = 50
        wakes = web_push.list_wakes(source=source, status=status, limit=limit)
        return web.json_response({"ok": True, "wakes": wakes, "count": len(wakes)})

    async def get_inbound_wake(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        wake = web_push.get_wake(request.match_info["wake_id"])
        if wake is None:
            return web.json_response({"ok": False, "error": "Wake not found."}, status=404)
        return web.json_response({"ok": True, "wake": wake})

    async def delete_inbound_wake(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        wake_id = request.match_info["wake_id"]
        if not web_push.delete_wake(wake_id):
            return web.json_response({"ok": False, "error": "Wake not found."}, status=404)
        return web.json_response({"ok": True, "wake_id": wake_id, "deleted": True})

    app.router.add_get("/v1/push/status", get_push_status)
    app.router.add_get("/v1/push/vapid-public-key", get_vapid_public_key)
    app.router.add_post("/v1/push/vapid-rotate", rotate_vapid_keys)
    app.router.add_get("/v1/push/subscriptions", list_push_subscriptions)
    app.router.add_post("/v1/push/subscriptions", upsert_push_subscription)
    app.router.add_patch("/v1/push/subscriptions/{subscription_id}", patch_push_subscription)
    app.router.add_delete("/v1/push/subscriptions/{subscription_id}", delete_push_subscription)
    app.router.add_post("/v1/push/send", send_push_notification)
    app.router.add_get("/v1/push/deliveries", list_push_deliveries)
    app.router.add_post("/v1/wakes/inbound", create_inbound_wake)
    app.router.add_get("/v1/wakes/inbound", list_inbound_wakes)
    app.router.add_get("/v1/wakes/inbound/{wake_id}", get_inbound_wake)
    app.router.add_delete("/v1/wakes/inbound/{wake_id}", delete_inbound_wake)


__all__ = ["WEB_PUSH_KEY", "register_web_push_routes"]

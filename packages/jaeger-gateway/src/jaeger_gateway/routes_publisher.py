"""Local owner controls separate from the model's tool surface."""

import asyncio
from aiohttp import web
from .routes_helpers import owner_local_only


def register_publisher_routes(app, plugins):
    async def route(request):
        publisher = plugins.service("youtube-publisher", "publisher")
        if not owner_local_only(request) or publisher is None:
            raise web.HTTPForbidden()

        def check():
            if plugins.service("youtube-publisher", "publisher") is not publisher or (
                plugins._governor is not None
                and plugins._governor.snapshot().get("estop_active")
            ):
                raise ValueError("Publisher disabled or stopped.")

        key = request.match_info.get("key")
        try:
            check()
            if request.method == "GET":
                result = await asyncio.to_thread(publisher.owner_review, key)
            else:
                if request.content_type != "application/json":
                    raise web.HTTPUnsupportedMediaType()
                body = await request.json()
                if not isinstance(body, dict):
                    raise web.HTTPBadRequest()
                if key:
                    result = await asyncio.to_thread(
                        publisher.confirm, key, body, check
                    )
                elif body == {"connect": True}:
                    result = await asyncio.to_thread(publisher.connect)
                else:
                    raise web.HTTPBadRequest()
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            if isinstance(exc, web.HTTPException):
                raise
            return web.json_response(
                {"ok": False, "error": "Check local OAuth setup and channel status."},
                status=502,
            )
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    base = "/v1/plugins/youtube-publisher"
    app.router.add_post(base + "/connect", route)
    app.router.add_get(base + "/review/{key}", route)
    app.router.add_post(base + "/confirm/{key}", route)

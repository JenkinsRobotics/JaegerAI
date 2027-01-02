"""Local-owner routes. Only invalidation notices go over the shared global event stream."""

import asyncio
from aiohttp import web
from .global_events import STUDIO_CHANGED
from .routes_helpers import owner_local_only


def register_studio_routes(app, jobs, global_bus=None):
    tasks = set()

    async def start(_):
        if global_bus is not None:
            jobs.notify = lambda: global_bus.publish(STUDIO_CHANGED, {})

    async def stop(_):
        jobs.notify = lambda: None
        for key in list(jobs.active):
            jobs.cancel(key)
        if tasks:
            await asyncio.wait(tasks, timeout=5)

    app.on_startup.append(start)
    app.on_shutdown.append(stop)

    async def studios(request):
        if not owner_local_only(request):
            return web.json_response(
                {"error": "Studios require local owner access."}, status=403
            )
        headers = {
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if request.method in ("GET", "HEAD"):
            if key := request.match_info.get("job"):
                path = await asyncio.to_thread(jobs.file, key)
                if not path:
                    raise web.HTTPNotFound()
                return web.FileResponse(path, headers=headers)
            before = request.query.get("before", "")
            if before and (
                len(before) != 32 or any(c not in "0123456789abcdef" for c in before)
            ):
                raise web.HTTPBadRequest()
            return web.json_response(
                await asyncio.to_thread(jobs.snapshot, before), headers=headers
            )
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        if key := request.match_info.get("job"):
            return web.json_response({"ok": jobs.cancel(key)})
        try:
            body = await request.json()
            run = await asyncio.to_thread(jobs.prepare, body)
        except (TypeError, ValueError, RecursionError, OverflowError) as exc:
            return web.json_response({"error": str(exc)[:300]}, status=400)
        except RuntimeError as exc:
            return web.json_response({"error": str(exc)}, status=409)
        task = asyncio.create_task(asyncio.to_thread(jobs.background, *run))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return web.json_response({"job": run[0]}, status=202, headers=headers)

    app.router.add_get("/v1/studios", studios)
    app.router.add_get("/v1/studios/files/{job}", studios)
    app.router.add_post("/v1/studios/jobs", studios)
    app.router.add_post("/v1/studios/cancel/{job}", studios)

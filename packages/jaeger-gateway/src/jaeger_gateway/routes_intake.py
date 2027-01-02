"""Knowledge-intake Gateway routes: status, source switches, and cited search.

Only metadata crosses the status/sources boundary — counts, switch states and cursors.
The per-source switch and local knowledge search require local owner access
(``owner_local_only``), and a fresh install reports every source as disabled.
"""

from __future__ import annotations

import asyncio
import os
import threading
from typing import Any, Callable, Sequence

from aiohttp import web

from jaeger_memory.intake import IntakeStore, SourceSwitches
from jaeger_memory.intake.store import UnknownSource

from .routes_helpers import is_owner_actor, owner_local_only, strict_json_object

MAX_LIMIT = 50
NO_STORE = {"Cache-Control": "no-store"}


def register_intake_routes(
    app: web.Application,
    *,
    intake_store: Any = None,
    governor: Any = None,
    runtime: Any = None,
    knowledge_index: Any = None,
    searcher: Callable[..., Sequence[Any]] | None = None,
) -> None:
    """Register ``/v1/intake/status``, ``/v1/intake/sources`` (+ switch), and ``/v1/intake/search``.

    ``intake_store``, ``knowledge_index``, and ``searcher`` may be ``None``: the store and
    index are created lazily on first request so constructing the Gateway app never touches
    ``~/.jaeger/intake`` in tests.
    """
    lock = threading.RLock()
    state: dict[str, Any] = {
        "store": intake_store,
        "index": knowledge_index,
        "searcher": searcher,
        "mode": "lexical",
    }

    def _store() -> IntakeStore:
        if state["store"] is None:
            with lock:
                if state["store"] is None:
                    state["store"] = IntakeStore(
                        db_path=os.environ.get("JAEGER_INTAKE_DB") or None,
                        state_dir=getattr(runtime, "state_dir", None),
                    )
        return state["store"]

    async def _polling_context(_app: web.Application):
        from jaeger_memory.intake.readers import default_readers

        from .runtime_modules.intake_runtime_service import IntakeRuntimeService

        # A runtime may serve two apps. Lease one service until the last app exits.
        owner = runtime if intake_store is None else None
        guard = asyncio.Lock()
        if owner is not None:
            guard = vars(owner).setdefault("_intake_lock", guard)
        async with guard:
            service = getattr(owner, "intake_service", None)
            managed = service is None or getattr(owner, "_intake_users", 0) > 0
            if service is None:
                service = IntakeRuntimeService(
                    store=await asyncio.to_thread(_store), governor=governor,
                    readers=default_readers(), enable_triage=False,
                )
                try:
                    service.start_background(interval_s=service.scheduler.config.live_interval_s)
                except Exception:
                    if intake_store is None:
                        await asyncio.to_thread(service.close)
                    raise
                if owner is not None:
                    owner.intake_service = service
            if owner is not None and managed:
                owner._intake_users = getattr(owner, "_intake_users", 0) + 1
            state["store"] = service.store
            state["index"] = knowledge_index if knowledge_index is not None else service.index
        try:
            yield
        finally:
            async with guard:
                if owner is not None and managed:
                    owner._intake_users -= 1
                if managed and not getattr(owner, "_intake_users", 0):
                    if owner is not None:
                        owner.intake_service = None
                    await asyncio.to_thread(service.stop, timeout_s=None)
                    if intake_store is None:
                        await asyncio.to_thread(service.store.close)
                state["store"], state["index"] = intake_store, knowledge_index

    # Deployment permission is separate from owner consent for each source.
    if os.environ.get("JAEGER_INTAKE_POLLING") == "1" and callable(getattr(governor, "snapshot", None)):
        app.cleanup_ctx.append(_polling_context)

    def _switches() -> SourceSwitches:
        return SourceSwitches(_store())

    def _index() -> Any:
        if state["index"] is None:
            with lock:
                if state["index"] is None:
                    from jaeger_memory.intake import KnowledgeIndex, OllamaEmbeddingClient

                    state["index"] = KnowledgeIndex(_store(), embedder=OllamaEmbeddingClient(timeout=1.5))
        return state["index"]

    def _run_search(query: str, sources: Any, people: Any, since: Any, limit: int) -> list[Any]:
        if state["searcher"] is not None:
            hits = state["searcher"](query, sources=sources, people=people, since=since, limit=limit)
            return list(hits)
        index = _index()
        hits = index.search(query, sources=sources, people=people, since=since, limit=limit)
        state["mode"] = getattr(index, "last_query_mode", "lexical")
        return list(hits)

    def _as_list(value: Any) -> list[str] | None:
        if value is None or value == "":
            return None
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        if isinstance(value, (list, tuple)):
            return [str(part).strip() for part in value if str(part).strip()]
        return None

    async def intake_status(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Intake status requires owner access."}, status=403)
        status = dict(await asyncio.to_thread(_store().status))
        # Keep local database locations off the wire.
        status.pop("db_path", None)
        status.pop("db", None)
        return web.json_response({"ok": True, "intake": status}, headers=NO_STORE)

    async def intake_sources(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Intake sources require owner access."}, status=403)
        snapshot = await asyncio.to_thread(_switches().snapshot)
        return web.json_response(
            {"ok": True, "sources": snapshot, "enabled_count": sum(1 for s in snapshot if s["enabled"])},
            headers=NO_STORE,
        )

    async def set_source_switch(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response(
                {"ok": False, "error": "Changing an intake source switch requires local owner access."},
                status=403,
            )
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        body = await request.json()
        if not isinstance(body, dict) or type(body.get("enabled")) is not bool:
            return web.json_response({"ok": False, "error": "enabled must be a boolean."}, status=400)
        source_id = request.match_info["source_id"]
        try:
            updated = await asyncio.to_thread(_switches().set_enabled, source_id, body["enabled"])
        except UnknownSource:
            return web.json_response({"ok": False, "error": "Unknown intake source."}, status=404)
        return web.json_response(
            {"ok": True, "source": {"source_id": updated["source_id"], "enabled": updated["enabled"]}},
            headers=NO_STORE,
        )

    async def intake_search(request: web.Request) -> web.Response:
        from jaeger_memory.intake.index import format_citations

        if not owner_local_only(request):
            return web.json_response(
                {"ok": False, "error": "Knowledge search is available to the local owner only."},
                status=403,
            )
        params: dict[str, Any] = dict(request.query)
        if request.method == "POST":
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            params.update(body)
        query = str(params.get("query") or params.get("q") or "").strip()
        if not query:
            return web.json_response({"ok": False, "error": "query required"}, status=400)
        try:
            limit = max(1, min(int(params.get("limit") or 10), MAX_LIMIT))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "limit must be an integer"}, status=400)
        hits = await asyncio.to_thread(
            _run_search,
            query,
            _as_list(params.get("sources")),
            _as_list(params.get("people")),
            params.get("since"),
            limit,
        )
        return web.json_response(
            {
                "ok": True,
                "query": query,
                "mode": state["mode"],
                "results": [hit.as_dict() if hasattr(hit, "as_dict") else dict(hit) for hit in hits],
                "citations": format_citations(hits),
            },
            headers=NO_STORE,
        )

    app.router.add_get("/v1/intake/status", intake_status)
    app.router.add_get("/v1/intake/sources", intake_sources)
    app.router.add_put("/v1/intake/sources/{source_id}", set_source_switch)
    app.router.add_get("/v1/intake/search", intake_search)
    app.router.add_post("/v1/intake/search", intake_search)


__all__ = ["MAX_LIMIT", "NO_STORE", "register_intake_routes"]

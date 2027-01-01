"""Modular aiohttp route registrations for model catalog, selection, routing, cookbook, roundtable, providers, and JEV."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .model_failure import provider_failure
from .routes_helpers import BOT_ROSTER_KEY, has_owner_access, is_owner_actor, owner_local_only, strict_json_object
from .runtime_modules.model_catalog_service import load_model_visibility, save_model_visibility

logger = logging.getLogger(__name__)


async def _select_model(
    request: web.Request,
    model_selector: Callable[[str], dict[str, Any]] | None,
    models_cache: dict[str, Any],
    *,
    routing_provider: Callable[[], dict[str, Any]] | None = None,
    state_dir: Path | None = None,
) -> web.Response:
    """Update the selected model and invalidate discovery only after a successful pin."""
    if not has_owner_access(request):
        return web.json_response({"ok": False, "error": "Model selection requires owner access."}, status=403)
    if model_selector is None:
        return web.json_response({"ok": False, "error": "model selection unavailable"}, status=501)
    body = await strict_json_object(request)
    if isinstance(body, web.Response):
        return body
    model_id = body["model"].strip() if isinstance(body.get("model"), str) else ""
    if not model_id:
        return web.json_response({"ok": False, "error": "model is required"}, status=400)
    before_routing = dict(((await asyncio.to_thread(routing_provider)) or {}).get("routing") or {}) if routing_provider is not None else {}
    try:
        res = await asyncio.to_thread(model_selector, model_id)
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        return web.json_response(provider_failure(exc), status=422)
    models_cache["info"] = None
    models_cache["ts"] = 0.0
    after_routing = dict(((await asyncio.to_thread(routing_provider)) or {}).get("routing") or {}) if routing_provider is not None else {"primary": model_id}
    from .runtime_modules.settings_history_store import record_ui_settings_revision

    await asyncio.to_thread(
        record_ui_settings_revision,
        state_dir,
        actor="ui_rest",
        reason=f"Selected model {model_id} via /v1/models/select",
        changed_keys=["model"],
        before={"routing": before_routing},
        after={"routing": after_routing},
    )
    return web.json_response({"ok": True, **res})


def _openai_model_entries(info: dict[str, Any]) -> list[dict[str, Any]]:
    """OpenAI-style `data` rows: the `jaeger` alias first, then `jaeger/<catalog id>` once per id."""
    active = str(info.get("active") or "")
    entries: list[dict[str, Any]] = [{"id": "jaeger", "object": "model", "owned_by": "jaeger", "default": True}]
    seen_ids = {"jaeger"}
    for m in list(info.get("models") or []):
        mid = str(m.get("id") or "").strip() if isinstance(m, dict) else ""
        if mid and mid not in seen_ids:
            seen_ids.add(mid)
            entries.append({
                "id": f"jaeger/{mid}",
                "object": "model",
                "owned_by": str(m.get("provider") or "local"),
                "default": mid == active,
            })
    return entries


def _hydrate_catalog_models(
    raw_models: list[Any],
    saved_options: dict[str, dict[str, Any]],
) -> list[Any]:
    """Attach display labels and persisted per-model options to catalog rows."""
    out: list[Any] = []
    for m in raw_models:
        if not isinstance(m, dict):
            out.append(m)
            continue
        mid = str(m.get("id") or "")
        prov = str(m.get("provider") or "")
        opts = saved_options.get(mid) or (saved_options.get(f"{prov}:{mid}") if prov else None)
        entry = {**m, "label": m.get("name") or mid} if not m.get("label") else dict(m)
        if isinstance(opts, dict) and opts:
            entry["options"] = {**(entry.get("options") if isinstance(entry.get("options"), dict) else {}), **opts}
        from .room_connections import connection_info

        entry["connection_info"] = connection_info(mid)
        out.append(entry)
    return out


def _make_models_cache_loader(
    app: web.Application,
    models_provider: Callable[[], dict[str, Any]] | None,
    *,
    prewarm_catalog: bool = True,
) -> tuple[dict[str, Any], Callable[..., Any]]:
    """Create a single-flight, stale-while-revalidate model catalog loader with startup pre-warm."""
    models_cache: dict[str, Any] = {"ts": 0.0, "info": None, "task": None}
    fresh_ttl_s = 30.0
    stale_ttl_s = 300.0

    async def _refresh() -> dict[str, Any]:
        info = await asyncio.to_thread(models_provider) if models_provider is not None else {"active": "", "models": []}
        models_cache["ts"] = time.monotonic()
        models_cache["info"] = info
        return info

    async def _load(force_refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        age = now - float(models_cache.get("ts") or 0.0)
        cached = models_cache.get("info")
        if not force_refresh and cached is not None:
            if age < fresh_ttl_s:
                return cached
            if age < stale_ttl_s:
                existing = models_cache.get("task")
                if existing is None or existing.done():
                    models_cache["task"] = asyncio.create_task(_refresh())
                return cached
        existing = models_cache.get("task")
        if existing is None or existing.done():
            existing = asyncio.create_task(_refresh())
            models_cache["task"] = existing
        return await existing

    if models_provider is not None and prewarm_catalog and not (
        os.environ.get("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS") == "1"
        or os.environ.get("JAEGER_DISABLE_INTEGRATIONS") == "1"
    ):
        async def _prewarm(_app: web.Application) -> None:
            if models_cache.get("info") is None and models_cache.get("task") is None:
                models_cache["task"] = asyncio.create_task(_refresh())

        async def _cleanup(_app: web.Application) -> None:
            task = models_cache.get("task")
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    logger.debug("Model catalog warmup task cancelled during shutdown")
                except RuntimeError:
                    logger.debug("Model catalog warmup task stopped during shutdown", exc_info=True)

        app.on_startup.append(_prewarm)
        app.on_cleanup.append(_cleanup)

    return models_cache, _load


CATALOG_KEY = web.AppKey("chat_model_catalog", object)


async def validate_chat_selection(request: web.Request, body: dict[str, Any]) -> web.Response | None:
    """Validate the exact provider, model and optional effort before a scoped write."""
    if body.get("scope") != "chat" and "effort" not in body:
        return None  # Legacy global and manually configured clients.
    sid = body.get("session_id")
    if not isinstance(sid, str) or not sid.strip():
        return web.json_response({"ok": False, "error": "A chat is required."}, status=400)
    load = request.app.get(CATALOG_KEY)
    if load is None:
        return web.json_response({"ok": False, "error": "Catalog unavailable."}, status=503)
    catalog = await load()
    for item in catalog.get("models", []):
        if item.get("id") != body.get("model") or item.get("provider") != body.get("provider"):
            continue
        if not item.get("chat_capable") or not item.get("available", True):
            continue
        if "effort" in body and body["effort"] not in (item.get("capabilities") or {}).get("reasoning_efforts", []):
            return web.json_response({"ok": False, "error": "Unsupported reasoning effort."}, status=422)
        return None
    return web.json_response({"ok": False, "error": "Refresh and choose an available chat model."}, status=422)


async def _decorate_session_routing(
    payload: dict[str, Any],
    *,
    store: Any,
    session_id: str,
    roster: Any = None,
) -> dict[str, Any]:
    """Attach per-session model override & `session_selection: True` without mutating global defaults."""
    routing = dict(payload.get("routing") or {})
    global_primary = str(routing.get("primary") or payload.get("active") or "").strip()
    if global_primary:
        routing.setdefault("global_primary", global_primary)
    if store is not None and hasattr(store, "update_session_preferences") and hasattr(store, "get_session"):
        routing["session_selection"] = True
        sess_model = ""
        if session_id:
            sess = await asyncio.to_thread(store.get_session, session_id)
            meta = (sess or {}).get("metadata") or {}
            sess_model = str(meta.get("model") or "").strip()
            if sess_model and meta.get("worker_pair"):
                routing["worker_pair"] = meta["worker_pair"]
            if sess_model and meta.get("model_effort"):
                routing["session_effort"] = meta["model_effort"]
            if roster and meta.get("kind") == "bot_dm" and meta.get("bot_id"):
                bot = await asyncio.to_thread(roster.get, meta["bot_id"])
                if bot and bot.enabled and bot.model_override:
                    routing["agent_model"] = bot.model_override
                    payload["active"] = bot.model_override
        routing["session_model"] = sess_model
        if sess_model:
            payload["active"] = sess_model
    payload["routing"] = routing
    return payload


def register_models_routes(
    app: web.Application,
    *,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    model_selector: Callable[[str], dict[str, Any]] | None = None,
    cookbook_provider: Callable[..., dict[str, Any]] | None = None,
    roundtable_runner: Callable[..., dict[str, Any]] | None = None,
    model_telemetry_provider: Callable[..., dict[str, Any]] | None = None,
    model_risk_provider: Callable[..., dict[str, Any]] | None = None,
    model_eval_runner: Callable[..., dict[str, Any]] | None = None,
    model_providers_getter: Callable[[], dict[str, Any]] | None = None,
    model_provider_updater: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    model_puller: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model_jev_tester: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model_jev_status: Callable[[], dict[str, Any]] | None = None,
    model_jev_installer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model_jev_upstream: Callable[[], dict[str, Any]] | None = None,
    prewarm_catalog: bool = True,
    routing_provider: Callable[[], dict[str, Any]] | None = None,
    routing_updater: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    routing_checker: Callable[..., dict[str, Any]] | None = None,
    state_dir: Path | None = None,
    store: Any = None,
) -> None:
    """Register `/v1/models*` routes cleanly on the Gateway app."""
    models_cache, _models_info = _make_models_cache_loader(app, models_provider, prewarm_catalog=prewarm_catalog)

    app[CATALOG_KEY] = _models_info

    async def list_models(request: web.Request) -> web.Response:
        force_refresh = request.query.get("refresh") in ("1", "true", "yes")
        include_hidden = request.query.get("include_hidden") in ("1", "true", "yes")
        info = await _models_info(force_refresh)
        raw_models = list((info.get("all_models") if include_hidden and "all_models" in info else info.get("models")) or [])
        public_info = {k: v for k, v in info.items() if k != "all_models"}
        openai_data = _openai_model_entries({**public_info, "models": raw_models})
        from .routes_nexus_v1 import load_model_options_map
        saved_options = await asyncio.to_thread(load_model_options_map, state_dir)
        catalog_models = _hydrate_catalog_models(raw_models, saved_options)
        return web.json_response({"ok": True, "object": "list", "data": openai_data, "default": "jaeger", "candidate_check": routing_checker is not None, **public_info, "models": catalog_models})

    async def retrieve_model(request: web.Request) -> web.Response:
        """OpenAI-compatible `GET /v1/models/{model}` for the ids listed in `/v1/models` `data`."""
        model_id = request.match_info["model_id"]
        for entry in _openai_model_entries(await _models_info()):
            if entry["id"] == model_id:
                return web.json_response(entry)
        return web.json_response(
            {"error": {"message": f"The model '{model_id}' does not exist", "type": "invalid_request_error",
                       "param": "model", "code": "model_not_found"}},
            status=404,
        )

    async def select_model(request: web.Request) -> web.Response:
        return await _select_model(
            request,
            model_selector,
            models_cache,
            routing_provider=routing_provider,
            state_dir=state_dir,
        )

    async def get_model_cookbook(request: web.Request) -> web.Response:
        if cookbook_provider is None:
            return web.json_response({"ok": False, "error": "model cookbook unavailable"}, status=501)
        modality = (request.query.get("modality") or "all").strip().lower()
        ram_raw = (request.query.get("ram_gb") or "").strip()
        host_ram: float | None = None
        if ram_raw:
            try:
                host_ram = float(ram_raw)
            except ValueError:
                return web.json_response({"ok": False, "error": "invalid ram_gb"}, status=400)
        include_unfit = (request.query.get("include_unfit") or "true").strip().lower() not in ("0", "false", "no")
        try:
            payload = await asyncio.to_thread(cookbook_provider, modality=modality, host_ram_gb=host_ram, include_unfit=include_unfit)
            return web.json_response(payload)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def run_model_roundtable(request: web.Request) -> web.Response:
        if roundtable_runner is None:
            return web.json_response({"ok": False, "error": "roundtable unavailable"}, status=501)
        body = await request.json()
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return web.json_response({"ok": False, "error": "prompt is required"}, status=400)
        models = body.get("models") if isinstance(body.get("models"), list) else []
        try:
            res = await asyncio.to_thread(
                roundtable_runner,
                prompt=prompt,
                models=[str(m) for m in models],
                blind=bool(body.get("blind", False)),
                critique_round=bool(body.get("critique_round", False)),
                consensus=bool(body.get("consensus", True)),
            )
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_model_telemetry(request: web.Request) -> web.Response:
        if model_telemetry_provider is None:
            return web.json_response({"ok": False, "error": "model telemetry unavailable"}, status=501)
        try:
            window_days = float(request.query.get("window_days") or "7")
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid window_days"}, status=400)
        include_live = (request.query.get("live") or "true").strip().lower() not in ("0", "false", "no")
        include_or = (request.query.get("openrouter_catalog") or "false").strip().lower() in ("1", "true", "yes")
        return web.json_response(await asyncio.to_thread(
            model_telemetry_provider, window_days=window_days, include_live_providers=include_live, include_openrouter_catalog=include_or,
        ))

    async def get_model_risk_cards(request: web.Request) -> web.Response:
        if model_risk_provider is None:
            return web.json_response({"ok": False, "error": "model risk cards unavailable"}, status=501)
        mid = (request.query.get("model") or "").strip() or None
        return web.json_response(await asyncio.to_thread(model_risk_provider, model_id=mid))

    async def run_model_eval(request: web.Request) -> web.Response:
        if model_eval_runner is None:
            return web.json_response({"ok": False, "error": "model eval suite unavailable"}, status=501)
        body = await request.json()
        models = body.get("models") if isinstance(body.get("models"), list) else []
        try:
            return web.json_response(await asyncio.to_thread(model_eval_runner, models=[str(m) for m in models]))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_model_providers(_request: web.Request) -> web.Response:
        if model_providers_getter is None:
            return web.json_response({"ok": True, "providers": [], "cloud_catalog": []})
        return web.json_response(await asyncio.to_thread(model_providers_getter))

    async def put_model_provider(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Provider setup requires owner access."}, status=403)
        if model_provider_updater is None:
            return web.json_response({"ok": False, "error": "provider setup unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(model_provider_updater, request.match_info["provider_id"], body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def post_model_pull(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Model pull requires owner access."}, status=403)
        if model_puller is None:
            return web.json_response({"ok": False, "error": "model pull unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(model_puller, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def get_model_routing(request: web.Request) -> web.Response:
        if routing_provider is None:
            return web.json_response({"ok": True, "active": "", "routing": {}})
        payload = dict(await asyncio.to_thread(routing_provider))
        sid = (request.query.get("session_id") or "").strip()
        payload = await _decorate_session_routing(payload, store=store, session_id=sid, roster=request.app.get(BOT_ROSTER_KEY))
        return web.json_response({"ok": True, **payload})

    async def put_model_routing(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Model routing requires owner access."}, status=403)
        if routing_updater is None:
            return web.json_response({"ok": False, "error": "model routing unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if "reasoning_effort" in body:
            from jaeger_models import normalize_reasoning_effort

            norm_effort = normalize_reasoning_effort(body["reasoning_effort"], default=None)
            if norm_effort is None:
                return web.json_response({"ok": False, "error": "Unsupported thinking effort"}, status=400)
            body = {**body, "reasoning_effort": norm_effort}
        if "routing_mode" in body and str(body["routing_mode"]).strip().lower() not in ("primary_fallback", "jev"):
            return web.json_response({"ok": False, "error": "Unsupported routing_mode"}, status=400)
        try:
            before_routing = (
                dict(((await asyncio.to_thread(routing_provider)) or {}).get("routing") or {})
                if routing_provider is not None
                else {}
            )
            updated = await asyncio.to_thread(routing_updater, body)
            after_routing = (
                dict((updated or {}).get("routing") or ((await asyncio.to_thread(routing_provider)) or {}).get("routing") or {})
                if routing_provider is not None
                else dict((updated or {}).get("routing") or {})
            )
            from .runtime_modules.settings_history_store import record_ui_settings_revision

            await asyncio.to_thread(
                record_ui_settings_revision,
                state_dir,
                actor="ui_rest",
                reason="Updated model routing via /v1/models/routing",
                changed_keys=[str(k) for k in body.keys()],
                before={"routing": before_routing},
                after={"routing": after_routing},
            )
            return web.json_response({"ok": True, **updated})
        except (ImportError, OSError, RuntimeError) as exc:
            return web.json_response(provider_failure(exc), status=422)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    app.router.add_get("/v1/models", list_models)
    app.router.add_post("/v1/models/select", select_model)
    register_model_visibility_routes(app, state_dir=state_dir, models_cache=models_cache)
    app.router.add_get("/v1/models/cookbook", get_model_cookbook)
    app.router.add_post("/v1/models/roundtable", run_model_roundtable)
    app.router.add_get("/v1/models/telemetry", get_model_telemetry)
    app.router.add_get("/v1/models/risk-cards", get_model_risk_cards)
    app.router.add_post("/v1/models/eval", run_model_eval)
    app.router.add_get("/v1/models/providers", get_model_providers)
    app.router.add_put("/v1/models/providers/{provider_id}", put_model_provider)
    app.router.add_post("/v1/models/pull", post_model_pull)
    _register_model_jev_routes(
        app,
        model_jev_tester=model_jev_tester,
        model_jev_status=model_jev_status,
        model_jev_installer=model_jev_installer,
        model_jev_upstream=model_jev_upstream,
    )
    app.router.add_get("/v1/models/routing", get_model_routing)
    app.router.add_put("/v1/models/routing", put_model_routing)
    register_model_readiness_route(app, routing_checker, models_provider)
    # Registered last and limited to `jaeger` / `jaeger/...` ids so it never shadows the static /v1/models/* routes.
    app.router.add_get(r"/v1/models/{model_id:jaeger(?:/.+)?}", retrieve_model)


def _register_model_jev_routes(
    app: web.Application,
    *,
    model_jev_tester: Callable[[dict[str, Any]], dict[str, Any]] | None,
    model_jev_status: Callable[[], dict[str, Any]] | None,
    model_jev_installer: Callable[[dict[str, Any]], dict[str, Any]] | None,
    model_jev_upstream: Callable[[], dict[str, Any]] | None,
) -> None:
    async def post_model_decide(request: web.Request) -> web.Response:
        if model_jev_tester is None:
            return web.json_response({"ok": False, "error": "JEV router tester unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(model_jev_tester, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except (OSError, RuntimeError, TypeError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def get_model_jev_status(_request: web.Request) -> web.Response:
        if model_jev_status is None:
            return web.json_response({"ok": False, "error": "JEV engine status unavailable"}, status=501)
        try:
            return web.json_response(await asyncio.to_thread(model_jev_status))
        except (OSError, RuntimeError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def post_model_jev_install(request: web.Request) -> web.Response:
        if model_jev_installer is None:
            return web.json_response({"ok": False, "error": "JEV engine installer unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(model_jev_installer, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except (OSError, RuntimeError, TypeError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def get_model_jev_upstream(_request: web.Request) -> web.Response:
        if model_jev_upstream is None:
            return web.json_response({"ok": False, "error": "Upstream release check unavailable"}, status=501)
        try:
            return web.json_response(await asyncio.to_thread(model_jev_upstream))
        except (OSError, RuntimeError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    app.router.add_post("/v1/models/decide", post_model_decide)
    app.router.add_get("/v1/models/jev/status", get_model_jev_status)
    app.router.add_post("/v1/models/jev/install", post_model_jev_install)
    app.router.add_get("/v1/models/jev/upstream", get_model_jev_upstream)


def register_model_visibility_routes(
    app: web.Application,
    *,
    state_dir: Path | None,
    models_cache: dict[str, Any],
) -> None:
    async def get_model_visibility(_request: web.Request) -> web.Response:
        vis = await asyncio.to_thread(load_model_visibility, state_dir)
        return web.json_response({"ok": True, "visibility": vis})

    async def put_model_visibility(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Model visibility requires owner access."}, status=403)
        if state_dir is None:
            return web.json_response({"ok": False, "error": "model visibility unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            vis = await asyncio.to_thread(save_model_visibility, state_dir, body)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        models_cache["info"] = None
        models_cache["ts"] = 0.0
        return web.json_response({"ok": True, "visibility": vis})

    app.router.add_get("/v1/models/visibility", get_model_visibility)
    app.router.add_put("/v1/models/visibility", put_model_visibility)


def register_model_readiness_route(
    app: web.Application,
    checker: Callable[..., dict[str, Any]] | None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
) -> None:
    readiness_lock = asyncio.Lock()

    async def check(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "The model route check requires the local owner."}, status=403)
        if checker is None:
            return web.json_response({"ok": False, "error": "Model route check unavailable."}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        live = body.get("live", False)
        if not isinstance(live, bool):
            return web.json_response({"ok": False, "error": "live must be a boolean."}, status=400)
        if readiness_lock.locked():
            return web.json_response({"ok": False, "error": "A model route check is already running."}, status=409)
        async with readiness_lock:
            if "candidate" in body:
                candidate = body["candidate"]
                if not isinstance(candidate, str) or not candidate.strip() or models_provider is None:
                    return web.json_response({"ok": False, "error": "Choose a model from the catalog."}, status=400)
                catalog = await asyncio.to_thread(models_provider)
                if not any(
                    row.get("id") == candidate and row.get("chat_capable") and row.get("available", True)
                    for row in catalog.get("models", [])
                ):
                    return web.json_response({"ok": False, "error": "Refresh the list and choose an available chat model."}, status=400)
                return web.json_response(await asyncio.to_thread(checker, live=live, candidate=candidate))
            return web.json_response(await asyncio.to_thread(checker, live=live))

    app.router.add_post("/v1/models/routing/check", check)


__all__ = ["register_models_routes"]

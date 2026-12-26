"""Hermes-compatible /api/model/* endpoints backed by Jaeger's model catalog and state."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from aiohttp import web

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object
from .phone_catalog import picker

_AUX_TASK_SLOTS = (
    "vision",
    "web_extract",
    "compression",
    "session_search",
    "skills_hub",
    "approval",
    "mcp",
    "flush_memories",
    "title",
)

_DEFAULT_MOA_PRESET = {
    "reference_models": [],
    "aggregator": {"provider": "", "model": ""},
    "reference_temperature": 0.6,
    "aggregator_temperature": 0.4,
    "reference_timeout": 120,
    "degraded_reference_policy": "continue",
    "fanout": 1,
    "enabled": False,
}


def _profile_key(request: web.Request, body: dict[str, Any] | None = None) -> str:
    raw = (body or {}).get("profile") if isinstance(body, dict) else None
    if not raw:
        raw = request.query.get("profile")
    val = str(raw or "default").strip()
    return val or "default"


def _is_local_endpoint(base_url: str, provider: str) -> bool:
    slug = (provider or "").strip().lower()
    if slug in {"omlx", "gguf", "ollama", "lmstudio", "local"}:
        return True
    url = (base_url or "").strip().lower()
    return url.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))


def _split_model_id(raw_id: str) -> tuple[str, str]:
    text = str(raw_id or "").strip()
    if not text:
        return "", ""
    if ":" in text:
        provider, model = text.split(":", 1)
        return provider.strip(), model.strip()
    return "", text


def _normalize_moa(raw: dict[str, Any] | None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    raw_presets = src.get("presets") if isinstance(src.get("presets"), dict) else {}
    presets: dict[str, dict[str, Any]] = {}
    for name, item in raw_presets.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(item, dict):
            continue
        merged = dict(_DEFAULT_MOA_PRESET)
        merged.update({k: v for k, v in item.items() if k in _DEFAULT_MOA_PRESET})
        presets[name.strip()] = merged
    if not presets:
        flat = dict(_DEFAULT_MOA_PRESET)
        flat.update({k: v for k, v in src.items() if k in _DEFAULT_MOA_PRESET})
        presets["default"] = flat
    default_preset = str(src.get("default_preset") or "").strip()
    if default_preset not in presets:
        default_preset = next(iter(presets))
    active_preset = str(src.get("active_preset") or "").strip()
    if active_preset not in presets:
        active_preset = default_preset
    active = presets[active_preset]
    return {
        "default_preset": default_preset,
        "active_preset": active_preset,
        "presets": presets,
        **active,
    }


def _validate_moa_payload(payload: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not isinstance(payload, dict):
        return ["Payload must be a JSON object"]
    presets = payload.get("presets")
    if presets is not None:
        if not isinstance(presets, dict) or not presets:
            problems.append("presets must be a non-empty object")
        else:
            for name, preset in presets.items():
                if not isinstance(name, str) or not name.strip():
                    problems.append("preset name must be non-empty")
                    continue
                if not isinstance(preset, dict):
                    problems.append(f"preset '{name}' must be an object")
                    continue
                refs = preset.get("reference_models")
                if refs is not None and not isinstance(refs, list):
                    problems.append(f"preset '{name}'.reference_models must be a list")
                agg = preset.get("aggregator")
                if agg is not None and not isinstance(agg, dict):
                    problems.append(f"preset '{name}'.aggregator must be an object")
    else:
        refs = payload.get("reference_models")
        if refs is not None and not isinstance(refs, list):
            problems.append("reference_models must be a list")
        agg = payload.get("aggregator")
        if agg is not None and not isinstance(agg, dict):
            problems.append("aggregator must be an object")
    return problems


def register_phone_model_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    model_selector: Callable[[str], Any] | None = None,
) -> None:
    """Register the 7 Hermes-compatible /api/model/* routes on *app*."""

    async def _inventory() -> dict[str, Any]:
        if models_provider is None:
            return {}
        data = await asyncio.to_thread(models_provider)
        return data if isinstance(data, dict) else {}

    def _current_main(data: dict[str, Any], profile: str) -> tuple[str, str, str, int]:
        assignments = state.get_section("model_assignments")
        prof = assignments.get(profile) if isinstance(assignments.get(profile), dict) else {}
        main = prof.get("main") if isinstance(prof.get("main"), dict) else {}
        provider = str(main.get("provider") or "").strip()
        model = str(main.get("model") or "").strip()
        base_url = str(main.get("base_url") or "").strip()
        ctx_override = int(main.get("context_length") or 0) if str(main.get("context_length") or "").isdigit() else 0
        selected = str(data.get("selected_model") or data.get("active_model") or data.get("active") or data.get("model") or "").strip()
        if profile in ("default", "jaeger", "") and selected:
            sp, sm = _split_model_id(selected)
            if sm:
                return sp or provider, sm, base_url, ctx_override
        if model:
            return provider, model, base_url, ctx_override
        p, m = _split_model_id(selected)
        if not m:
            for item in data.get("models") or ():
                if isinstance(item, dict) and item.get("chat_capable") is True:
                    p, m = _split_model_id(str(item.get("id") or ""))
                    if m:
                        break
        return p, m, base_url, ctx_override

    async def get_model_info(request: web.Request) -> web.Response:
        await require_auth(request)
        profile = _profile_key(request)
        data = await _inventory()
        provider, model, _base_url, config_ctx = _current_main(data, profile)
        auto_ctx = 0
        caps: dict[str, Any] = {}
        full_id = f"{provider}:{model}" if provider and model else model
        for item in data.get("models") or ():
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "")
            if mid in (full_id, model):
                ctx = item.get("context_length") or item.get("context_window") or 0
                if isinstance(ctx, int) and ctx > 0:
                    auto_ctx = ctx
                if isinstance(item.get("capabilities"), dict):
                    caps = dict(item["capabilities"])
                break
        return no_store_json({
            "model": model,
            "provider": provider,
            "auto_context_length": auto_ctx,
            "config_context_length": config_ctx,
            "effective_context_length": config_ctx or auto_ctx,
            "capabilities": caps,
        })

    async def get_model_options(request: web.Request) -> web.Response:
        await require_auth(request)
        profile = _profile_key(request)
        include_unconfigured = (request.query.get("include_unconfigured") or "").strip().lower() in ("1", "true", "yes")
        data = await _inventory()
        provider, model, _base_url, _ctx = _current_main(data, profile)
        selected = f"{provider}:{model}" if provider and model else model
        payload = picker(data, selected, include_unconfigured=include_unconfigured)
        if provider and model and not payload.get("provider"):
            payload["provider"] = provider
            payload["model"] = model
        return no_store_json(payload)

    async def get_recommended_default(request: web.Request) -> web.Response:
        await require_auth(request)
        slug = str(request.query.get("provider") or "").strip().lower()
        data = await _inventory()
        pick = picker(data, "")
        for row in pick.get("providers") or ():
            if str(row.get("slug") or "").lower() == slug:
                models = [str(m) for m in (row.get("models") or ())]
                return no_store_json({"provider": slug, "model": models[0] if models else "", "free_tier": None})
        return no_store_json({"provider": slug, "model": "", "free_tier": None})

    async def get_auxiliary_models(request: web.Request) -> web.Response:
        await require_auth(request)
        profile = _profile_key(request)
        data = await _inventory()
        provider, model, _base_url, _ctx = _current_main(data, profile)
        assignments = state.get_section("model_assignments")
        prof = assignments.get(profile) if isinstance(assignments.get(profile), dict) else {}
        aux_cfg = prof.get("auxiliary") if isinstance(prof.get("auxiliary"), dict) else {}
        tasks = []
        for slot in _AUX_TASK_SLOTS:
            slot_cfg = aux_cfg.get(slot) if isinstance(aux_cfg.get(slot), dict) else {}
            s_provider = str(slot_cfg.get("provider") or "auto")
            s_base = str(slot_cfg.get("base_url") or "")
            tasks.append({
                "task": slot,
                "provider": s_provider,
                "model": str(slot_cfg.get("model") or ""),
                "base_url": s_base,
                "reasoning_effort": slot_cfg.get("reasoning_effort") or None,
                "local_endpoint": _is_local_endpoint(s_base, s_provider),
            })
        return no_store_json({"tasks": tasks, "main": {"provider": provider, "model": model}})

    async def get_moa_models(request: web.Request) -> web.Response:
        await require_auth(request)
        profile = _profile_key(request)
        moa_all = state.get_section("moa")
        return no_store_json(_normalize_moa(moa_all.get(profile)))

    async def put_moa_models(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        profile = _profile_key(request, body)
        problems = _validate_moa_payload(body)
        if problems:
            return json_error(422, "Invalid MoA config: " + "; ".join(problems))
        normalized = _normalize_moa(body)

        def _update(sec: dict[str, Any]) -> dict[str, Any]:
            sec[profile] = normalized
            return sec

        state.update_section("moa", _update)
        return no_store_json({"ok": True, **normalized})

    async def post_model_set(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        profile = _profile_key(request, body)
        scope = str(body.get("scope") or "main").strip().lower()
        if scope not in {"main", "auxiliary"}:
            return json_error(400, "scope must be 'main' or 'auxiliary'")
        provider = str(body.get("provider") or "").strip()
        model = str(body.get("model") or "").strip()
        task = str(body.get("task") or "").strip()
        base_url = str(body.get("base_url") or "").strip()
        reasoning_effort = body.get("reasoning_effort")
        if scope == "auxiliary" and not task:
            return json_error(400, "task is required when scope is 'auxiliary'")
        if scope == "main" and not model:
            return json_error(400, "model is required when scope is 'main'")
        if scope == "main" and model_selector is not None:
            route_id = f"{provider}:{model}" if provider and ":" not in model else model
            try:
                await asyncio.to_thread(model_selector, route_id)
            except (ValueError, RuntimeError) as exc:
                return json_error(400, f"Model selection rejected: {exc}")

        def _update(sec: dict[str, Any]) -> dict[str, Any]:
            prof = sec.setdefault(profile, {})
            if not isinstance(prof, dict):
                prof = {}
                sec[profile] = prof
            if scope == "main":
                entry = {
                    "provider": provider,
                    "model": model,
                    "base_url": base_url,
                }
                if reasoning_effort is not None:
                    entry["reasoning_effort"] = str(reasoning_effort)
                prof["main"] = entry
            else:
                aux = prof.setdefault("auxiliary", {})
                if not isinstance(aux, dict):
                    aux = {}
                    prof["auxiliary"] = aux
                if model == "__reset__" or (not model and provider in ("", "auto")):
                    aux.pop(task, None)
                else:
                    aux[task] = {
                        "provider": provider or "auto",
                        "model": model,
                        "base_url": base_url,
                        "reasoning_effort": str(reasoning_effort) if reasoning_effort else None,
                    }
            return sec

        state.update_section("model_assignments", _update)
        return no_store_json({
            "ok": True,
            "scope": scope,
            "provider": provider,
            "model": model,
            "task": task or None,
            "profile": profile,
        })

    app.router.add_get("/api/model/info", get_model_info)
    app.router.add_get("/api/model/options", get_model_options)
    app.router.add_get("/api/model/recommended-default", get_recommended_default)
    app.router.add_get("/api/model/auxiliary", get_auxiliary_models)
    app.router.add_get("/api/model/moa", get_moa_models)
    app.router.add_put("/api/model/moa", put_moa_models)
    app.router.add_post("/api/model/set", post_model_set)

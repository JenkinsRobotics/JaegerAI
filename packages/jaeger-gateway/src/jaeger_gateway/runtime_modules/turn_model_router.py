"""Per-turn model routing, JEV decider resolution, resource governance, and telemetry."""

from __future__ import annotations

from .turn_model_router_providers import (discover_omlx_models_for_runtime, get_provider_health_monitor, get_provider_usage_registry, get_task_model_router, resolve_task_route)  # noqa: F401
import logging

from datetime import datetime
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Mapping

from .turn_chat_model_selection import selection_is_exact as selection_is_exact
from .worker_policy import BackgroundRoute as BackgroundRoute
from .turn_telemetry_warmup import (
    efficiency_report,
    install_jev_engine,
    jev_engine_status,
    record_turn_telemetry,
    warm_primary_model,
)

from jaeger_models import (
    BUILTIN_JEV_DECIDER_ID,
    CLI_SUBSCRIPTION_PREFIXES,
    DecisionRouter,
    HybridRoutingConfig,
    JevRoutedModel,
    OllamaModel,
    OllamaScorer,
    PreflightGuardedModel,
    StickyFallbackModel,
    build_default_model,
    check_upstream_jev_release,
    discover_jev_gguf,
    evaluate_route_governance,
    get_cached_llamacpp_scorer,
    infer_capability_tier,
    is_cloud_model_id,
    normalize_capability_tier,
    normalize_reasoning_effort,
    resolve_capability_tier,
    llamacpp_available,
    subscription_bucket_fallbacks,
)


def _cloud_first_fallback_ids(rt: Any, primary_id: str, cfg: Any, *, local_ids: tuple[str, ...] = ()) -> list[str]:
    """Failover legs for a cloud route: configured cloud routes, then other subscription buckets, then local."""
    from jaeger_models.fallback_chain import cloud_first_fallback_ids

    primary_is_metered = is_metered_api_model_id(primary_id)
    configured = [
        mid
        for mid in (
            str(getattr(cfg, key, "") or "").strip()
            for key in ("research_model", "coding_model", "background", "jev_cloud_model", "fallback")
        )
        if mid and (primary_is_metered or not is_metered_api_model_id(mid))
    ]
    buckets: list[str] = []
    allow_sub_failover = True
    manager = getattr(getattr(rt, "plan_access", None), "manager", None)
    if manager is not None:
        try:
            allow_sub_failover = bool(manager.get_policy().get("allow_subscription_failover", True))
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            allow_sub_failover = True
    if allow_sub_failover:
        try:
            buckets = list(subscription_bucket_fallbacks(primary_id))
        except Exception:  # noqa: BLE001
            logger.debug("Could not discover subscription fallback buckets", exc_info=True)
        xai = getattr(rt, "xai_access", None)
        if xai is not None and not primary_id.startswith(("xai-oauth:", "grok:")):
            try:
                if xai.connected():
                    xai_models = xai.list_models()
                    if xai_models:
                        buckets.insert(0, str(xai_models[0]["id"]))
            except Exception:  # noqa: BLE001
                logger.debug("Could not read xAI models for fallback", exc_info=True)
    return cloud_first_fallback_ids(
        primary_id,
        configured_ids=configured,
        bucket_ids=buckets,
        local_ids=local_ids,
        is_cloud=is_cloud_model_id,
    )


def base_model(rt: Any) -> Any:
    return getattr(rt.model, "active_model", rt.model)


def resolve_model_reasoning_effort(
    rt: Any,
    model_id: str,
    *,
    default_effort: str | None = None,
) -> str:
    """Resolve effective reasoning_effort for *model_id*.

    Checks per-model ``effort`` in ``<state_dir>/model_options.json`` first
    (matching exact *model_id* or its base slug), before falling back to
    *default_effort* or global ``model_routing.json["reasoning_effort"]``.
    """
    mid = str(model_id or "").strip()
    state_dir = getattr(rt, "state_dir", None)
    if mid and state_dir is not None:
        opts_path = Path(state_dir) / "model_options.json"
        if opts_path.is_file():
            try:
                raw_data = json.loads(opts_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                logger.debug("Unable to read model_options.json for %s", mid, exc_info=True)
                raw_data = None
            if isinstance(raw_data, dict):
                base_slug = mid.split(":", 1)[1].strip() if ":" in mid else mid
                candidate = raw_data.get(mid)
                if not isinstance(candidate, Mapping) and base_slug != mid:
                    candidate = raw_data.get(base_slug)
                if not isinstance(candidate, Mapping):
                    for key, val in raw_data.items():
                        if not isinstance(key, str) or not isinstance(val, Mapping):
                            continue
                        key_slug = key.split(":", 1)[1].strip() if ":" in key else key.strip()
                        if key_slug == base_slug:
                            candidate = val
                            break
                if isinstance(candidate, Mapping) and "effort" in candidate:
                    norm = normalize_reasoning_effort(candidate.get("effort"), default=None)
                    if norm is not None:
                        return norm
    if default_effort is not None:
        norm_default = normalize_reasoning_effort(default_effort, default=None)
        if norm_default is not None:
            return norm_default
    routing_store = getattr(rt, "routing", None)
    if routing_store is not None and hasattr(routing_store, "load"):
        try:
            cfg = routing_store.load()
            norm_cfg = normalize_reasoning_effort(getattr(cfg, "reasoning_effort", None), default=None)
            if norm_cfg is not None:
                return norm_cfg
        except Exception:  # noqa: BLE001
            logger.debug("Could not read fallback reasoning_effort from routing store", exc_info=True)
    return "medium"


def _apply_model_reasoning_effort(rt: Any, model: Any, model_id: str, cfg: HybridRoutingConfig) -> str:
    eff = resolve_model_reasoning_effort(rt, model_id, default_effort=getattr(cfg, "reasoning_effort", None))
    if isinstance(model, OllamaModel) or hasattr(model, "reasoning_effort"):
        try:
            model.reasoning_effort = eff
        except (AttributeError, TypeError):
            logger.debug("Could not set reasoning_effort on model %s", model_id, exc_info=True)
    return eff


def evaluate_resource_route(
    rt: Any, ctx: Mapping[str, Any], *, settings: HybridRoutingConfig | None = None,
) -> dict[str, Any]:
    """Closed-loop Resource + Provider + Time Governor backing JEV local/cloud decisions."""
    cfg = settings if settings is not None else rt.routing.load()
    snap = (rt.sysmon.snapshot_payload(fresh=False) or {}).get("current") or {}
    ram_pct = float(snap.get("ram_used_pct") or 50.0)
    pressure = str(snap.get("pressure_level") or "nominal")
    cloud_id = str(ctx.get("cloud_model_id") or cfg.jev_cloud_model or cfg.primary or "")
    spend_24h = rt.model_ledger.spend_in_window(window_s=86400.0)
    health = rt.model_ledger.recent_health(model_id=cloud_id or None, window_s=900.0)
    return evaluate_route_governance(
        decision_target=str(ctx.get("target") or "local"),
        sensitive=bool(ctx.get("sensitive", False)),
        local_only_when_sensitive=bool(ctx.get("local_only_when_sensitive", cfg.jev_sensitive_local_only)),
        is_autonomous=bool(ctx.get("is_autonomous", False)),
        has_tools=bool(ctx.get("has_tools", False)),
        hour=datetime.now().hour,
        ram_used_pct=ram_pct,
        pressure_level=pressure,
        cloud_spend_24h_usd=spend_24h,
        daily_cloud_budget_usd=cfg.daily_cloud_budget_usd,
        autonomous_cloud_budget_usd=cfg.autonomous_cloud_budget_usd,
        cloud_recent_errors=int(health.get("recent_errors") or 0),
        cloud_low_headroom=bool(health.get("low_headroom", False)),
        provider_error_circuit_threshold=cfg.provider_error_circuit_threshold,
        overnight_local_first=cfg.overnight_local_first,
        quiet_start_hour=cfg.quiet_start_hour,
        quiet_end_hour=cfg.quiet_end_hour,
        ram_pressure_cloud_threshold_pct=cfg.ram_pressure_cloud_threshold_pct,
    )


def resolve_jev_scorer(
    rt: Any,
    decider_id: str,
    *,
    fallback_local_id: str = "",
    samples: int = 3,
    use_logprobs: bool = True,
) -> tuple[Any, str]:
    """Resolve the JEV yes/no scorer, preferring Jaeger's in-process Metal GGUF engine."""
    raw = (decider_id or "").strip()
    lower = raw.lower()
    wants_builtin = raw == "" or lower in (BUILTIN_JEV_DECIDER_ID, "jevos", "builtin", "auto")
    wants_gguf_path = lower.endswith(".gguf")

    if wants_gguf_path:
        gguf_path = Path(raw).expanduser()
        if not gguf_path.is_file():
            raise ValueError(f"JEV GGUF model not found: {gguf_path}")
        if not llamacpp_available():
            raise ValueError("llama-cpp-python is not installed in Jaeger's environment.")
        return get_cached_llamacpp_scorer(gguf_path), f"builtin:{gguf_path.stem}"

    if wants_builtin:
        gguf_path = discover_jev_gguf(rt.state_dir)
        if gguf_path is not None and llamacpp_available():
            return get_cached_llamacpp_scorer(gguf_path), f"builtin:{gguf_path.stem}"
        if lower in (BUILTIN_JEV_DECIDER_ID, "jevos", "builtin"):
            raise ValueError(
                "Built-in in-process JEV model (jevos-v5) is not installed yet. "
                "Click 'Install Built-in JEV Engine' in Models → Routing & JEV."
            )

    ollama_tag = raw if not wants_builtin else (
        (fallback_local_id if fallback_local_id and not is_cloud_model_id(fallback_local_id) else "")
        or "qwen2.5-coder:7b"
    )
    ollama_host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
    return OllamaScorer(model=ollama_tag, host=ollama_host, samples=samples, use_logprobs=use_logprobs), ollama_tag


def check_jev_upstream() -> dict[str, Any]:
    return check_upstream_jev_release()


def test_jev_route(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    cfg = rt.routing.load()
    prompt = str(payload.get("prompt") or "").strip()
    task_kind = str(payload.get("task_kind") or "chat").strip() or "chat"
    complexity = str(payload.get("complexity") or "auto").strip().lower() or "auto"
    sensitive = bool(payload.get("sensitive", False))
    force_cloud = bool(payload.get("force_cloud", False))
    force_local = bool(payload.get("force_local", False))
    min_conf = float(payload.get("min_confidence") if payload.get("min_confidence") is not None else cfg.jev_min_confidence)
    local_id = str(payload.get("local_model") or cfg.jev_local_model or cfg.fallback or "").strip()
    cloud_id = str(payload.get("cloud_model") or cfg.jev_cloud_model or cfg.primary or "").strip()
    requested_decider = str(payload.get("decider_model") or cfg.jev_decider_model or "").strip()
    use_logprobs = bool(payload.get("use_logprobs", True))
    samples = max(1, min(int(payload.get("samples") or 3), 8))

    scorer, decider_id = resolve_jev_scorer(
        rt,
        requested_decider,
        fallback_local_id=local_id,
        samples=samples,
        use_logprobs=use_logprobs,
    )
    router = DecisionRouter(
        scorer,
        min_confidence=min_conf,
        local_only_when_sensitive=bool(payload.get("sensitive_local_only", cfg.jev_sensitive_local_only)),
    )
    decision = router.route(
        sensitive=sensitive,
        task_kind=task_kind,
        complexity=complexity,
        force_cloud=force_cloud,
        force_local=force_local,
        prompt=prompt,
    )
    chosen_model = local_id if decision.target == "local" else cloud_id
    return {
        "ok": True,
        "decision": decision.to_dict(),
        "chosen_model": chosen_model,
        "decider_model": decider_id,
        "local_model": local_id,
        "cloud_model": cloud_id,
        "engine_stats": scorer.stats() if hasattr(scorer, "stats") else None,
    }


logger = logging.getLogger(__name__)


class UnconfiguredModel:
    """Let setup start without substituting a provider the owner never selected."""

    name = "unconfigured"
    model_id = ""

    def complete(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("No model selected. Choose a model in setup.")


_INCLUDED_SUBSCRIPTION_PREFIXES: tuple[str, ...] = (
    "chatgpt:",
    "codex:",
    "xai-oauth:",
    "grok:",
    "claude:",
    "gemini-cli:",
    "agy:",
    "agy-gemini:",
    "agy-claude:",
    "agy-acp:",
    "google-ai-ultra:",
)

_METERED_API_PREFIXES: tuple[str, ...] = (
    "openai:",
    "anthropic:",
    "gemini:",
    "google:",
    "openrouter:",
    "xai:",
    "deepseek:",
)


def is_included_subscription_model_id(model_id: str) -> bool:
    low = str(model_id or "").strip().lower()
    return low.startswith(_INCLUDED_SUBSCRIPTION_PREFIXES)


def is_metered_api_model_id(model_id: str) -> bool:
    low = str(model_id or "").strip().lower()
    if not low or low.startswith(_INCLUDED_SUBSCRIPTION_PREFIXES):
        return False
    if low.startswith(_METERED_API_PREFIXES):
        return True
    if ":" in low:
        from jaeger_models.optional_providers import OPTIONAL_PROVIDER_BY_ID

        pref = low.split(":", 1)[0]
        spec = OPTIONAL_PROVIDER_BY_ID.get(pref)
        if spec is not None and spec.kind != "local":
            return True
    return False
_OMLX_CATALOG_TTL_S = 30.0
_omlx_catalog_cache: dict[str, Any] = {"at": 0.0, "ids": ()}
_NON_CHAT_MARKERS = ("embed", "whisper", "tts", "rerank", "stt")


def _served_omlx_ids() -> tuple[str, ...]:
    now = time.monotonic()
    if _omlx_catalog_cache["ids"] and now - float(_omlx_catalog_cache["at"]) < _OMLX_CATALOG_TTL_S:
        return _omlx_catalog_cache["ids"]
    try:
        from jaeger_models.omlx import list_omlx_models

        ids = tuple(
            str(m.get("id") or "") for m in list_omlx_models() if isinstance(m, Mapping) and m.get("id")
        )
    except (ImportError, OSError, ValueError) as exc:
        logger.debug("oMLX model discovery failed: %s", exc)
        ids = ()
    _omlx_catalog_cache.update(at=now, ids=ids)
    return ids


def resolve_served_omlx_model(model_id: str) -> str:
    """Use the model oMLX actually serves when a configured oMLX model was removed.

    Routing can still name an oMLX model the owner deleted (for example
    gemma-4-e4b-it-4bit), which made every chat turn fail with "Model not
    found". When the requested omlx: model is missing from oMLX's catalog, use
    a model oMLX serves instead of assuming any particular model. If oMLX
    cannot be reached or lists nothing, the requested id is kept unchanged.
    """
    if not model_id.startswith("omlx:"):
        return model_id
    served = _served_omlx_ids()
    if not served:
        return model_id
    bare = model_id.split(":", 1)[1]
    if any(s == model_id or s.split(":", 1)[-1] == bare for s in served):
        return model_id
    chat = [s for s in served if not any(m in s.lower() for m in _NON_CHAT_MARKERS)]
    chosen = (chat or list(served))[0]
    if not chosen.startswith("omlx:"):
        chosen = "omlx:" + chosen
    logger.warning("Configured oMLX model %s is not served by oMLX; using %s instead", model_id, chosen)
    return chosen


def build_runtime_model(rt: Any, *, model: str, **kwargs: Any) -> Any:
    if model.startswith("chatgpt:"):
        return rt.plan_access.model(model)
    if model.startswith("xai-oauth:"):
        return rt.xai_access.model(model, **({k: v for k, v in kwargs.items() if k == "timeout_s"}))
    state_dir = getattr(rt, "state_dir", None)
    if state_dir is not None and "state_dir" not in kwargs:
        import inspect

        params = inspect.signature(build_default_model).parameters
        if "state_dir" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            kwargs["state_dir"] = state_dir
    return build_default_model(
        model=resolve_served_omlx_model(model),
        **kwargs,
    )


def build_active_model(rt: Any, *, explicit_model_id: str | None = None, allow_fallback: bool = True) -> Any:
    cfg = rt.routing.load()
    pinned = explicit_model_id is not None or cfg.primary_pinned
    if cfg.routing_mode == "jev" and not pinned:
        local_id = (
            cfg.jev_local_model
            or (cfg.fallback if cfg.fallback and not is_cloud_model_id(cfg.fallback) else "")
            or (cfg.primary if cfg.primary and not is_cloud_model_id(cfg.primary) else "")
        ).strip()
        cloud_id = (
            cfg.jev_cloud_model
            or (cfg.primary if cfg.primary and is_cloud_model_id(cfg.primary) else "")
            or (cfg.fallback if cfg.fallback and is_cloud_model_id(cfg.fallback) else "")
        ).strip()
        if local_id and cloud_id and local_id != cloud_id:
            local_model = build_runtime_model(rt, model=local_id)
            cloud_model = build_runtime_model(rt, model=cloud_id)
            _apply_model_reasoning_effort(rt, local_model, local_id, cfg)
            _apply_model_reasoning_effort(rt, cloud_model, cloud_id, cfg)
            scorer, _resolved_decider = resolve_jev_scorer(
                rt,
                cfg.jev_decider_model,
                fallback_local_id=local_id,
            )
            decision_router = DecisionRouter(
                scorer,
                min_confidence=cfg.jev_min_confidence,
                local_only_when_sensitive=cfg.jev_sensitive_local_only,
            )
            return JevRoutedModel(
                local_model=local_model,
                cloud_model=cloud_model,
                router=decision_router,
                default_target="cloud",
                resource_policy=lambda ctx: evaluate_resource_route(rt, ctx),
                rests=getattr(rt, "provider_rests", None),
            )

    primary_id = (
        explicit_model_id if explicit_model_id is not None
        else cfg.primary or ("" if pinned else os.environ.get("JAEGER_GATEWAY_OLLAMA_MODEL", ""))
    ).strip()
    if not primary_id:
        return UnconfiguredModel()
    primary = build_runtime_model(rt, model=primary_id)
    _apply_model_reasoning_effort(rt, primary, primary_id, cfg)
    # Pinned and explicit selections are the model the user asked for. Cross-provider
    # subscription failover and the local fallback belong only to an unpinned adaptive route.
    if (
        not pinned
        and allow_fallback
        and primary_id.startswith((*CLI_SUBSCRIPTION_PREFIXES, "xai-oauth:"))
    ):
        allow_sub_failover = True
        plan_access = getattr(rt, "plan_access", None)
        manager = getattr(plan_access, "manager", None)
        if manager is not None:
            try:
                allow_sub_failover = bool(manager.get_policy().get("allow_subscription_failover", True))
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).debug("Could not read subscription failover policy; defaulting on", exc_info=True)
        if allow_sub_failover:
            fb_ids = subscription_bucket_fallbacks(primary_id)
            xai = getattr(rt, "xai_access", None)
            if xai is not None and not primary_id.startswith(("xai-oauth:", "grok:")) and xai.connected():
                xai_models = xai.list_models()
                if xai_models:
                    fb_ids.insert(0, str(xai_models[0]["id"]))
            local_fb = (cfg.fallback or "").strip()
            if local_fb and not is_cloud_model_id(local_fb) and local_fb not in fb_ids:
                fb_ids.append(local_fb)
            if fb_ids:
                fallbacks = tuple(build_runtime_model(rt, model=fid) for fid in fb_ids)
                return StickyFallbackModel(
                    primary=primary,
                    fallbacks=fallbacks,
                    rests=getattr(rt, "provider_rests", None),
                )
    if pinned or not allow_fallback or is_included_subscription_model_id(primary_id):
        # Included subscriptions already handle cross-subscription + local fallback above;
        # never silently fall through to a paid metered API fallback.
        return primary
    fallback_id = (cfg.fallback or "").strip()
    if not is_cloud_model_id(primary_id) and is_cloud_model_id(fallback_id):
        # A fallback may reduce data exposure. Never silently send local work out.
        return primary
    if not is_metered_api_model_id(primary_id) and is_metered_api_model_id(fallback_id):
        # Never silently cross from free/local/included into paid metered API billing.
        return primary
    primary_resolved = getattr(primary, "model_id", primary.name)
    if fallback_id and fallback_id != primary_resolved:
        fallback = build_runtime_model(rt, model=fallback_id)
        _apply_model_reasoning_effort(rt, fallback, fallback_id, cfg)
        return StickyFallbackModel(
            primary=primary,
            fallbacks=(fallback,),
            rests=getattr(rt, "provider_rests", None),
        )
    return primary



def guard_with_preflight(
    rt: Any,
    model: Any,
    *,
    is_autonomous: bool = False,
    allow_local_fallback: bool = True,
    allow_provider_failover: bool = True,
) -> Any:
    """Wrap a ModelPort with the runtime central PreflightGate if configured."""
    from .worker_policy import WorkerChain
    if isinstance(model, WorkerChain):
        return model  # Each leg is already guarded; an outer guard could redirect the whole chain.
    gate = getattr(rt, "preflight_gate", None)
    if gate is None or isinstance(model, (UnconfiguredModel, PreflightGuardedModel)):
        return model
    def _guarded_fallback_builder(fallback_id: str) -> Any:
        from .model_governor_guard import guard_local_model_port

        built = build_runtime_model(rt, model=fallback_id)
        return guard_local_model_port(rt, built)

    return PreflightGuardedModel(
        model,
        gate=gate,
        is_autonomous=is_autonomous,
        allow_local_fallback=allow_local_fallback,
        allow_provider_failover=allow_provider_failover,
        model_builder=_guarded_fallback_builder,
    )


def resolve_model_or_tier(
    rt: Any,
    model_or_tier: str,
    *,
    allow_fallback: bool = True,
    is_autonomous: bool = False,
) -> tuple[Any, str]:
    """Resolve a capability tier name or explicit model ID through routing and cooldowns."""
    raw = str(model_or_tier or "").strip()
    cfg = rt.routing.load()
    tier = normalize_capability_tier(raw)
    if tier is not None:
        resolved = resolve_capability_tier(tier, cfg)
        eff_fallback = False if resolved.local_only else allow_fallback
        model = build_active_model(rt, explicit_model_id=resolved.model_id, allow_fallback=eff_fallback)
        if eff_fallback and is_cloud_model_id(resolved.model_id):
            local_fb = (
                (cfg.fallback if cfg.fallback and not is_cloud_model_id(cfg.fallback) else "")
                or (cfg.jev_local_model if cfg.jev_local_model and not is_cloud_model_id(cfg.jev_local_model) else "")
            ).strip()
            if local_fb and local_fb != resolved.model_id and not isinstance(model, StickyFallbackModel):
                fb_ids = _cloud_first_fallback_ids(rt, resolved.model_id, cfg, local_ids=(local_fb,))
                fallbacks = []
                for fid in fb_ids:
                    fb_mod = build_runtime_model(rt, model=fid)
                    _apply_model_reasoning_effort(rt, fb_mod, fid, cfg)
                    fallbacks.append(fb_mod)
                if fallbacks:
                    model = StickyFallbackModel(
                        primary=model,
                        fallbacks=tuple(fallbacks),
                        rests=getattr(rt, "provider_rests", None),
                    )
        return model, f"tier:{resolved.tier}"
    primary = build_runtime_model(rt, model=raw)
    _apply_model_reasoning_effort(rt, primary, raw, cfg)
    if allow_fallback and is_cloud_model_id(raw):
        local_fb = (
            (cfg.fallback if cfg.fallback and not is_cloud_model_id(cfg.fallback) else "")
            or (cfg.jev_local_model if cfg.jev_local_model and not is_cloud_model_id(cfg.jev_local_model) else "")
            or (cfg.background if cfg.background and not is_cloud_model_id(cfg.background) else "")
        ).strip()
        if local_fb and local_fb != raw:
            fb_ids = _cloud_first_fallback_ids(rt, raw, cfg, local_ids=(local_fb,))
            fallbacks = []
            for fid in fb_ids:
                fb_mod = build_runtime_model(rt, model=fid)
                _apply_model_reasoning_effort(rt, fb_mod, fid, cfg)
                fallbacks.append(fb_mod)
            if fallbacks:
                return StickyFallbackModel(
                    primary=primary,
                    fallbacks=tuple(fallbacks),
                    rests=getattr(rt, "provider_rests", None),
                ), "override"
    return primary, "override"


def resolve_turn_model(
    rt: Any,
    prompt: str,
    *,
    capability_tier: str | None = None,
    is_autonomous: bool = False,
    sensitive: bool = False,
    allow_fallback: bool = True,
) -> tuple[Any, str]:
    """Select a per-turn model via capability tier or per-task override, else default rt.model."""
    cfg = rt.routing.load()
    if capability_tier is not None and str(capability_tier).strip():
        return resolve_model_or_tier(
            rt, str(capability_tier).strip(), allow_fallback=allow_fallback, is_autonomous=is_autonomous,
        )
    if sensitive:
        return resolve_model_or_tier(rt, "private-only", allow_fallback=False, is_autonomous=is_autonomous)
    if is_autonomous:
        return resolve_model_or_tier(rt, "local-routine", allow_fallback=False, is_autonomous=True)
    if cfg.primary_pinned:
        return rt.model, "default"
    coding_id = str(getattr(cfg, "coding_model", "") or "").strip()
    research_id = str(getattr(cfg, "research_model", "") or "").strip()
    if not coding_id and not research_id:
        return rt.model, "default"
    low = " ".join(str(prompt or "").split()).lower()
    chosen_id = ""
    route_kind = "default"
    if coding_id and re.search(
        r"\b(code|debug|refactor|fix bug|pytest|typescript|python|javascript|compile|build|git commit|pull request|stack trace|traceback|syntax error|function|endpoint|api|repo|script|sql|css|html|component)\b",
        low,
    ):
        chosen_id = coding_id
        route_kind = "coding"
    elif research_id and re.search(
        r"\b(research|deep dive|compare|benchmark|audit|report|strategy|summarize|literature|analyze|synthesis|market|competitor|architecture plan|long-form|investigate)\b",
        low,
    ):
        chosen_id = research_id
        route_kind = "research"
    if not chosen_id:
        return rt.model, "default"
    primary_cfg = str(getattr(cfg, "primary", "") or "").strip()
    # Never silently hijack an interactive turn onto an external Tier-3 ACP bridge unless primary itself is agy-acp.
    if chosen_id.lower().startswith("agy-acp:") and not primary_cfg.lower().startswith("agy-acp:"):
        return rt.model, "default"
    eff = resolve_model_reasoning_effort(rt, chosen_id, default_effort=cfg.reasoning_effort)
    eff_key = str(eff or "medium")
    cache_key = (chosen_id, eff_key, bool(allow_fallback))
    cached = rt._task_model_cache.get(cache_key)
    if cached is None:
        cached = rt._task_model_cache.get((chosen_id, eff_key))
    if cached is None:
        cached = rt._build_active_model(explicit_model_id=chosen_id, allow_fallback=allow_fallback)
        rt._task_model_cache[cache_key] = cached
    return cached, route_kind


def background_model(
    rt: Any, *, is_autonomous: bool = False, routing_snapshot: BackgroundRoute | None = None,
) -> Any:
    lead = routing_snapshot.lead if routing_snapshot is not None else rt.model
    cfg = routing_snapshot.settings if routing_snapshot is not None else rt.routing.load()
    if getattr(cfg, "worker_policy", ""):
        from .worker_policy import policy_model
        return policy_model(rt, cfg, is_autonomous=is_autonomous)
    base = getattr(lead, "active_model", lead)
    if not hasattr(base, "model_id"):
        return lead
    local_id = (
        cfg.jev_local_model
        or (cfg.fallback if cfg.fallback and not is_cloud_model_id(cfg.fallback) else "")
        or (cfg.background if cfg.background and not is_cloud_model_id(cfg.background) else "")
    ).strip()
    primary_cfg = str(getattr(cfg, "primary", "") or "").strip()
    allow_agy_acp = primary_cfg.lower().startswith("agy-acp:")

    def _bg_model_ok(mid: str) -> str:
        val = str(mid or "").strip()
        if not val or (val.lower().startswith("agy-acp:") and not allow_agy_acp):
            return ""
        return val

    cloud_bg_id = (
        (_bg_model_ok(cfg.background) if cfg.background and is_cloud_model_id(cfg.background) else "")
        or (_bg_model_ok(cfg.jev_cloud_model) if cfg.jev_cloud_model and is_cloud_model_id(cfg.jev_cloud_model) else "")
        or (_bg_model_ok(cfg.primary) if cfg.primary and is_cloud_model_id(cfg.primary) else "")
        or (_bg_model_ok(cfg.coding_model) if cfg.coding_model and is_cloud_model_id(cfg.coding_model) else "")
        or _bg_model_ok(cfg.background)
        or _bg_model_ok(cfg.jev_cloud_model)
        or _bg_model_ok(cfg.primary)
        or _bg_model_ok(cfg.coding_model)
        or ""
    ).strip()
    if is_autonomous:
        gov = evaluate_resource_route(rt, {
            "target": "cloud" if (cloud_bg_id and is_cloud_model_id(cloud_bg_id)) else "local",
            "is_autonomous": True,
            "has_tools": True,
            "cloud_model_id": cloud_bg_id,
            "local_model_id": local_id,
        }, settings=cfg)
        if gov.get("circuit_tripped") and cloud_bg_id and is_cloud_model_id(cloud_bg_id) and not local_id:
            raise RuntimeError("Background cloud provider circuit is open and no local fallback is configured")
        if gov.get("target") == "local" and local_id:
            m = build_runtime_model(rt, model=local_id)
            if (cloud_bg_id and cloud_bg_id != local_id and not is_cloud_model_id(cloud_bg_id)
                    and not gov.get("circuit_tripped")):
                return StickyFallbackModel(
                    primary=m,
                    fallbacks=(build_runtime_model(rt, model=cloud_bg_id),),
                    classify_failure=rt.reliability.classify_error,
                    rests=getattr(rt, "provider_rests", None),
                )
            return m
        if cloud_bg_id:
            m = build_runtime_model(rt, model=cloud_bg_id)
            fb_ids = _cloud_first_fallback_ids(
                rt, cloud_bg_id, cfg,
                local_ids=(local_id,) if local_id and local_id != cloud_bg_id else (),
            )
            if fb_ids:
                return StickyFallbackModel(
                    primary=m,
                    fallbacks=tuple(build_runtime_model(rt, model=fid) for fid in fb_ids),
                    classify_failure=rt.reliability.classify_error,
                    rests=getattr(rt, "provider_rests", None),
                )
            return m
    bg_id = cfg.background
    if not bg_id:
        return lead
    return build_runtime_model(rt, model=bg_id)


def infer_model_provider(model_id: str) -> str:
    """Deterministically infer telemetry provider name from a model identifier."""
    raw = str(model_id or "").strip().lower()
    if not raw:
        return "unknown"
    if raw.endswith((":cloud", "-cloud")) or raw.startswith("ollama_cloud:"):
        return "ollama_cloud"
    for prefix, provider in (
        ("omlx:", "omlx_local"),
        ("mlx:", "local_mlx"),
        ("gguf:", "local_gguf"),
        ("local/", "local_mlx"),
        ("gemini:", "gemini"),
        ("google:", "gemini"),
        ("anthropic:", "anthropic"),
        ("openai:", "openai"),
        ("openrouter:", "openrouter"),
        ("xai:", "xai"),
        ("xai-oauth:", "xai_oauth"),
        ("grok:", "xai"),
        ("deepseek:", "deepseek"),
        ("chatgpt:", "openai_oauth"),
        ("codex:", "codex_cli"),
        ("claude:", "claude_cli"),
        ("gemini-cli:", "gemini_cli"),
        ("agy-acp:", "antigravity_acp"),
        ("agy-claude:", "antigravity"),
        ("agy-gemini:", "antigravity"),
        ("agy:", "antigravity"),
        ("google-ai-ultra:", "google_ai_ultra"),
        ("ollama:", "ollama_local"),
    ):
        if raw.startswith(prefix):
            return provider
    if raw.startswith("gemini-"):
        return "gemini"
    if raw.startswith("claude-"):
        return "anthropic"
    if raw.startswith(("gpt-", "o1", "o3", "o4")):
        return "openai"
    if raw.startswith("grok-"):
        return "xai"
    if "/" in raw:
        return "openrouter"
    return "ollama_local"

__all__ = [
    "UnconfiguredModel",
    "base_model",
    "efficiency_report",
    "evaluate_resource_route",
    "guard_with_preflight",
    "infer_model_provider",
    "is_included_subscription_model_id",
    "is_metered_api_model_id",
    "record_turn_telemetry",
    "resolve_jev_scorer",
    "resolve_model_or_tier",
    "resolve_model_reasoning_effort",
    "resolve_turn_model",
    "warm_primary_model",
]

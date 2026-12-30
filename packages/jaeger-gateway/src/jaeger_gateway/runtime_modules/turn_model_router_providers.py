"""Provider health, task routing, and oMLX discovery bridge for turn_model_router."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from jaeger_models import (
    ProviderHealthMonitor,
    ProviderUsageRegistry,
    TaskModelRouter,
    build_default_provider_config,
    build_default_usage_registry,
    discover_local_mlx_models,
    load_provider_config,
)

logger = logging.getLogger(__name__)


def get_provider_health_monitor(rt: Any) -> ProviderHealthMonitor:
    """Return or lazily initialize the runtime-scoped ProviderHealthMonitor."""
    monitor = getattr(rt, "provider_health", None)
    if isinstance(monitor, ProviderHealthMonitor):
        return monitor
    rests = getattr(rt, "provider_rests", None)
    monitor = ProviderHealthMonitor(rests=rests) if rests is not None else ProviderHealthMonitor()
    try:
        rt.provider_health = monitor
    except AttributeError:
        logger.debug("Runtime does not allow setting provider_health attribute", exc_info=True)
    return monitor


def get_provider_usage_registry(rt: Any) -> ProviderUsageRegistry:
    """Return or lazily initialize the runtime-scoped ProviderUsageRegistry."""
    usage = getattr(rt, "provider_usage", None)
    if isinstance(usage, ProviderUsageRegistry):
        return usage
    ledger = getattr(rt, "model_ledger", None) or getattr(rt, "usage_ledger", None)
    usage = build_default_usage_registry(ledger=ledger)
    try:
        rt.provider_usage = usage
    except AttributeError:
        logger.debug("Runtime does not allow setting provider_usage attribute", exc_info=True)
    return usage


def _provider_config_path(rt: Any) -> Path | None:
    state_dir = getattr(rt, "state_dir", None)
    if state_dir is None:
        return None
    return Path(state_dir) / "provider_routing.json"


def get_task_model_router(rt: Any, *, model_factory: Any = None) -> TaskModelRouter:
    """Return or lazily initialize TaskModelRouter wired to runtime health & usage."""
    existing = getattr(rt, "task_model_router", None)
    if isinstance(existing, TaskModelRouter) and model_factory is None:
        return existing
    usage = get_provider_usage_registry(rt)
    health = get_provider_health_monitor(rt)
    cfg_path = _provider_config_path(rt)
    if cfg_path is not None and cfg_path.is_file():
        try:
            config = load_provider_config(cfg_path, usage_registry=usage)
        except Exception:
            logger.warning("Invalid provider_routing.json at %s; using defaults", cfg_path, exc_info=True)
            config = build_default_provider_config(usage_registry=usage)
    else:
        config = build_default_provider_config(usage_registry=usage)

    def _default_factory(provider_id: str, model_id: str) -> Any:
        builder = getattr(rt, "_build_active_model", None)
        if callable(builder):
            return builder(explicit_model_id=model_id, allow_fallback=False)
        raise RuntimeError(f"Runtime cannot build model {provider_id}/{model_id}")

    router = TaskModelRouter(
        config=config,
        model_factory=model_factory or _default_factory,
        health=health,
        usage=usage,
    )
    if model_factory is None:
        try:
            rt.task_model_router = router
        except AttributeError:
            logger.debug("Runtime does not allow setting task_model_router attribute", exc_info=True)
    return router


def resolve_task_route(
    rt: Any,
    *,
    task_kind: str = "chat",
    sensitive: bool = False,
) -> tuple[list[Any], list[Any]]:
    """Resolve the ordered provider/model failover chain for a task_kind."""
    router = get_task_model_router(rt)
    return router.resolve_chain(task_kind=task_kind, sensitive=sensitive)


def discover_omlx_models_for_runtime(rt: Any = None, *, timeout_s: float = 2.0) -> Any:
    """Discover local MLX/oMLX models using OMLX_API_KEY when present in environment."""
    api_key = (os.environ.get("OMLX_API_KEY") or "").strip() or None
    base_url = (os.environ.get("OMLX_BASE_URL") or "").strip() or None
    return discover_local_mlx_models(base_url=base_url, api_key=api_key, timeout_s=timeout_s)


__all__ = [
    "discover_omlx_models_for_runtime",
    "get_provider_health_monitor",
    "get_provider_usage_registry",
    "get_task_model_router",
    "resolve_task_route",
]

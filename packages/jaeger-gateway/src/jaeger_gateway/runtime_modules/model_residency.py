"""Register model-residency providers with the Gateway resource governor."""

from __future__ import annotations

from jaeger_models import (
    list_resident_local_models,
    list_resident_ollama_models,
    list_resident_omlx_models,
    unload_resident_local_model,
    unload_resident_ollama_models_verified,
    unload_resident_omlx_models,
)
from jaeger_orchestration import ResourceGovernor

from .droid_embodiment_bridge import unload_resident_ollama_models


def register_default_residency_backends(
    governor: ResourceGovernor,
    *,
    include_network_engines: bool = True,
    ollama_url: str | None = None,
    omlx_url: str | None = None,
    omlx_api_key: str | None = None,
) -> None:
    """Register verifiable cross-engine residency probes & unloaders on a ResourceGovernor."""
    governor.register_residency_backend(
        "local_engine",
        list_resident=list_resident_local_models,
        unload_all=lambda _keep, _reason: unload_resident_local_model(),
    )
    if include_network_engines:
        governor.register_residency_backend(
            "ollama",
            list_resident=lambda: list_resident_ollama_models(base_url=ollama_url),
            unload_all=lambda keep, _reason: unload_resident_ollama_models_verified(
                keep_model_id=keep,
                base_url=ollama_url,
            ),
        )
        governor.register_residency_backend(
            "omlx",
            list_resident=lambda: list_resident_omlx_models(base_url=omlx_url, api_key=omlx_api_key),
            unload_all=lambda keep, _reason: unload_resident_omlx_models(
                keep_model_id=keep,
                base_url=omlx_url,
                api_key=omlx_api_key,
            ),
        )
        governor.register_unload_hook("ollama", lambda _m, _r: unload_resident_ollama_models())

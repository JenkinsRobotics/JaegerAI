"""Load the optional Business store on demand for the legacy Office APIs."""

from typing import Any

from .runtime_config_helpers import legacy_addon_available


def business_available(runtime: Any) -> bool:
    return legacy_addon_available(runtime, "jaeger_business")


def create_business_store(runtime: Any) -> Any:
    if not business_available(runtime):
        return None
    try:
        from jaeger_business import BusinessStore
    except ModuleNotFoundError as exc:
        if exc.name != "jaeger_business":
            raise
        return None
    return BusinessStore(runtime.state_dir)

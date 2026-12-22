"""Dedicated Hermes / iOS Compatibility Adapter boundary for Jaeger Gateway.

Isolates all Hermes-protocol compatibility routes (`phone_*`, `routes_hermes_iphone_bridge`)
behind a single documented, toggleable adapter facade so Jaeger Core remains independent
of Hermes wire conventions and can run cleanly with Hermes compatibility disabled.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from aiohttp import web

HERMES_ADAPTER_KEY: web.AppKey["HermesCompatAdapter"] = web.AppKey("hermes_compat_adapter", object)  # type: ignore[arg-type]


def hermes_compat_enabled() -> bool:
    """Return True unless explicitly disabled via JAEGER_HERMES_COMPAT_ENABLED=0."""
    raw = os.environ.get("JAEGER_HERMES_COMPAT_ENABLED", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


@dataclass(frozen=True)
class HermesCompatAdapter:
    """Explicit boundary metadata for the Hermes / iOS wire compatibility layer."""

    enabled: bool
    mounted: bool
    protocol_version: str = "hermes-compat-v2"

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter": "hermes_compat",
            "enabled": self.enabled,
            "mounted": self.mounted,
            "protocol_version": self.protocol_version,
        }


def register_hermes_adapter(
    app: web.Application,
    *,
    enabled: bool | None = None,
    **bridge_kwargs: Any,
) -> HermesCompatAdapter:
    """Mount the Hermes/iOS compatibility adapter if enabled, recording status on the app."""
    is_enabled = hermes_compat_enabled() if enabled is None else bool(enabled)
    mounted = False
    if is_enabled:
        from .routes_hermes_iphone_bridge import register_hermes_iphone_bridge_routes

        register_hermes_iphone_bridge_routes(app, **bridge_kwargs)
        mounted = True
    adapter = HermesCompatAdapter(enabled=is_enabled, mounted=mounted)
    app[HERMES_ADAPTER_KEY] = adapter
    return adapter


__all__ = [
    "HERMES_ADAPTER_KEY",
    "HermesCompatAdapter",
    "hermes_compat_enabled",
    "register_hermes_adapter",
]

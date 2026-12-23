"""Backwards-compatible facade re-exporting `jaeger_gateway.compat.hermes`."""

from __future__ import annotations

from .compat.hermes import (
    HERMES_ADAPTER_KEY,
    HermesCompatAdapter,
    dispatch_roomlink_request,
    hermes_compat_enabled,
    register_hermes_adapter,
    register_hermes_compat_adapter,
)

__all__ = [
    "HERMES_ADAPTER_KEY",
    "HermesCompatAdapter",
    "dispatch_roomlink_request",
    "hermes_compat_enabled",
    "register_hermes_adapter",
    "register_hermes_compat_adapter",
]

"""Dedicated Hermes iOS & Web compatibility adapter boundary for Jaeger Gateway."""

from .adapter import (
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

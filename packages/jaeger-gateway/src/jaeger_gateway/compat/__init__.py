"""External protocol compatibility adapters for Jaeger Gateway.

Compatibility adapters live strictly outside Jaeger Core so external client protocols
(such as the Hermes iOS / Web wire protocol) remain 100% preserved externally while
Jaeger Core remains internally independent and decoupled.
"""

from .hermes import (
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

"""Canonical wire contracts for `jaeger-gateway-v1`.

Importing this package registers all canonical RPC methods, server->client
requests, and gateway event payloads into the declarative registries.
"""

from __future__ import annotations

from . import canonical as _canonical  # noqa: F401
from . import events as _events  # noqa: F401
from . import server_requests as _server_requests  # noqa: F401
from .base import (
    CANONICAL_WS_PATH,
    ContractValidationError,
    JsonValue,
    PROTOCOL_VERSION,
    Params,
    Payload,
    Result,
    WireEnum,
)
from .registry import (
    CANONICAL_METHODS,
    GATEWAY_EVENTS,
    SERVER_REQUESTS,
    EventSpec,
    RpcMethodSpec,
    ServerRequestSpec,
    validate_event_payload,
    validate_method_params,
    validate_method_result,
)

__all__ = [
    "CANONICAL_METHODS",
    "CANONICAL_WS_PATH",
    "ContractValidationError",
    "EventSpec",
    "GATEWAY_EVENTS",
    "JsonValue",
    "PROTOCOL_VERSION",
    "Params",
    "Payload",
    "Result",
    "RpcMethodSpec",
    "SERVER_REQUESTS",
    "ServerRequestSpec",
    "WireEnum",
    "validate_event_payload",
    "validate_method_params",
    "validate_method_result",
]

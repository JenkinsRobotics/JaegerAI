"""Wire contract primitives for the canonical Jaeger Gateway (`jaeger-gateway-v1`).

Python Pydantic v2 models are the single source of truth for the JSON-RPC wire:
  - Params: client->server method params & server->client request params (extra='forbid').
  - Result: method / server-request results (extra='forbid', explicit nulls preserved).
  - Payload: server->client notification payloads (extra='forbid').
  - WireEnum: closed string sets rendered as TypeScript literal unions.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

PROTOCOL_VERSION = "jaeger-gateway-v1"
# Dedicated canonical JSON-RPC WebSocket path (keeps Droid safety/status on `/v1/ws` untouched).
CANONICAL_WS_PATH = "/v1/rpc/ws"

# Open JSON payload value (renders as `unknown` in generated TypeScript).
JsonValue = Any


class Params(BaseModel):
    """Strict input parameters; unknown keys are rejected as protocol errors."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, defer_build=True)


class Result(BaseModel):
    """Strict method/request result serialized with explicit nulls preserved."""

    model_config = ConfigDict(extra="forbid", defer_build=True)


class Payload(BaseModel):
    """Strict event notification payload."""

    model_config = ConfigDict(extra="forbid", defer_build=True)


class WireEnum(StrEnum):
    """Closed wire enumeration rendered as a TypeScript string-literal union."""


class ContractValidationError(ValueError):
    """Raised when an inbound or outbound wire frame violates its Pydantic contract."""

    def __init__(self, code: int, message: str, *, field_path: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.field_path = field_path


__all__ = [
    "CANONICAL_WS_PATH",
    "ContractValidationError",
    "JsonValue",
    "PROTOCOL_VERSION",
    "Params",
    "Payload",
    "Result",
    "WireEnum",
]

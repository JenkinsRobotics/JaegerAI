"""Cohesive Strangler-Fig domain modules extracted from ModularGatewayRuntime."""

from __future__ import annotations

from contextvars import ContextVar

_ACTIVE_TURN_CONTEXT: ContextVar[tuple[str, int] | None] = ContextVar(
    "jaeger_active_turn_context", default=None
)

__all__ = ["_ACTIVE_TURN_CONTEXT"]

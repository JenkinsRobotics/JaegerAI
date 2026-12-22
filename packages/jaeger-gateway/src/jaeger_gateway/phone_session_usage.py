"""Hermes-compatible usage and cost fields for phone session rows.

The Hermes clients (including the iPhone app) decode session rows with
non-optional cost fields. Hermes always sends them because its session table
stores them (actual_cost_usd REAL NOT NULL DEFAULT 0). Jaeger does not track
per-session cost, so its rows omitted actual_cost_usd and the iPhone app
failed with "DecodingError.keyNotFound: Key 'actual_cost_usd'".
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_INT_FIELDS = (
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "reasoning_tokens", "tool_call_count", "api_call_count",
)
_FLOAT_FIELDS = ("estimated_cost_usd", "actual_cost_usd")


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        logger.debug("Coercing non-integer phone usage field %r to 0", value)
        return 0


def _as_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        logger.debug("Coercing non-float phone usage field %r to 0.0", value)
        return 0.0


def with_session_usage(row: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a session row with Hermes usage/cost keys present."""
    out = dict(row)
    for key in _INT_FIELDS:
        out[key] = _as_int(out.get(key))
    for key in _FLOAT_FIELDS:
        out[key] = _as_float(out.get(key))
    return out

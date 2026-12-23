"""Hermes-compatible session row projection for phone & desktop clients.

Hermes's native Swift iOS client decodes session rows with strict ``Codable``
keys matching Hermes's ``persistence/conversation/sessions.py``
(``SESSION_ROW_COLUMNS`` minus compact/heavy columns). Missing keys such as
``actual_cost_usd`` or ``billing_base_url`` trigger
``DecodingError.keyNotFound`` and blank out the entire Sessions screen.

This module provides :func:`with_session_usage`, a single canonical projector
used by REST ``/api/sessions``, ``/api/profiles/sessions``,
``/api/profiles/sessions/sidebar``, ``/api/sessions/{id}``, and WS
``session.list`` / ``profiles.list`` so every emitted session row carries the
complete Hermes key set with exact JSON types.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_INT_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
    "tool_call_count",
    "api_call_count",
    "message_count",
    "compression_fallback_streak",
    "compression_ineffective_count",
    "compression_overload_streak",
    "expiry_finalized",
    "rewind_count",
    "runtime_generation",
    "runtime_revision",
    "transcript_revision",
    "hidden",
    "auto_archived",
)
_FLOAT_FIELDS = ("estimated_cost_usd", "actual_cost_usd")
_NONNULL_STR_DEFAULTS: tuple[tuple[str, str], ...] = (
    ("billing_provider", ""),
    ("billing_base_url", ""),
    ("billing_mode", "subscription_included"),
    ("cost_status", "included"),
    ("cost_source", "none"),
    ("created_source", "local"),
    ("last_activity_description", ""),
    ("last_activity_provenance", "unknown"),
    ("user_id", ""),
    ("chat_type", "dm"),
    ("preview", ""),
    ("model", ""),
    ("source", "local"),
)
_NULLABLE_KEYS = (
    "cwd",
    "display_name",
    "end_reason",
    "ended_at",
    "git_branch",
    "git_repo_root",
    "handoff_error",
    "handoff_platform",
    "handoff_state",
    "last_read_at",
    "origin_json",
    "parent_session_id",
    "pricing_version",
    "project_id",
    "prompt_cache_clock",
    "thread_id",
    "title_source",
    "tool_names",
    "compression_failure_cooldown_until",
    "compression_failure_error",
    "compression_recovery_deadline",
)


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
    """Return a copy of a session row with all Hermes Codable keys and types present."""
    out = dict(row)
    sid = str(out.get("id") or out.get("session_id") or "")
    prof = str(out.get("profile") or out.get("profile_name") or "default")
    started = _as_float(out.get("started_at") or out.get("created_at"))
    last_active = _as_float(out.get("last_active") or out.get("last_active_at") or out.get("last_activity_at") or started)

    for key in _INT_FIELDS:
        out[key] = _as_int(out.get(key))
    for key in _FLOAT_FIELDS:
        out[key] = _as_float(out.get(key))
    for key, default in _NONNULL_STR_DEFAULTS:
        val = out.get(key)
        out[key] = str(val) if val is not None else default
    for key in _NULLABLE_KEYS:
        out.setdefault(key, None)

    out["started_at"] = started
    out["last_active"] = last_active
    out["last_active_at"] = last_active
    out["last_activity_at"] = last_active
    out["profile"] = prof
    out["profile_name"] = prof
    out["transport_profile"] = prof
    out["is_default_profile"] = prof == "default"
    out["archived"] = bool(out.get("archived", False))
    out["pinned"] = bool(out.get("pinned", False))
    out["unread"] = bool(out.get("unread", False))
    out["is_active"] = bool(out.get("is_active", False))
    if sid:
        out.setdefault("chat_id", sid)
        out.setdefault("session_key", f"agent:main:local:dm:{sid}")
    else:
        out.setdefault("chat_id", "")
        out.setdefault("session_key", "")
    return out

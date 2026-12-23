"""Phone WS ``config.set`` handler for session model and model-settings controls."""
from __future__ import annotations

import logging

from .contracts import ContractValidationError
from .phone_catalog import parse_choice

_LOG = logging.getLogger(__name__)
_SESSION_AUX_KEYS = frozenset({"fast", "reasoning", "reasoning_effort", "yolo", "approval"})


def switch_local(directory, caller, profile, params, data):
    if not caller.is_owner or "phone:specialist" not in caller.scopes:
        raise ContractValidationError(4003, "owner with phone:specialist required")
    key = str(params.get("key") or "").strip()
    if key in _SESSION_AUX_KEYS:
        val = str(params.get("value") if params.get("value") is not None else "").strip()
        return dict(key=key, value=val, scope=str(params.get("scope") or "session"), warning="",
                    confirm_required=False, confirm_message="")
    if key != "model":
        raise ContractValidationError(4003, "key must be model")
    scope = str(params.get("scope") or "session").strip() or "session"
    if scope not in ("session", "global", "profile"):
        raise ContractValidationError(4003, "session scope required")
    sid = params.get("session_id")
    if not isinstance(sid, str) or not sid:
        raise ContractValidationError(4003, "session_id required")
    row = directory.require_session(caller, sid, profile)
    handle = directory.authority._session_handle(row, caller=caller)
    if handle.get("execution_state") != "idle":
        raise ContractValidationError(4003, "session is not idle")
    raw = params.get("value")
    if not isinstance(raw, str):
        raise ContractValidationError(4003, "value required")
    raw_stripped = raw.strip()
    if any(c in raw_stripped for c in ";|&`$()<>\n\r\\"):
        raise ContractValidationError(4003, "invalid value")
    if raw_stripped.lower() in ("", "default", "reset", "server_default"):
        default_route = str((data or {}).get("selected") or (data or {}).get("active_model") or "")
        if not default_route:
            models = (data or {}).get("models") or []
            first = next((m for m in models if isinstance(m, dict) and m.get("chat_capable") is True), None)
            default_route = str((first or {}).get("id") or "")
        route = default_route
    else:
        try:
            route = parse_choice(data, params)
        except ValueError as e:
            _LOG.warning("[phone-ws] config.set model parse_choice failed value=%r provider=%r err=%s",
                         raw_stripped, params.get("provider"), e)
            raise ContractValidationError(4003, "Choose an available model and provider.") from e
    if not route:
        raise ContractValidationError(4003, "unknown model")
    updated = directory.authority.dispatch(
        "session.mutate",
        dict(session_id=sid, model=route, expected_revision=handle["revision"],
             expected_generation=handle["execution_generation"]),
        lambda *a: None, caller=caller)
    if updated.get("model") != route:
        raise ContractValidationError(4003, "persisted model mismatch")
    return dict(key="model", value=route, scope=scope, warning="",
                confirm_required=False, confirm_message="")

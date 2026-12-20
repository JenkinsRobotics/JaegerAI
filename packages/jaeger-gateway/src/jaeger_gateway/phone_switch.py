from .contracts import ContractValidationError
from .phone_catalog import parse_choice

def switch_local(directory, caller, profile, params, data):
    if not caller.is_owner or "phone:specialist" not in caller.scopes:
        raise ContractValidationError(4003, "owner with phone:specialist required")
    if params.get("key") != "model":
        raise ContractValidationError(4003, "key must be model")
    if (params.get("scope") or "session") != "session":
        raise ContractValidationError(4003, "session scope required")
    sid = params.get("session_id")
    if not isinstance(sid, str) or not sid:
        raise ContractValidationError(4003, "session_id required")
    row = directory.require_session(caller, sid, profile)
    handle = directory.authority._session_handle(row, caller=caller)
    if handle.get("execution_state") != "idle":
        raise ContractValidationError(4003, "session is not idle")
    raw = params.get("value")
    if not isinstance(raw, str) or not raw.strip():
        raise ContractValidationError(4003, "value required")
    if any(c in raw for c in ";|&`$()<>\n\r\\"):
        raise ContractValidationError(4003, "invalid value")
    try:
        route = parse_choice(data, params)
    except ValueError as e:
        raise ContractValidationError(4003, "Choose an available local model and provider.") from e
    if not route:
        raise ContractValidationError(4003, "unknown local model")
    updated = directory.authority.dispatch(
        "session.mutate",
        dict(session_id=sid, model=route, expected_revision=handle["revision"],
             expected_generation=handle["execution_generation"]),
        lambda *a: None, caller=caller)
    if updated.get("model") != route:
        raise ContractValidationError(4003, "persisted model mismatch")
    return dict(key="model", value=raw, scope="session", warning="",
                confirm_required=False, confirm_message="")

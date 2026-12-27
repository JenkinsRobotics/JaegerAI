from ...contracts import ContractValidationError
from .phone_profiles import home_id

_ALLOWED = frozenset({"session.title", "session.archive"})
_SCOPE = "phone:specialist"


def mutate(directory, caller, method, params, profile):
    params = params or {}
    if method == "session.delete":
        raise ContractValidationError(4001, "session deletion is not allowed")
    if method not in _ALLOWED:
        raise ContractValidationError(4001, "unsupported method: %s" % method)
    _require_specialist_owner(caller)
    if not isinstance(params, dict):
        raise ContractValidationError(4001, "params must be an object")
    sid = _session_ref(params)
    row = directory.require_session(caller, sid, profile)
    if method == "session.title" and "title" not in params:
        return {"title": row.get("title"), "session_key": sid}
    handle = directory.authority._session_handle(row, caller=caller)
    state = str((handle or {}).get("execution_state") or "").lower()
    if state != "idle":
        raise ContractValidationError(4003, "cannot mutate a busy chat")
    home = sid == home_id(profile, directory.store)
    if home and method != "session.archive":
        raise ContractValidationError(4003, "cannot mutate canonical home session")
    if home:
        archived = True if "archived" not in params else params.get("archived")
        if not isinstance(archived, bool):
            raise ContractValidationError(4001, "archived must be a boolean")
        if archived is not True:
            raise ContractValidationError(4003, "cannot mutate canonical home session")
        from ...dispatch import archive_home

        try:
            created = archive_home(directory.store, sid)
        except ValueError as exc:
            raise ContractValidationError(4003, str(exc)) from exc
        return {
            "archived": True,
            "session_key": sid,
            "replacement_session_id": created["session_id"],
        }
    payload = {
        "session_id": sid,
        "expected_revision": handle["revision"],
        "expected_generation": handle["execution_generation"],
    }
    if method == "session.title":
        value = _validated_title(params.get("title"))
        payload["title"] = value
        directory.authority.dispatch(
            "session.mutate", payload, lambda *args: None, caller=caller
        )
        return {"pending": False, "title": value}
    archived = True if "archived" not in params else params.get("archived")
    if not isinstance(archived, bool):
        raise ContractValidationError(4001, "archived must be a boolean")
    payload["archived"] = archived
    directory.authority.dispatch(
        "session.mutate", payload, lambda *args: None, caller=caller
    )
    return {"archived": archived, "session_key": sid}


def _require_specialist_owner(caller):
    scopes = getattr(caller, "scopes", None)
    is_owner = getattr(caller, "is_owner", False)
    if scopes is None and isinstance(caller, dict):
        scopes = caller.get("scopes")
        is_owner = caller.get("is_owner", False)
    if _SCOPE not in set(scopes or ()):
        raise ContractValidationError(4002, "phone:specialist scope required")
    if not is_owner:
        raise ContractValidationError(4002, "owner required")


def _session_ref(params):
    sid = params.get("session_id")
    skey = params.get("session_key")
    if sid is not None and skey is not None and sid != skey:
        raise ContractValidationError(4001, "session_id and session_key conflict")
    ref = sid if sid is not None else skey
    if not isinstance(ref, str) or not ref:
        raise ContractValidationError(4001, "session_id or session_key is required")
    return ref


def _validated_title(raw):
    if not isinstance(raw, str):
        raise ContractValidationError(4001, "title must be a string")
    value = raw.strip()
    if not 1 <= len(value) <= 200:
        raise ContractValidationError(4001, "title must be 1..200 characters")
    return value

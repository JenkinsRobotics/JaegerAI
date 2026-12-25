import logging
import sqlite3

from ...contracts import ContractValidationError
from .phone_profiles import home_id, prepare_create, session_profile
from .phone_protocol import phone_params

_log = logging.getLogger(__name__)

_LIST_SAFE = frozenset({
    "limit", "offset", "title", "search", "include_hidden", "exact_title", "q",
    "scope", "picker", "query", "cursor", "workspace",
    "archived", "order", "min_messages", "source", "sources", "exclude_sources",
    "include_subagents", "include_children", "cwd_prefix", "full",
})


def prepare(directory, caller, method, params, device_id, default="default"):
    if not isinstance(params, dict):
        raise ContractValidationError(-32602, "Expected parameters")
    params = dict(params)
    supplied = params.get("profile") not in (None, "")
    sid = params.get("session_id")
    if sid is not None and (not isinstance(sid, str) or not sid.strip() or sid.strip() != sid):
        raise ContractValidationError(-32602, "Invalid session id")
    if method == "session.create":
        profile = directory.select(params, fallback=default)
        try:
            clean = prepare_create(params, profile, device_id)
        except ValueError as exc:
            raise ContractValidationError(-32602, "Invalid chat creation") from exc
        if params.get("title") == "Bot Chat":
            ensure_home(directory, caller, profile)
            return profile, dict(session_id=home_id(profile, directory.store), source="mobile")
        gs = clean.get("session_id")
        if gs and directory.store.get_session(gs):
            directory.require_session(caller, gs, profile)
        clean.pop("profile", None)
        return profile, clean
    if method.startswith("groups."):
        return default, phone_params(method, params, device_id=device_id)
    if (not supplied) and default == "default" and sid:
        row = directory.store.get_session(sid)
        if row is None:
            raise ContractValidationError(4004, "session not found")
        inferred = session_profile(row)
        if not inferred:
            raise ContractValidationError(4004, "session profile missing")
        profile = directory.select({"profile": inferred}, fallback=default)
    else:
        profile = directory.select(params, fallback=default)
    if method == "session.list":
        if set(params) - _LIST_SAFE - {"profile"}:
            raise ContractValidationError(-32602, "unsafe list filter")
        if sid:
            directory.require_session(caller, sid, profile)
    elif sid:
        directory.require_session(caller, sid, profile)
    params.pop("profile", None)
    return profile, phone_params(method, params, device_id=device_id)


def ensure_home(directory, caller, profile):
    store = directory.store
    hid = home_id(profile, directory.store)
    if profile == "default":
        store.main_chat_session()

    row = store.get_session(hid)
    if row is None:
        try:
            store.create_session(
                session_id=hid,
                title="Bot Chat",
                metadata=dict(kind="agent_chat", bot_id=profile),
            )
        except sqlite3.IntegrityError:
            # Another request created the home session concurrently; re-read it below.
            _log.debug("Home session %s already created concurrently", hid)
        row = store.get_session(hid)
        if row is None:
            raise ContractValidationError(4004, "home session missing")
    directory.require_session(caller, hid, profile)
    return row

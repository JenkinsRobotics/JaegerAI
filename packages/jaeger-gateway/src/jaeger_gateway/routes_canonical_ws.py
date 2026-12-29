"""Canonical bidirectional JSON-RPC WebSocket route (`/v1/rpc/ws`, `jaeger-gateway-v1`).

Dedicated chat/session/approval authority transport leaving Droid OS safety &
status on `/v1/ws` completely untouched. Enforces HTTP-equivalent per-method
authorization, strict approval session/generation verification, per-event
generation fidelity, and truthful attachment/model forwarding.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import logging

from typing import Any, Callable, Mapping

from aiohttp import WSMsgType, web

from .canonical_ws_events import SocketSubscriptions
from .canonical_ws_phone_rpc import (
    _phone_model_options,  # noqa: F401
    _record_group_member_reply,  # noqa: F401
    _relay_group_turn_reply,  # noqa: F401
)
from .canonical_ws_helpers import (
    CallerContext,
)
from .contracts import (
    CANONICAL_WS_PATH,
    PROTOCOL_VERSION,
    ContractValidationError,
    validate_event_payload,
)
from .tool_workspace import ToolWorkspace
from .coordinator import RunCoordinator
from .store import GatewayStore
from .stream import SessionEventHub
from .compat.hermes.phone_binding import prepare
from .compat.hermes.phone_directory import PhoneDirectory
from .compat.hermes.phone_profiles import home_id, session_profile
from .compat.hermes.phone_protocol import (PhoneSubscriptions, model_options,
                             strict_hermes_result)
from .compat.hermes.phone_transport import CHAT_WS, PHONE, PHONE_METHODS, PHONE_SESSIONS
from .compat.hermes.phone_api_state import PhoneBridgeState
from .compat.hermes.phone_ws_rpc_dispatch import (
    EXTENDED_PHONE_WS_METHODS,
    PHONE_BRIDGE_STATE_KEY,
    PHONE_EXECUTION_MODE_GETTER_KEY,
    PHONE_EXECUTION_MODE_SETTER_KEY,
    PHONE_INSTALL_ID_KEY,
    PHONE_MODEL_SELECTOR_KEY,
    PHONE_MODELS_PROVIDER_KEY,
    PHONE_RUNTIME_KEY,
    PHONE_ROUTING_PROVIDER_KEY,
    PHONE_ROUTING_UPDATER_KEY,
    PHONE_TOOLS_PROVIDER_KEY,
    PHONE_WORKSPACE_ROOT_KEY,
    dispatch_extended_phone_ws_rpc,
)

logger = logging.getLogger(__name__)


from .canonical_ws_authority import CanonicalRpcAuthority, _caller_from_request, _now_ms
from .canonical_ws_phone_rpc import _PhoneWsContext, _dispatch_group_send_turn, _phone_rpc

async def _canonical_ws(ctx, request: web.Request) -> web.WebSocketResponse:
    hub = ctx.hub
    authority = ctx.authority
    phone_rpc = ctx.phone_rpc
    directory = ctx.directory
    store = ctx.store
    app = ctx.app
    specialist_methods = ctx.specialist_methods
    phone = request.get(PHONE)
    # aiohttp's 4 MiB default closes the socket before a 6 MiB JPEG (about 8 MiB once base64-encoded)
    # can be admitted. WebKit also drops large sends when permessage-deflate is negotiated.
    ws = web.WebSocketResponse(
        heartbeat=20.0,
        protocols=("hermes-gateway-v1",) if phone else (),
        max_msg_size=12 * 1024 * 1024,
        compress=False,
    )
    await ws.prepare(request)
    caller = _caller_from_request(request)
    if phone and getattr(phone[0], "specialist_access", False):
        caller = CallerContext(caller.actor, caller.scopes | {"phone:specialist"}, caller.is_owner, False)
    subscriber = PhoneSubscriptions if phone else SocketSubscriptions
    subscriptions = subscriber(ws, hub, caller=caller, authority_epoch=authority.authority_epoch)

    ready_payload = validate_event_payload(
        "gateway.ready",
        {
            "protocol": PROTOCOL_VERSION,
            "instance_id": authority.instance_id,
            "authority_epoch": authority.authority_epoch,
            "gateway_version": authority._gateway_version,
            "capabilities": ["resumed_handshake", "server_requests", "generation_fencing"],
        },
    ).model_dump(mode="json", exclude_none=False)
    await subscriptions.send(
        {
            "jsonrpc": "2.0",
            "method": "event",
            "params": {
                "event": "gateway.ready",
                "seq": 0,
                "authority_epoch": authority.authority_epoch,
                "timestamp_ms": _now_ms(),
                "payload": ready_payload,
            },
        }
    )

    guard = asyncio.create_task(phone[0].guard(ws, phone[1])) if phone else None
    try:
        async for msg in ws:
            if msg.type == WSMsgType.ERROR:
                break
            if msg.type != WSMsgType.TEXT:
                continue
            req_id = ""
            try:
                frame = json.loads(msg.data)
                if not isinstance(frame, dict):
                    raise ContractValidationError(-32600, "JSON-RPC frame must be an object")
                raw_id = frame.get("id")
                # Native clients correlate numeric request IDs, including zero, by type.
                req_id = raw_id if phone and type(raw_id) in (int, float) else str(raw_id or "")
                method = str(frame.get("method") or "")
                params = frame.get("params") if frame.get("params") is not None else {}
                pending_subs: list[tuple[str, int]] = []
                if phone:
                    extended = method in specialist_methods and "phone:specialist" in caller.scopes
                    if method not in PHONE_METHODS and not extended:
                        raise ContractValidationError(4003, "Not available on the paired phone.")
                    try:
                        device_id = await phone[0].authenticated(phone[1])
                    except web.HTTPUnauthorized:
                        await ws.close(code=1008)
                        break
                    bound = request.query.get("profile")
                    if "phone:specialist" not in caller.scopes:
                        if bound not in (None, "", "default"):
                            raise ContractValidationError(4004, "Profile unavailable")
                        bound = "default"
                    if bound and isinstance(params, dict):
                        if params.get("profile") not in (None, "", bound):
                            raise ContractValidationError(4004, "Profile mismatch")
                        params = {**params, "profile": bound}
                    initial_model = None
                    if (method == "session.create" and isinstance(params, dict)
                            and params.get("model") is not None and caller.is_owner
                            and "phone:specialist" in caller.scopes):
                        from .compat.hermes.phone_catalog import parse_choice
                        try:
                            initial_model = parse_choice(await phone[0].model_inventory(), {
                                "value": params["model"], "provider": params.get("provider")})
                        except ValueError as exc:
                            raise ContractValidationError(4003, "Choose an available local model and provider.") from exc
                        params = {k: v for k, v in params.items() if k not in ("model", "provider")}
                    profile, params = prepare(directory, caller, method, params, device_id)
                    if initial_model:
                        params["model"] = initial_model
                    if profile != "default" and "phone:specialist" not in caller.scopes:
                        raise ContractValidationError(4003, "Profile unavailable on this pairing")
                    result = await phone_rpc(phone[0], device_id, method, params, caller, subscriptions, pending_subs, profile)
                    if subscriptions.hermes_wire and not subscriptions.jaeger_extensions:
                        result = strict_hermes_result(method, result)
                    if method in ("profiles.list", "session.list", "session.create", "session.resume", "session.active_list", "command.dispatch", "slash.exec"):
                        cnt = len(result.get("sessions") or result.get("profiles") or []) if isinstance(result, dict) else 0
                        logger.warning("[phone-ws] ok method=%s profile=%s pkeys=%s count=%d",
                                       method, profile, sorted(params.keys()) if isinstance(params, dict) else [], cnt)
                else:
                    if method in EXTENDED_PHONE_WS_METHODS:
                        _pstate = app.get(PHONE_BRIDGE_STATE_KEY) or PhoneBridgeState()
                        _ws_root = app.get(PHONE_WORKSPACE_ROOT_KEY) or Path.cwd()
                        _tprov = app.get(PHONE_TOOLS_PROVIDER_KEY)
                        _mprov = app.get(PHONE_MODELS_PROVIDER_KEY)
                        result = dispatch_extended_phone_ws_rpc(
                            method,
                            params,
                            store=store,
                            authority=authority,
                            caller=caller,
                            state=_pstate,
                            workspace_root=_ws_root,
                            tools_provider=_tprov if callable(_tprov) else None,
                            models_provider=_mprov if callable(_mprov) else None,
                            install_id=str(app.get(PHONE_INSTALL_ID_KEY) or ""),
                            runtime=app.get(PHONE_RUNTIME_KEY),
                            subscribe=lambda s, c, _ps=pending_subs: _ps.append((s, c)),
                        )
                        if method == "groups.send" and isinstance(result, Mapping) and isinstance(params, Mapping):
                            _dispatch_group_send_turn(
                                result,
                                params,
                                store=store,
                                authority=authority,
                                caller=caller,
                                pending=pending_subs,
                                state=_pstate,
                                subscriptions=subscriptions,
                                authority_gateway_id=str(app.get(PHONE_INSTALL_ID_KEY) or "jaeger-local"),
                            )
                    else:
                        result = authority.dispatch(method, params, lambda s, c, _ps=pending_subs: _ps.append((s, c)), caller=caller)
                await subscriptions.send({"jsonrpc": "2.0", "id": req_id, "result": result})
                for sub_sid, sub_cursor in pending_subs:
                    subscriptions.subscribe(sub_sid, sub_cursor)
            except ConnectionResetError:
                # A phone can leave Direct mode while a reply is in flight.
                # Sending a second RPC error on the closing socket also fails.
                break
            except json.JSONDecodeError as exc:
                await subscriptions.send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32700, "message": f"Invalid JSON: {exc.msg}"},
                    }
                )
            except ContractValidationError as exc:
                if phone:
                    logger.warning("[phone-ws] err method=%s code=%s msg=%s pkeys=%s",
                                   method, exc.code, str(exc), sorted(params.keys()) if isinstance(params, dict) else [])
                err_obj: dict[str, Any] = {"code": exc.code, "message": str(exc)}
                if exc.field_path:
                    err_obj["field_path"] = exc.field_path
                await subscriptions.send({"jsonrpc": "2.0", "id": req_id, "error": err_obj})
            except Exception as exc:
                logger.exception("Unhandled canonical WS RPC error for id=%s", req_id)
                await subscriptions.send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32603, "message": f"Internal error: {type(exc).__name__}"},
                    }
                )
    finally:
        if guard:
            guard.cancel()
            await asyncio.gather(guard, return_exceptions=True)
        await subscriptions.close()
    return ws


def register_canonical_ws_routes(
    app: web.Application,
    *,
    store: GatewayStore,
    coordinator: RunCoordinator,
    hub: SessionEventHub,
    runtime_info: Callable[[], Mapping[str, Any]] | None = None,
    approval_guard: Callable[[Mapping[str, Any], str], str | None] | None = None,
    on_approval_resolved: Callable[[str, str, str], None] | None = None,
    subsystem_supervisor: Any = None,
    extensions_provider: Callable[[], list[dict]] | None = None,
    agent_available: Callable[[str], bool] | None = None,
    tool_workspace: ToolWorkspace | None = None,
    routing_provider: Callable[[], Mapping[str, Any]] | None = None,
    routing_updater: Callable[[dict[str, Any]], Mapping[str, Any]] | None = None,
    model_selector: Callable[[str], Any] | None = None,
    execution_mode_getter: Callable[[], Any] | None = None,
    execution_mode_setter: Callable[..., Any] | None = None,
    gateway_version: str = "0.0.9",
) -> CanonicalRpcAuthority:
    """Mount `/v1/rpc/ws` canonical JSON-RPC WebSocket transport onto ``app``."""
    if routing_provider is not None:
        app[PHONE_ROUTING_PROVIDER_KEY] = routing_provider
    if routing_updater is not None:
        app[PHONE_ROUTING_UPDATER_KEY] = routing_updater
    if model_selector is not None:
        app[PHONE_MODEL_SELECTOR_KEY] = model_selector
    if execution_mode_getter is not None:
        app[PHONE_EXECUTION_MODE_GETTER_KEY] = execution_mode_getter
    if execution_mode_setter is not None:
        app[PHONE_EXECUTION_MODE_SETTER_KEY] = execution_mode_setter
    authority = CanonicalRpcAuthority(
        store=store,
        coordinator=coordinator,
        hub=hub,
        gateway_version=gateway_version,
        runtime_info=runtime_info,
        approval_guard=approval_guard,
        on_approval_resolved=on_approval_resolved,
        subsystem_supervisor=subsystem_supervisor,
        extensions_provider=extensions_provider,
        agent_available=agent_available,
        tool_workspace=tool_workspace,
    )

    def phone_model():
        info = runtime_info() if callable(runtime_info) else {}
        return str(info.get("model") or info.get("default_model") or "")

    directory = PhoneDirectory(store, authority, lambda: model_options(phone_model()))

    def phone_message_count(caller, session_id):
        page = authority.dispatch("session.history", {"session_id": session_id, "limit": 1},
                                  lambda _s, _c: None, caller=caller)
        return page["total"]

    specialist_methods = frozenset({"session.title", "session.archive", "config.set"})

    ctx = _PhoneWsContext(
        app=app, authority=authority, directory=directory, store=store, hub=hub,
        phone_model=phone_model, phone_message_count=phone_message_count,
        specialist_methods=specialist_methods,
    )
    async def phone_rpc(listener, device_id, method, params, caller, subscriptions, pending, profile):
        return await _phone_rpc(ctx, listener, device_id, method, params, caller, subscriptions, pending, profile)

    ctx.phone_rpc = phone_rpc

    async def canonical_ws(request: web.Request) -> web.WebSocketResponse:
        return await _canonical_ws(ctx, request)

    def phone_sessions(device_id: str, method: str, params: dict):
        caller = CallerContext("owner:phone:" + device_id, frozenset({"chat", "phone:approve"}), True, False)
        if method == "phone.home":
            profile = directory.select(params)
            hid = home_id(profile, store)
            info = model_options(phone_model())
            home = dict(model=info["model"], provider=info["provider"], chat=None)
            if profile == "default":
                # Same as the pre-profile behavior: the default home is the stable main chat,
                # created on first lookup so profiles report canonical_session.
                store.main_chat_session()
            row = store.get_session(hid)
            if row and authority._check_session_visible(caller, hid) and session_profile(row) == profile:
                directory.require_session(caller, hid, profile)
                handle = authority._session_handle(row, caller=caller)
                if not handle["archived"]:
                    home["chat"] = dict(handle, message_count=phone_message_count(caller, hid))
            return home
        if method not in ("session.list", "session.history", "session.resume"):
            raise ContractValidationError(4003, "Only chat history is available.")
        profile, params = prepare(directory, caller, method, params, device_id)
        if method == "session.list":
            return directory.listing(caller, profile, params)
        result = authority.dispatch(method, params, lambda _sid, _cursor: None, caller=caller)
        return {**result, "profile": profile}

    phone_sessions.directory = directory
    app[PHONE_SESSIONS] = phone_sessions
    app[CHAT_WS] = canonical_ws
    app.router.add_get(CANONICAL_WS_PATH, canonical_ws)
    return authority


__all__ = ["CallerContext", "CanonicalRpcAuthority", "register_canonical_ws_routes"]

__all__ = ["CanonicalRpcAuthority", "register_canonical_ws_routes"]

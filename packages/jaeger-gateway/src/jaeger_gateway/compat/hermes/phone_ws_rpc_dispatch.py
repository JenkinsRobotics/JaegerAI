"""Unified router for Jaeger's extended phone WebSocket JSON-RPC methods."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

from aiohttp import web

from .phone_api_state import PhoneBridgeState
from .phone_ws_rpc_groups_ops import handle_groups_ws_rpc, handle_ops_and_interaction_ws_rpc
from .phone_ws_rpc_groups_relay import BOT_RELAY_WS_METHODS, handle_bot_relay_ws_rpc
from .phone_ws_rpc_media_sys import (
    POLICY_BLOCKED_WS_METHODS,
    UNSUPPORTED_WS_METHODS,
    handle_media_and_attachments_ws_rpc,
    handle_system_and_misc_ws_rpc,
)
from .phone_ws_rpc_parity import (
    PARITY_JAEGER_WS_METHODS,
    PARITY_UNSUPPORTED_BILLING_METHODS,
    handle_parity_ws_rpc,
    merge_live_mcp_servers,
)
from .phone_ws_rpc_phone_actions import (
    LIVE_PROBE_AND_ACTION_WS_METHODS,
    handle_phone_actions_and_probes_ws_rpc,
)
from .phone_ws_rpc_sessions import handle_profiles_projects_rollback_ws_rpc, handle_session_ws_rpc

PHONE_BRIDGE_STATE_KEY = web.AppKey("phone_bridge_state", PhoneBridgeState)
PHONE_WORKSPACE_ROOT_KEY = web.AppKey("phone_workspace_root", Path)
PHONE_TOOLS_PROVIDER_KEY = web.AppKey("phone_tools_provider", object)
PHONE_MODELS_PROVIDER_KEY = web.AppKey("phone_models_provider", object)
PHONE_REQUIRE_AUTH_KEY = web.AppKey("phone_require_auth", object)
PHONE_INSTALL_ID_KEY = web.AppKey("phone_install_id", str)
PHONE_ROUTING_PROVIDER_KEY = web.AppKey("phone_routing_provider", object)
PHONE_ROUTING_UPDATER_KEY = web.AppKey("phone_routing_updater", object)
PHONE_MODEL_SELECTOR_KEY = web.AppKey("phone_model_selector", object)
PHONE_EXECUTION_MODE_GETTER_KEY = web.AppKey("phone_execution_mode_getter", object)
PHONE_EXECUTION_MODE_SETTER_KEY = web.AppKey("phone_execution_mode_setter", object)
PHONE_RUNTIME_KEY = web.AppKey("phone_runtime", object)

JAEGER_BACKED_WS_METHODS: frozenset[str] = frozenset({
    # Sessions extended (19)
    "session.status", "session.most_recent", "session.save", "session.set_hidden",
    "session.transcript",
    "session.cwd.set", "session.workspace.move", "session.events.stats",
    "session.context_breakdown", "session.branch", "session.branch_stored",
    "session.branch_whole", "session.interrupt", "session.control", "session.compress",
    "session.undo", "session.foreign.list", "session.foreign.preview", "session.foreign.import",
    # Profiles (5)
    "profiles.describe", "profiles.create", "profiles.configure", "profiles.get_asset", "profiles.set_asset",
    # Projects (9)
    "projects.create", "projects.get", "projects.archive", "projects.delete", "projects.set_active",
    "projects.for_cwd", "projects.project_sessions", "projects.discover_repos", "projects.record_repos",
    # Rollback (2)
    "rollback.diff", "rollback.restore",
    # Groups (20) & Bot Relay (4)
    "groups.capabilities", "groups.list",
    "groups.list_all", "groups.create", "groups.get", "groups.state", "groups.disband", "groups.members.update",
    "groups.send", "groups.stop", "groups.continue", "groups.retry", "groups.discard",
    "groups.approve", "groups.promote", "groups.attachment.upload", "groups.attachment.download",
    "groups.peer.invite", "groups.peer.register", "groups.peer.revoke",
    "bot_relay.deliver", "bot_relay.outbox.drain", "bot_relay.reply", "bot_relay.roster.sync",
    # Config / Skills / Tools / Cron / Plugins / MCP (11)
    "config.show", "config.set", "skills.manage", "skills.reload", "tools.show", "tools.configure",
    "cron.manage", "reload.mcp", "mcp.catalog", "plugins.catalog.lookup", "plugins.manage",
    # Completions / Commands / Approvals / Prompts / Messages (10)
    "complete.path", "complete.slash", "command.resolve", "command.dispatch",
    "approval.pending", "approval.received", "prompt.background", "prompt.btw",
    "message.react", "request.answer",
    # Attachments & Media (11)
    "file.attach", "pdf.attach", "media.attach", "media.attach_bytes",
    "image.attach", "image.attach_bytes", "image.detach", "image.render",
    "paste.collapse", "clipboard.paste", "input.detect_drop",
    # System / Facts / Setup / i18n / Subagents / Spawn Tree / Terminal / Connectors / Onboarding / Display leases (31)
    "machine.facts", "project.facts", "system.battery", "i18n.languages", "i18n.catalog",
    "setup.status", "setup.runtime_check", "verification.status", "client.activity",
    "delegation.pause", "insights.get", "learning.frames",
    "subagent.list", "subagent.roster", "subagent.tail", "subagent.steer", "subagent.interrupt",
    "handoff.request", "handoff.state", "handoff.fail",
    "connection.respond", "process.kill", "image.generate",
    "spawn_tree.list", "spawn_tree.load", "spawn_tree.save",
    "terminal.resize", "bot_delivery.list",
    "onboarding.state", "onboarding.skip", "onboarding.set_run", "onboarding.start",
    "display.lease.acquire", "display.lease.release",
    "connectors.list", "connectors.catalog", "connectors.tools",
    "connectors.policy.get", "connectors.policy.set",
    "connectors.accounts.rename", "connectors.accounts.remove",
    "connectors.operation.status", "connectors.operation.wake",
}) | BOT_RELAY_WS_METHODS | PARITY_JAEGER_WS_METHODS | LIVE_PROBE_AND_ACTION_WS_METHODS

EXTENDED_PHONE_WS_METHODS: frozenset[str] = (
    JAEGER_BACKED_WS_METHODS
    | PARITY_UNSUPPORTED_BILLING_METHODS
    | POLICY_BLOCKED_WS_METHODS
    | UNSUPPORTED_WS_METHODS
)


def dispatch_extended_phone_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
    tools_provider: Callable[[], dict[str, Any]] | None = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    install_id: str = "",
    execution_mode_setter: Callable[..., Any] | None = None,
    projects_repo: Any = None,
    core_groups: Any = None,
    runtime: Any = None,
    mcp_manager: Any = None,
    subscribe: Callable[[str, int], None] | None = None,
) -> dict[str, Any] | None:
    """Dispatch an extended phone WS RPC method; returns None if not handled here."""
    if method not in EXTENDED_PHONE_WS_METHODS:
        return None
    p = params if isinstance(params, Mapping) else {}
    effective_exec_setter = (
        execution_mode_setter
        if callable(execution_mode_setter)
        else (
            (getattr(runtime, "set_execution_mode", None) or getattr(runtime, "_set_execution_mode", None))
            if runtime is not None
            else None
        )
    )
    effective_mcp = (
        mcp_manager
        if mcp_manager is not None
        else (getattr(runtime, "mcp", None) if runtime is not None else None)
    )
    res = handle_session_ws_rpc(method, p, store=store, authority=authority, caller=caller, state=state, workspace_root=workspace_root)
    if res is not None:
        return res
    res = handle_profiles_projects_rollback_ws_rpc(
        method, p, store=store, state=state, workspace_root=workspace_root, caller=caller, projects_repo=projects_repo,
    )
    if res is not None:
        return res
    auth_id = (
        str(install_id).strip()
        or (str(store.phone_install_id()) if store is not None and hasattr(store, "phone_install_id") else "")
        or str(getattr(authority, "instance_id", "") or "jaeger-local")
    )
    res = handle_groups_ws_rpc(
        method, p, state=state, workspace_root=workspace_root, authority_gateway_id=auth_id, store=store, core_groups=core_groups,
    )
    if res is not None:
        return res
    if method in BOT_RELAY_WS_METHODS:
        res = handle_bot_relay_ws_rpc(
            method, p, store=store, authority=authority, caller=caller, state=state, workspace_root=workspace_root,
        )
        if res is not None:
            return res
    res = handle_ops_and_interaction_ws_rpc(
        method,
        p,
        store=store,
        authority=authority,
        caller=caller,
        state=state,
        workspace_root=workspace_root,
        tools_provider=tools_provider,
        models_provider=models_provider,
        execution_mode_setter=effective_exec_setter,
        runtime=runtime,
        subscribe=subscribe,
    )
    if res is not None:
        return res
    res = handle_media_and_attachments_ws_rpc(method, p, state=state, workspace_root=workspace_root)
    if res is not None:
        return res
    if method == "mcp.servers.list" and effective_mcp is not None:
        return {"servers": merge_live_mcp_servers(state, effective_mcp)}
    res = handle_phone_actions_and_probes_ws_rpc(
        method,
        p,
        store=store,
        state=state,
        tools_provider=tools_provider,
        models_provider=models_provider,
        runtime=runtime,
        authority=authority,
        caller=caller,
        subscribe=subscribe,
    )
    if res is not None:
        return res
    res = handle_parity_ws_rpc(
        method,
        p,
        store=store,
        authority=authority,
        caller=caller,
        state=state,
        workspace_root=workspace_root,
        tools_provider=tools_provider,
        models_provider=models_provider,
        authority_gateway_id=auth_id,
        mcp_manager=effective_mcp,
    )
    if res is not None:
        return res
    return handle_system_and_misc_ws_rpc(method, p, store=store, authority=authority, caller=caller, state=state, workspace_root=workspace_root)

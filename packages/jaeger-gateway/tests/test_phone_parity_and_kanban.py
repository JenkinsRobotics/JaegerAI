"""Behavior tests for Wave 4A: 39 parity WS RPC methods and 46 Kanban HTTP routes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.phone_api_kanban import register_phone_kanban_routes
from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.phone_ws_rpc_dispatch import EXTENDED_PHONE_WS_METHODS, dispatch_extended_phone_ws_rpc


def test_parity_ws_rpc_covers_all_39_methods(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    expected_39 = [
        "agents.list", "billing.auto_reload", "billing.charge", "billing.charge_status",
        "billing.keep_going_on_credits", "groups.context", "groups.demote", "groups.log",
        "groups.rename", "groups.replica_state", "groups.replicate", "learning.delete",
        "learning.detail", "learning.edit", "mcp.servers.add", "mcp.servers.oauth.callback",
        "mcp.servers.oauth.cancel", "mcp.servers.oauth.poll", "mcp.servers.oauth.start",
        "mcp.servers.remove", "mcp.servers.set_api_key", "mcp.servers.status", "mcp.servers.test",
        "plugins.list", "process.stop", "projects.add_folder", "projects.remove_folder",
        "projects.set_primary", "projects.update", "reload.env", "session.redirect",
        "session.steer", "subscription.change", "subscription.resume", "subscription.state",
        "subscription.upgrade", "tools.list", "toolsets.list", "usage.bars",
    ]
    for m in expected_39:
        assert m in EXTENDED_PHONE_WS_METHODS, f"Missing WS RPC: {m}"

    tools_fn = lambda: {"tools": [{"name": "read_file", "category": "files"}, {"name": "shell", "category": "exec"}]}
    res_agents = dispatch_extended_phone_ws_rpc("agents.list", {}, store=None, authority=None, caller=None, state=state, workspace_root=tmp_path, tools_provider=tools_fn)
    assert res_agents is not None and res_agents["agents"][0]["id"] == "jaeger"

    res_tools = dispatch_extended_phone_ws_rpc("tools.list", {}, store=None, authority=None, caller=None, state=state, workspace_root=tmp_path, tools_provider=tools_fn)
    assert res_tools is not None and res_tools["count"] == 2

    res_add = dispatch_extended_phone_ws_rpc("mcp.servers.add", {"name": "ctx7", "command": "npx"}, store=None, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert res_add is not None and res_add["ok"] is True
    res_status = dispatch_extended_phone_ws_rpc("mcp.servers.status", {}, store=None, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert res_status is not None and res_status["count"] == 1

    res_bill = dispatch_extended_phone_ws_rpc("billing.charge", {}, store=None, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert res_bill is not None and res_bill["unsupported"] is True

    with patch("jaeger_gateway.phone_ws_rpc_parity.discover_cli_subscription_models", return_value=[
        {"id": "codex:gpt-6-sol", "provider": "codex", "label": "ChatGPT", "provider_usage": {"remaining_percent": 77.0, "resets_at": "2026-12-27T00:00:00Z"}},
    ]):
        res_bars = dispatch_extended_phone_ws_rpc("usage.bars", {}, store=None, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert res_bars is not None and res_bars["bars"][0]["remaining_percent"] == 77.0


@pytest.mark.asyncio
async def test_kanban_routes_crud_and_auth_enforcement(tmp_path: Path) -> None:
    app = web.Application()

    async def require_auth(req: web.Request):
        if req.headers.get("Authorization") != "Bearer test-tok":
            raise web.HTTPUnauthorized()
        return {"ok": True}

    register_phone_kanban_routes(app, require_auth=require_auth, state_dir=tmp_path)
    async with TestClient(TestServer(app)) as client:
        # Unauthenticated request fails closed.
        r0 = await client.get("/api/plugins/kanban/board")
        assert r0.status == 401

        hdr = {"Authorization": "Bearer test-tok"}
        r1 = await client.post("/api/plugins/kanban/tasks", json={"title": "Ship 0.0.9"}, headers=hdr)
        assert r1.status == 201
        tid = (await r1.json())["task"]["id"]

        r2 = await client.patch(f"/api/plugins/kanban/tasks/{tid}", json={"status": "in_progress"}, headers=hdr)
        assert r2.status == 200
        assert (await r2.json())["task"]["status"] == "in_progress"

        r3 = await client.post(f"/api/plugins/kanban/tasks/{tid}/comments", json={"body": "Verified"}, headers=hdr)
        assert r3.status == 201

        r4 = await client.get("/api/plugins/kanban/stats", headers=hdr)
        assert (await r4.json())["by_status"]["in_progress"] == 1

        r5 = await client.delete(f"/api/plugins/kanban/tasks/{tid}", headers=hdr)
        assert r5.status == 200


def test_chat_read_live_state_and_history_page_defaults(tmp_path: Path) -> None:
    from jaeger_gateway.phone_protocol import SUPPORTED_SERVER_REQUESTS, chat_read, phone_probe, post_rpc_push_event
    from jaeger_gateway.store import GatewayStore

    (tmp_path / "skills" / "my-skill").mkdir(parents=True)
    state = PhoneBridgeState(tmp_path)
    state.set_section("config", {"theme": "dark", "api_key": "must_never_leak"})
    state.set_section("checkpoints", {"cp1": {"summary": "snap"}})
    state.set_section("session_control", {"s1": {"goal": "verify", "locked": True}})
    store = GatewayStore(tmp_path / "gw.sqlite3")
    sess = store.create_session(title="Live Chat")
    sid = str(sess["session_id"])

    # history_page works with default keyword arguments (prevents 9 WS RPC TypeErrors)
    page = store.history_page(sid, limit=10)
    assert isinstance(page, dict) and "messages" in page

    cat = chat_read("commands.catalog", {}, "codex:gpt-6-sol", state=state, store=store, workspace_root=tmp_path)
    assert "/status" in cat["commands"] and "my-skill" in cat["skills"]

    full_cfg = chat_read("config.get", {"key": "full"}, "codex:gpt-6-sol", state=state)
    assert full_cfg["config"]["theme"] == "dark"
    assert "api_key" not in full_cfg["config"]

    rb = chat_read("rollback.list", {}, "codex:gpt-6-sol", state=state)
    assert rb["enabled"] is True and len(rb["checkpoints"]) == 1

    ctrl = chat_read("session.control.read", {"session_id": "s1"}, "codex:gpt-6-sol", state=state)
    assert ctrl["control"]["goal"] == "verify" and ctrl["control"]["locked"] is True

    caps = phone_probe("client.capabilities")
    assert caps["server_requests"] == list(SUPPORTED_SERVER_REQUESTS)
    assert post_rpc_push_event("skills.reload", {"count": 1}, {}) == ("skills.changed", {"action": "skills.reload", "count": 1})

    # Fast models_provider path avoids blocking CLI discovery on WS loop
    res_sub = dispatch_extended_phone_ws_rpc(
        "subscription.state",
        {},
        store=store,
        authority=None,
        caller=None,
        state=state,
        workspace_root=tmp_path,
        models_provider=lambda: {
            "models": [{"id": "codex:gpt-6-sol", "provider": "codex", "provider_label": "ChatGPT", "provider_usage": {"remaining_percent": 82.0}}]
        },
    )
    assert res_sub is not None and res_sub["active"] is True and res_sub["buckets"][0]["remaining_percent"] == 82.0


def test_hermes_openrpc_contract_bugfixes(tmp_path: Path) -> None:
    """Guard real contract and crash bugs uncovered by auditing against Hermes OpenRPC schemas."""
    from jaeger_gateway.contracts import ContractValidationError
    from jaeger_gateway.phone_protocol import phone_result
    from jaeger_gateway.phone_transport import PhoneListener
    from jaeger_gateway.store import GatewayStore

    state = PhoneBridgeState(tmp_path)
    store = GatewayStore(tmp_path / "gw.sqlite3")
    sess = store.create_session(title="OpenRPC Parity")
    sid = str(sess["session_id"])

    # 1. tools.show works when tools_provider returns a list[dict] (previously returned 0 tools)
    list_tools_fn = lambda: [{"name": "read_file", "description": "Read a file"}, {"name": "shell", "description": "Run cmd"}]
    tshow = dispatch_extended_phone_ws_rpc(
        "tools.show", {}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path, tools_provider=list_tools_fn
    )
    assert tshow is not None and tshow["count"] == 2 and tshow["total"] == 2
    assert tshow["sections"][0]["tools"][0]["description"] == "Read a file"

    # 2. command.resolve with empty command raises 4001 instead of IndexError crash
    with pytest.raises(ContractValidationError) as exc_info:
        dispatch_extended_phone_ws_rpc("command.resolve", {}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert exc_info.value.code == 4001

    cdisp = dispatch_extended_phone_ws_rpc(
        "command.dispatch", {"command": "/help"}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path
    )
    assert cdisp is not None and cdisp["type"] == "exec"

    # 3. mcp.servers.* normalizes env to list[str], tools to int, source to config|plugin
    state.set_section("mcp_servers", {"ctx7": {"name": "ctx7", "command": "npx", "env": {"API_TOKEN": "hidden"}, "tools": ["a", "b"]}})
    mstat = dispatch_extended_phone_ws_rpc("mcp.servers.status", {}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert mstat is not None
    srv = mstat["servers"][0]
    assert srv["env"] == ["API_TOKEN"] and srv["tools"] == 2 and srv["source"] == "config"

    mpoll = dispatch_extended_phone_ws_rpc("mcp.servers.oauth.poll", {"flow_id": "missing"}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert mpoll is not None and mpoll["status"] == "error"

    # 4. profiles.configure returns boolean section map & profiles.describe returns ProfileModelPin dict
    pconf = dispatch_extended_phone_ws_rpc(
        "profiles.configure", {"profile": "default", "model": "codex:gpt-6-sol"}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path
    )
    assert pconf is not None and pconf["applied"] == {"model": True}
    pdesc = dispatch_extended_phone_ws_rpc(
        "profiles.describe", {"profile": "default"}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path
    )
    assert pdesc is not None and pdesc["model"] == {"provider": "codex", "default": "gpt-6-sol"}

    # 5. connectors.policy.*, display.lease.acquire, i18n.* match OpenRPC enums
    cpol = dispatch_extended_phone_ws_rpc("connectors.policy.get", {}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert cpol is not None and cpol["effective"]["mode"] == "unrestricted" and cpol["layers"][0]["kind"] == "member"
    dlease = dispatch_extended_phone_ws_rpc("display.lease.acquire", {"holder": "phone"}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert dlease is not None and dlease["lease"]["holder"] == "human"
    ilang = dispatch_extended_phone_ws_rpc("i18n.languages", {}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert ilang is not None and set(ilang["languages"][0]["surfaces"]) <= {"core", "tui", "desktop"}

    # 6. session.interrupt returns status="interrupted", phone_result session.resume sets queued=None (not [])
    s_int = dispatch_extended_phone_ws_rpc("session.interrupt", {"session_id": sid}, store=store, authority=None, caller=None, state=state, workspace_root=tmp_path)
    assert s_int is not None and s_int["status"] == "interrupted"
    resumed = phone_result("session.resume", {"handle": {"session_id": sid, "title": "T", "execution_state": "idle", "created_at": "2026-01-01T00:00:00Z"}, "messages": [], "queued": []}, hermes_wire=True)
    assert resumed.get("queued") is None and resumed["info"]["desktop_protocol"] == "2"

    # 7. PhoneListener._as_epoch converts ISO timestamps to float epoch seconds
    assert PhoneListener._as_epoch("2026-12-22T00:00:00Z") > 1_700_000_000.0
    assert PhoneListener._as_epoch("not-a-date") == 0.0

    # 8. groups.peer.register returns registered=True and target_install_id for Hermes Desktop/iOS receipt check
    preg = dispatch_extended_phone_ws_rpc(
        "groups.peer.register",
        {
            "room_id": "room_1",
            "member_id": "hermes",
            "target_url": "http://127.0.0.1:9120",
            "target_profile": "default",
            "grant": "tok.sig",
            "catalog": {"installation_id": "install:hermes-1"},
        },
        store=store,
        authority=None,
        caller=None,
        state=state,
        workspace_root=tmp_path,
    )
    assert preg is not None and preg["registered"] is True and preg["target_install_id"] == "install:hermes-1"


def test_session_redirect_rejects_when_idle_and_dispatches_with_generation_when_active(tmp_path: Path) -> None:
    from jaeger_gateway.store import GatewayStore

    state = PhoneBridgeState(tmp_path)
    store = GatewayStore(tmp_path / "gw.sqlite3")
    sess = store.create_session(title="Redirect Test")
    sid = str(sess["session_id"])

    dispatched_calls: list[tuple[str, dict]] = []

    class _Coord:
        def __init__(self, gen: int) -> None:
            self.gen = gen

        def active_generation(self, _sid: str) -> int:
            return self.gen

    class _Auth:
        authority_epoch = 7

        def __init__(self, gen: int) -> None:
            self._coordinator = _Coord(gen)

        def dispatch(self, method: str, params: dict, _sub, caller=None):
            dispatched_calls.append((method, dict(params)))
            return {"ok": True, "session_id": params["session_id"], "execution_generation": params["execution_generation"]}

    # 1. Idle session -> MUST return status="rejected" (Hermes contract) and NOT silently swallow into session_steers!
    idle_res = dispatch_extended_phone_ws_rpc(
        "session.redirect",
        {"session_id": sid, "message": "Did you get stuck?"},
        store=store,
        authority=_Auth(0),
        caller=None,
        state=state,
        workspace_root=tmp_path,
    )
    assert idle_res is not None
    assert idle_res["status"] == "rejected"
    assert idle_res["steered"] is False
    assert idle_res["dispatched"] is False
    assert not (state.data.get("session_steers") or {}).get(sid)

    # 2. Active session -> MUST dispatch prompt.steer with active execution_generation!
    live_res = dispatch_extended_phone_ws_rpc(
        "session.redirect",
        {"session_id": sid, "message": "Switch focus"},
        store=store,
        authority=_Auth(3),
        caller=None,
        state=state,
        workspace_root=tmp_path,
    )
    assert live_res is not None
    assert live_res["status"] == "redirected"
    assert live_res["steered"] is True
    assert live_res["dispatched"] is True
    assert dispatched_calls == [("prompt.steer", {"session_id": sid, "text": "Switch focus", "execution_generation": 3})]

    # 3. Gateway restart recovery MUST expire orphaned in-flight tool approvals so sessions return to idle!
    a_tool = store.create_approval(sid, "mail_move", "Move email", execution_generation=2)
    a_sched = store.create_approval(sid, "schedule-proposal", '{"prompt": "keep"}', execution_generation=2)
    store.recover_interrupted_runs()
    remaining = store.list_pending_approvals(session_id=sid)
    assert [r["approval_id"] for r in remaining] == [a_sched["approval_id"]]
    expired = store.get_approval(a_tool["approval_id"])
    assert expired is not None and expired["status"] == "expired" and expired["note"] == "gateway_restarted"



"""Behavior tests for iOS Group Chat enablement, bot_relay.*, live probes, and slash/voice/wake RPCs."""
from __future__ import annotations

from pathlib import Path

from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.phone_ws_rpc_dispatch import dispatch_extended_phone_ws_rpc


def _rpc(method: str, params: dict, *, state: PhoneBridgeState, ws: Path, tools_provider=None) -> dict:
    res = dispatch_extended_phone_ws_rpc(
        method,
        params,
        store=None,
        authority=None,
        caller=None,
        state=state,
        workspace_root=ws,
        tools_provider=tools_provider,
    )
    assert res is not None, f"Unhandled method: {method}"
    return res


def test_ios_group_chats_capabilities_create_list_send_and_peer_invite(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    caps = _rpc("groups.capabilities", {"profile": "default"}, state=state, ws=tmp_path)
    assert caps["driver"] is True
    assert caps["persistent_process"] is True
    assert caps["room_link"]["enabled"] is True
    assert "default" in caps["seatable_profiles"]
    assert "groups.peer.invite" in caps["methods"]

    created = _rpc(
        "groups.create",
        {"room_id": "room_team_1", "name": "Hermes + Jaeger", "members": [{"profile": "default", "handle": "jaeger"}]},
        state=state,
        ws=tmp_path,
    )
    assert created["ok"] is True
    assert created["room"]["room_id"] == "room_team_1"
    assert created["room"]["members"][0]["profile"] == "default"

    listed = _rpc("groups.list", {}, state=state, ws=tmp_path)
    assert len(listed["rooms"]) == 1
    assert listed["rooms"][0]["room_id"] == "room_team_1"

    sent = _rpc("groups.send", {"room_id": "room_team_1", "text": "Hello group!"}, state=state, ws=tmp_path)
    assert sent["ok"] is True
    assert sent["seq"] == 1
    assert sent["room"]["latest_seq"] == 1

    inv = _rpc("groups.peer.invite", {"room_id": "room_team_1", "profile": "default"}, state=state, ws=tmp_path)
    assert inv["ok"] is True
    assert inv["grant"].startswith("jg1.")
    assert inv["catalog"]["persistent_process"] is True


def test_bot_relay_and_live_probes_and_phone_actions(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    # 1. bot_relay.*
    synced = _rpc("bot_relay.roster.sync", {"agents": [{"handle": "hermes", "profile": "default"}]}, state=state, ws=tmp_path)
    assert synced["count"] == 1
    delivered = _rpc("bot_relay.deliver", {"id": "dlv_1", "profile": "default", "message": "Hi Jaeger", "from_handle": "hermes"}, state=state, ws=tmp_path)
    assert delivered["status"] == "admitted"
    assert delivered["delivery_id"] == "dlv_1"
    assert delivered["admission_id"]
    replied = _rpc("bot_relay.reply", {"id": "dlv_1", "reply": "Got it!"}, state=state, ws=tmp_path)
    assert replied["ok"] is True
    drained = _rpc("bot_relay.outbox.drain", {}, state=state, ws=tmp_path)
    assert drained == {"envelopes": []}

    # 2. Live probes read real persisted state
    _rpc("mcp.servers.add", {"name": "context7", "command": "npx context7"}, state=state, ws=tmp_path)
    mcp_list = _rpc("mcp.servers.list", {}, state=state, ws=tmp_path)
    assert [s["name"] for s in mcp_list["servers"]] == ["context7"]
    _rpc("projects.add_folder", {"project_id": "jaeger", "folder": str(tmp_path)}, state=state, ws=tmp_path)
    _rpc("projects.set_primary", {"project_id": "jaeger"}, state=state, ws=tmp_path)
    projs = _rpc("projects.list", {}, state=state, ws=tmp_path)
    assert projs["active_id"] == "jaeger"
    assert len(projs["projects"]) == 1
    assert _rpc("delegation.status", {}, state=state, ws=tmp_path)["max_concurrent_children"] >= 1

    # 3. slash.exec, voice.*, wake.*
    sl = _rpc("slash.exec", {"command": "/status"}, state=state, ws=tmp_path)
    assert sl["ok"] is True and "JaegerAI" in sl["output"]
    v1 = _rpc("voice.toggle", {"enabled": True}, state=state, ws=tmp_path)
    assert v1["enabled"] is True
    v2 = _rpc("voice.tts", {"text": "Hello Matthew"}, state=state, ws=tmp_path)
    assert v2["queued"] is True and v2["chars"] == 13
    w1 = _rpc("wake.start", {}, state=state, ws=tmp_path)
    assert w1["running"] is True and w1["status"] == "listening"
    w2 = _rpc("wake.feed", {}, state=state, ws=tmp_path)
    assert w2["frames_fed"] == 1
    w3 = _rpc("wake.stop", {}, state=state, ws=tmp_path)
    assert w3["running"] is False

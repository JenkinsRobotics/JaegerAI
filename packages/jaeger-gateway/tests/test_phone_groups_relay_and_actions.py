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
    assert caps["protocol_version"] == 2
    assert caps["authority_gateway_id"].startswith("install:")
    assert caps["room_link"]["catalog"]["protocol_versions"] == [2]
    assert "peer_renewal_horizon" in caps["features"]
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

    inv = _rpc(
        "groups.peer.invite",
        {
            "room_id": "room_team_1",
            "home_install_id": "hermes-home-1",
            "authority_gateway_id": "hermes-home-1",
            "authority_epoch": 2,
            "member_id": "jaeger",
            "profile": "default",
        },
        state=state,
        ws=tmp_path,
    )
    assert inv["ok"] is True
    assert "." in inv["grant"]
    assert inv["catalog"]["link_modes"] == ["direct"]
    assert set(inv["endpoint"].keys()) == {"available", "url", "transport_security"}
    assert "bot_room" in inv["catalog"]["execution_policy"]["enabled_toolsets"]


def test_roomlink_catalog_and_peer_http_flow(tmp_path: Path) -> None:
    import asyncio
    import os
    import sys
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.phone_api_roomlink import register_phone_roomlink_routes
    from jaeger_gateway.phone_ws_rpc_groups_relay import build_groups_capabilities, mint_room_invite_grant

    state = PhoneBridgeState(tmp_path)
    caps = build_groups_capabilities(authority_gateway_id="jaeger-studio-1", profile="default")
    inv = mint_room_invite_grant(
        state,
        room_id="room_cross_1",
        home_install_id="hermes-home-1",
        authority_gateway_id="hermes-home-1",
        authority_epoch=3,
        member_id="jaeger",
        target_install_id="jaeger-studio-1",
        profile="default",
    )

    # Validate bit-for-bit against Hermes's real GatewayRoomCatalog & room_grant_matches_scope when available.
    hermes_src = os.environ.get("HERMES_CONTRACT_SOURCE")
    if hermes_src:
        if hermes_src not in sys.path:
            sys.path.insert(0, hermes_src)
        from gateway.hosted_room_peer import GatewayRoomCatalog, room_grant_matches_scope

        parsed_cat = GatewayRoomCatalog.from_mapping(caps["room_link"]["catalog"])
        assert parsed_cat.installation_id == "install:jaeger-studio-1"
        assert parsed_cat.protocol_versions == (2,)
        assert parsed_cat.link_modes == ("direct",)
        assert room_grant_matches_scope(
            inv["grant"],
            room_id="room_cross_1",
            member_id="jaeger",
            home_install_id="hermes-home-1",
            authority_gateway_id="hermes-home-1",
            authority_epoch=3,
        )

    async def _run() -> None:
        app = web.Application()
        async def _allow(_req):
            return {"actor": "owner"}
        register_phone_roomlink_routes(
            app,
            state=state,
            install_id="jaeger-studio-1",
            require_auth=_allow,
            turn_runner=lambda prompt: f"Jaeger heard: {prompt}",
        )
        async with TestClient(TestServer(app)) as client:
            hdrs = {"Authorization": f"HermesRoom {inv['grant']}"}
            # 1. Probe /v1/room-members/capabilities
            r_cap = await client.get("/v1/room-members/capabilities", headers=hdrs)
            assert r_cap.status == 200
            cap_body = await r_cap.json()
            assert cap_body["room_id"] == "room_cross_1"
            assert cap_body["authority_epoch"] == 3
            assert cap_body["catalog"]["catalog_digest"] == inv["catalog"]["catalog_digest"]

            # 2. Dispatch turn via POST /v1/runs + idempotent replay
            body = {"input": "Hello from Hermes group!", "hosted_room_dispatch": {"task_id": "t1", "execution_generation": 1}}
            r_run = await client.post("/v1/runs", headers={**hdrs, "Idempotency-Key": "room:t1:1"}, json=body)
            assert r_run.status == 202
            run_data = await r_run.json()
            rid = run_data["run_id"]

            r_replay = await client.post("/v1/runs", headers={**hdrs, "Idempotency-Key": "room:t1:1"}, json=body)
            assert (await r_replay.json())["replayed"] is True

            # 3. Poll GET /v1/runs/{run_id} until completed
            for _ in range(30):
                r_poll = await client.get(f"/v1/runs/{rid}", headers=hdrs)
                assert r_poll.status == 200
                st = await r_poll.json()
                if st["status"] == "completed":
                    assert st["output"].startswith("Jaeger heard:")
                    assert "Hello from Hermes group!" in st["output"]
                    break
                await asyncio.sleep(0.05)
            else:
                raise AssertionError("RoomLink run did not complete")

            # 4. Revoke grant -> subsequent probe rejected with 401
            r_rev = await client.post("/v1/room-members/grants/revoke", headers=hdrs, json={})
            assert r_rev.status == 200
            r_after = await client.get("/v1/room-members/capabilities", headers=hdrs)
            assert r_after.status == 401

    asyncio.run(_run())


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

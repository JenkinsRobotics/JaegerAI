"""Regression tests for Hermes <-> Jaeger GroupChat, RoomLink v2, bot_relay, and Peer-Link hardening."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.compat.hermes.adapter import is_roomlink_passthrough
from jaeger_gateway.compat.hermes.phone_api_roomlink import register_phone_roomlink_routes
from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_roomlink_runtime import (
    _ROOMLINK_ADDENDUM,
    is_roomlink_estop_active,
    run_jaeger_peer_turn,
)
from jaeger_gateway.compat.hermes.phone_ws_rpc_dispatch import (
    JAEGER_BACKED_WS_METHODS,
    dispatch_extended_phone_ws_rpc,
)
from jaeger_gateway.compat.hermes.phone_ws_rpc_groups_ops import handle_groups_ws_rpc
from jaeger_gateway.compat.hermes.phone_ws_rpc_groups_relay import (
    handle_bot_relay_ws_rpc,
    mint_room_invite_grant,
    revoke_room_invite_grant,
    verify_room_invite_grant,
)
from jaeger_gateway.contracts.base import ContractValidationError
from jaeger_gateway.contracts.canonical import PromptSubmitParams
from jaeger_gateway.peer_links import PeerLinkService


def test_bot_relay_deliver_uses_valid_prompt_submit_schema_and_settles(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    dispatched: list[tuple[str, dict]] = []
    created_sessions: list[str] = []

    class FakeStore:
        def get_session(self, sid: str):
            return None if sid not in created_sessions else {"session_id": sid}

        def create_session(self, title: str, session_id: str, metadata: dict | None = None):
            created_sessions.append(session_id)
            return {"session_id": session_id, "title": title, "metadata": metadata or {}}

        def main_chat_session(self):
            return {"session_id": "sess_jaeger_chat"}

    class FakeAuthority:
        def dispatch(self, method: str, params: dict, _emit, *, caller=None):
            # Strictly validate against real Pydantic PromptSubmitParams (extra="forbid")!
            validated = PromptSubmitParams.model_validate(params)
            dispatched.append((method, params))
            return {"input_id": validated.input_id, "admitted": True, "reply": "Jaeger handled peer DM cleanly"}

    res = handle_bot_relay_ws_rpc(
        "bot_relay.deliver",
        {"id": "dlv_hermes_1", "profile": "default", "message": "Audit the build", "from_handle": "hermes"},
        store=FakeStore(),
        authority=FakeAuthority(),
        caller=SimpleNamespace(actor="peer"),
        state=state,
        workspace_root=tmp_path,
    )
    assert res is not None
    assert res["status"] == "settled"
    assert res["reply"] == "Jaeger handled peer DM cleanly"
    assert res["session_id"] == "sess_relay_hermes"
    assert not res["session_id"].startswith("sess_bot_")
    assert res["session_id"] != "sess_jaeger_chat"
    assert len(dispatched) == 1
    assert "prompt" in dispatched[0][1] and "input_id" in dispatched[0][1] and "text" not in dispatched[0][1]

    # Idempotent replay of the same delivery ID must NOT re-dispatch
    replay = handle_bot_relay_ws_rpc(
        "bot_relay.deliver",
        {"id": "dlv_hermes_1", "profile": "default", "message": "Audit the build", "from_handle": "hermes"},
        store=FakeStore(),
        authority=FakeAuthority(),
        caller=SimpleNamespace(actor="peer"),
        state=state,
        workspace_root=tmp_path,
    )
    assert replay is not None and replay["replayed"] is True and len(dispatched) == 1

    # Conflicting payload on same delivery ID MUST fail closed with 4009
    with pytest.raises(ContractValidationError) as conflict_exc:
        handle_bot_relay_ws_rpc(
            "bot_relay.deliver",
            {"id": "dlv_hermes_1", "profile": "default", "message": "DIFFERENT payload", "from_handle": "hermes"},
            store=FakeStore(),
            authority=FakeAuthority(),
            caller=SimpleNamespace(actor="peer"),
            state=state,
            workspace_root=tmp_path,
        )
    assert conflict_exc.value.code == 4009

    # Refused prompt.submit must return status=failed (never fabricate settled reply!)
    class RefusingAuthority:
        def dispatch(self, method: str, params: dict, _emit, *, caller=None):
            return {"input_id": params["input_id"], "admitted": False, "refusal_reason": "estop_active"}

    refused = handle_bot_relay_ws_rpc(
        "bot_relay.deliver",
        {"id": "dlv_refused_1", "profile": "default", "message": "Blocked", "from_handle": "hermes"},
        store=FakeStore(),
        authority=RefusingAuthority(),
        caller=SimpleNamespace(actor="peer"),
        state=state,
        workspace_root=tmp_path,
    )
    assert refused is not None and refused["status"] == "failed" and refused["error"] == "estop_active"

    # bot_relay.settle and bot_relay.cancel are reachable via extended WS dispatch allowlist
    assert "bot_relay.settle" in JAEGER_BACKED_WS_METHODS
    assert "bot_relay.cancel" in JAEGER_BACKED_WS_METHODS
    settled = dispatch_extended_phone_ws_rpc(
        "bot_relay.settle",
        {"id": "dlv_hermes_2", "reply": "Done"},
        store=None, authority=None, caller=None, state=state, workspace_root=tmp_path,
    )
    assert settled is not None and settled["status"] == "settled"
    cancelled = dispatch_extended_phone_ws_rpc(
        "bot_relay.cancel",
        {"id": "dlv_hermes_3"},
        store=None, authority=None, caller=None, state=state, workspace_root=tmp_path,
    )
    assert cancelled is not None and cancelled["status"] == "failed" and cancelled["reason"] == "cancelled"


def test_roomlink_revoke_idempotent_and_peer_register_persists_grant(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    # Create room_1 first (peer register requires an existing group)
    created = handle_groups_ws_rpc(
        "groups.create",
        {"room_id": "room_1", "name": "Ops Room", "members": ["jaeger"]},
        state=state,
        workspace_root=tmp_path,
        authority_gateway_id="jaeger-local",
    )
    assert created is not None and created["ok"] is True

    # Invite + revoke by invite_id must also revoke the underlying grant token!
    inv_rpc = handle_groups_ws_rpc(
        "groups.peer.invite",
        {"room_id": "room_1", "member_id": "jaeger"},
        state=state,
        workspace_root=tmp_path,
        authority_gateway_id="jaeger-local",
    )
    assert inv_rpc is not None
    handle_groups_ws_rpc(
        "groups.peer.revoke",
        {"invite_id": inv_rpc["invite"]["invite_id"]},
        state=state,
        workspace_root=tmp_path,
        authority_gateway_id="jaeger-local",
    )
    with pytest.raises(ValueError, match="revoked"):
        verify_room_invite_grant(state, inv_rpc["grant"], permission="dispatch")

    # Direct grant revoke is idempotent even on retries
    inv = mint_room_invite_grant(
        state,
        room_id="room_1",
        authority_gateway_id="hermes-home",
        member_id="jaeger",
    )
    revoke_room_invite_grant(state, inv["grant"])
    revoke_room_invite_grant(state, inv["grant"])
    with pytest.raises(ValueError, match="revoked"):
        verify_room_invite_grant(state, inv["grant"], permission="dispatch")

    # SSRF target_url (metadata IP / file://) MUST be blocked on groups.peer.register
    with pytest.raises(ContractValidationError):
        handle_groups_ws_rpc(
            "groups.peer.register",
            {
                "room_id": "room_1",
                "member_id": "badpeer",
                "grant": "secret",
                "target_url": "http://169.254.169.254/latest/meta-data",
            },
            state=state,
            workspace_root=tmp_path,
            authority_gateway_id="jaeger-local",
        )

    reg = handle_groups_ws_rpc(
        "groups.peer.register",
        {
            "room_id": "room_1",
            "member_id": "hermes",
            "grant": "secret_peer_grant_token",
            "target_url": "https://hermes.local:8443",
            "catalog": {"installation_id": "install:hermes-1"},
        },
        state=state,
        workspace_root=tmp_path,
        authority_gateway_id="jaeger-local",
    )
    assert reg is not None and reg["registered"] is True and reg["peer"]["has_grant"] is True
    grants = state.get_section("group_peer_grants") or {}
    assert grants["room_1:hermes"]["grant"] == "secret_peer_grant_token"


def test_roomlink_estop_fail_closed_and_no_hardcoded_owner_name(tmp_path: Path) -> None:
    assert "Matthew" not in _ROOMLINK_ADDENDUM
    assert is_roomlink_estop_active(tmp_path) is False

    # Real droid/estop.lock with engaged=True triggers fail-closed E-Stop
    droid_dir = tmp_path / "droid"
    droid_dir.mkdir(parents=True, exist_ok=True)
    lock_path = droid_dir / "estop.lock"
    lock_path.write_text(json.dumps({"engaged": True}), encoding="utf-8")
    assert is_roomlink_estop_active(tmp_path) is True
    with pytest.raises(RuntimeError, match="estop_active"):
        run_jaeger_peer_turn("Run a shell command", tmp_path)

    # Corrupt lock JSON MUST fail closed (not open!)
    lock_path.write_text("{corrupt-json", encoding="utf-8")
    assert is_roomlink_estop_active(tmp_path) is True


def test_roomlink_passthrough_strict_route_matching() -> None:
    def _req(method: str, path: str, auth: str = "HermesRoom tok") -> SimpleNamespace:
        return SimpleNamespace(method=method, path=path, headers={"Authorization": auth})

    assert is_roomlink_passthrough(_req("POST", "/v1/runs")) is True
    assert is_roomlink_passthrough(_req("GET", "/v1/runs/run_abc")) is True
    assert is_roomlink_passthrough(_req("POST", "/v1/runs/run_abc/stop")) is True
    assert is_roomlink_passthrough(_req("GET", "/v1/room-members/capabilities")) is True
    # Security fix: MUST NOT bypass auth on top-level GET /v1/runs or POST /v1/runs/{id}/cancel
    assert is_roomlink_passthrough(_req("GET", "/v1/runs")) is False
    assert is_roomlink_passthrough(_req("POST", "/v1/runs/run_abc/cancel")) is False


@pytest.mark.asyncio
async def test_roomlink_http_cross_room_isolation_conflict_and_refresh_cap(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    app = web.Application()

    async def _allow(_req: web.Request) -> None:
        return None

    register_phone_roomlink_routes(
        app,
        state=state,
        install_id="jaeger-test",
        require_auth=_allow,
        turn_runner=lambda p: f"ok:{p[:20]}",
    )
    grant_a = mint_room_invite_grant(
        state,
        room_id="room_A",
        authority_gateway_id="home",
        member_id="jaeger",
        ttl_seconds=300.0,
        status_ttl_seconds=600.0,
    )
    grant_b = mint_room_invite_grant(
        state,
        room_id="room_B",
        authority_gateway_id="home",
        member_id="jaeger",
        ttl_seconds=300.0,
        status_ttl_seconds=600.0,
    )

    async with TestClient(TestServer(app)) as client:
        hdr_a = {"Authorization": f"HermesRoom {grant_a['grant']}", "Idempotency-Key": "k-same"}
        hdr_b = {"Authorization": f"HermesRoom {grant_b['grant']}"}

        # Create run in room_A
        r1 = await client.post("/v1/runs", headers=hdr_a, json={"input": "hello A", "hosted_room_dispatch": {"room_id": "room_A"}})
        assert r1.status == 202
        rid = (await r1.json())["run_id"]

        # Reusing same Idempotency-Key with DIFFERENT payload MUST return 409 idempotency_key_conflict
        r_conflict = await client.post("/v1/runs", headers=hdr_a, json={"input": "different payload", "hosted_room_dispatch": {"room_id": "room_A"}})
        assert r_conflict.status == 409
        assert (await r_conflict.json())["error"]["code"] == "idempotency_key_conflict"

        # Room B grant MUST NOT read or stop Room A's run (403)
        r_cross = await client.get(f"/v1/runs/{rid}", headers=hdr_b)
        assert r_cross.status == 403

        # Refresh MUST reject NaN TTL (400) and cap status_expires_at at original horizon
        r_nan = await client.post("/v1/room-members/grants/refresh", headers={"Authorization": f"HermesRoom {grant_a['grant']}"}, json={"ttl_seconds": "NaN"})
        assert r_nan.status == 400
        r_ref = await client.post("/v1/room-members/grants/refresh", headers={"Authorization": f"HermesRoom {grant_a['grant']}"}, json={"ttl_seconds": 86400})
        assert r_ref.status == 200
        ref_data = await r_ref.json()
        assert ref_data["status_expires_at"] <= grant_a["claims"]["status_expires_at"] + 0.01

        # resolve-unknown on missing run returns 404 (never 200!)
        r_missing = await client.post("/v1/runs/run_does_not_exist/resolve-unknown", headers={"Authorization": f"HermesRoom {grant_a['grant']}"})
        assert r_missing.status == 404


def test_peer_link_outbound_propagates_remote_peer_id_and_hop_count(tmp_path: Path) -> None:
    captured: list[tuple[dict, dict]] = []

    async def fake_transport(method, url, headers, payload, timeout):
        captured.append((headers, payload))
        return 200, json.dumps({"ok": True, "reply": "Ack from peer"})

    svc = PeerLinkService(tmp_path / "peers.sqlite", transport=fake_transport)
    peer, _inbound_tok = svc.create_peer(
        name="Remote Studio",
        base_url="http://127.0.0.1:39999",
        outbound_token="tok_123",
    )
    peer_id = peer["peer_id"]

    # Calling with metadata=None must NOT crash on sqlite3.Row.get()!
    ex0, _ = asyncio.run(svc.send_message(peer_id, content="Default metadata ping"))
    assert ex0["status"] == "replied"
    assert captured[0][0]["X-Jaeger-Peer-Id"] == peer_id
    assert captured[0][0]["X-Jaeger-Peer-Hops"] == "1"

    ex, _ = asyncio.run(
        svc.send_message(
            peer_id,
            content="Ping",
            metadata={"remote_peer_id": "peer_remote_xyz", "hop_count": 2},
        )
    )
    assert ex["status"] == "replied"
    assert ex["reply_content"] == "Ack from peer"
    assert captured[1][0]["X-Jaeger-Peer-Id"] == "peer_remote_xyz"
    assert captured[1][0]["X-Jaeger-Peer-Hops"] == "3"
    assert captured[1][1]["hop_count"] == 3

    # Outbound hop_count > 6 MUST fail closed
    with pytest.raises(PermissionError, match="peer_loop_detected"):
        asyncio.run(svc.send_message(peer_id, content="Loop", metadata={"hop_count": 6}))

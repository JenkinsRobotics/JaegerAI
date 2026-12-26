"""Tests for RoomLink post-expiry horizon refresh and autonomous local Hermes RoomLink keeper."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.compat.hermes.phone_api_roomlink import register_phone_roomlink_routes
from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_roomlink_keeper import (
    DEFAULT_DISPATCH_TTL_S,
    DEFAULT_STATUS_TTL_S,
    renew_local_hermes_room_links,
)
from jaeger_gateway.compat.hermes.phone_ws_rpc_groups_relay import (
    _room_grant_secret_bytes,
    build_room_link_catalog,
    mint_room_invite_grant,
    revoke_room_invite_grant,
    verify_room_invite_grant,
)


def _sign_custom_grant(state: PhoneBridgeState, payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    sig = hmac.new(_room_grant_secret_bytes(state), encoded, hashlib.sha256).digest()
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return f"{b64(encoded)}.{b64(sig)}"


def _create_hermes_rooms_db(db_path: Path, rooms: list[tuple[Any, ...]], links: list[tuple[Any, ...]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE hosted_rooms (
                room_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                authority_gateway_id TEXT NOT NULL,
                authority_epoch INTEGER NOT NULL DEFAULT 1,
                disbanded_at REAL
            );
            CREATE TABLE hosted_room_links (
                room_id TEXT NOT NULL,
                member_id TEXT NOT NULL,
                target_url TEXT NOT NULL,
                target_profile TEXT NOT NULL,
                grant TEXT NOT NULL,
                catalog_json TEXT NOT NULL,
                status TEXT NOT NULL,
                PRIMARY KEY (room_id, member_id)
            );
            """
        )
        conn.executemany(
            "INSERT INTO hosted_rooms(room_id, name, authority_gateway_id, authority_epoch, disbanded_at) VALUES (?, ?, ?, ?, ?)",
            rooms,
        )
        conn.executemany(
            "INSERT INTO hosted_room_links(room_id, member_id, target_url, target_profile, grant, catalog_json, status) VALUES (?, ?, ?, ?, ?, ?, ?)",
            links,
        )


def test_default_invitation_grants_30_day_renewal_horizon(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    inv = mint_room_invite_grant(
        state,
        room_id="room-default-horizon",
        authority_gateway_id="install:hermes-host",
        target_install_id="install:jaeger-local",
        member_id="jaeger",
        profile="jaeger",
        ttl_seconds=86400.0,
    )
    claims = inv["claims"]
    assert claims["expires_at"] - claims["issued_at"] == pytest.approx(86400.0, abs=1.0)
    assert claims["status_expires_at"] - claims["issued_at"] == pytest.approx(30 * 86400.0, abs=1.0)


@pytest.mark.asyncio
async def test_refresh_recovers_after_overnight_dispatch_expiry_and_enforces_security(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    app = web.Application()

    async def _allow(_req: web.Request) -> str:
        return "owner"

    register_phone_roomlink_routes(
        app,
        state=state,
        install_id="install:jaeger-test",
        require_auth=_allow,
        turn_runner=lambda p: f"reply:{p[:20]}",
    )
    now = time.time()
    catalog = build_room_link_catalog("install:jaeger-test", "jaeger")
    policy_digest = catalog["execution_policy"]["policy_digest"]

    base_claims = {
        "version": 2,
        "grant_id": "grant-overnight-1",
        "room_id": "room-overnight",
        "home_install_id": "install:hermes-host",
        "authority_gateway_id": "install:hermes-host",
        "authority_epoch": 1,
        "member_id": "jaeger",
        "target_install_id": "install:jaeger-test",
        "target_profile": "jaeger",
        "execution_policy_digest": policy_digest,
        "permissions": ["approve", "dispatch", "status", "stop"],
        "issued_at": now - 90000.0,
        "expires_at": now - 3600.0,  # dispatch expired 1h ago overnight
        "status_expires_at": now + 20 * 86400.0,  # 20 days left in 30d renewal horizon
    }
    expired_dispatch_token = _sign_custom_grant(state, base_claims)
    expired_horizon_token = _sign_custom_grant(state, {**base_claims, "grant_id": "grant-dead", "status_expires_at": now - 10.0})
    status_only_token = _sign_custom_grant(state, {**base_claims, "grant_id": "grant-status-only", "permissions": ["status"], "expires_at": now + 3600.0})
    drifted_policy_token = _sign_custom_grant(state, {**base_claims, "grant_id": "grant-drift", "execution_policy_digest": "0" * 64})
    revoked_token = _sign_custom_grant(state, {**base_claims, "grant_id": "grant-revoked"})
    revoke_room_invite_grant(state, revoked_token)

    async with TestClient(TestServer(app)) as client:
        # 1. Expired dispatch token is rejected on /v1/runs (401)
        r_run_expired = await client.post(
            "/v1/runs",
            headers={"Authorization": f"HermesRoom {expired_dispatch_token}"},
            json={"input": "ping", "hosted_room_dispatch": {"room_id": "room-overnight"}},
        )
        assert r_run_expired.status == 401

        # 2. Refresh succeeds within the 30-day renewal horizon and returns a working dispatch grant
        r_ref = await client.post(
            "/v1/room-members/grants/refresh",
            headers={"Authorization": f"HermesRoom {expired_dispatch_token}"},
            json={"ttl_seconds": 86400},
        )
        assert r_ref.status == 200, await r_ref.text()
        ref_body = await r_ref.json()
        assert ref_body["object"] == "hermes.room_member.grant"
        assert ref_body["expires_at"] > now + 80000.0
        assert ref_body["status_expires_at"] <= base_claims["status_expires_at"] + 0.01
        new_token = ref_body["grant"]
        new_claims = verify_room_invite_grant(state, new_token, permission="dispatch")
        assert new_claims["grant_id"].startswith("grant-refresh-")
        assert new_claims["grant_id"] != base_claims["grant_id"]

        # 3. Refreshed token passes capabilities probe AND executes /v1/runs
        r_cap = await client.get("/v1/room-members/capabilities", headers={"Authorization": f"HermesRoom {new_token}"})
        assert r_cap.status == 200
        r_run_ok = await client.post(
            "/v1/runs",
            headers={"Authorization": f"HermesRoom {new_token}"},
            json={"input": "hello after overnight refresh", "hosted_room_dispatch": {"room_id": "room-overnight"}},
        )
        assert r_run_ok.status == 202

        # 4. Security fences: expired horizon (401), status-only escalation (401), revoked (401), policy drift (403)
        for tok, expected_status in (
            (expired_horizon_token, 401),
            (status_only_token, 401),
            (revoked_token, 401),
            (drifted_policy_token, 403),
        ):
            r_bad = await client.post(
                "/v1/room-members/grants/refresh",
                headers={"Authorization": f"HermesRoom {tok}"},
                json={"ttl_seconds": 86400},
            )
            assert r_bad.status == expected_status, f"expected {expected_status}, got {r_bad.status}: {await r_bad.text()}"


@pytest.mark.asyncio
async def test_local_keeper_autonomously_renews_and_respects_all_safety_fences(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path / "jaeger")
    hermes_home = tmp_path / "hermes"
    db_path = hermes_home / "state.db"
    install_id = "install:jaeger-studio"
    local_url = "http://127.0.0.1:33418"
    now = time.time()

    catalog = build_room_link_catalog(install_id, "jaeger", endpoint_url=local_url)
    cat_json = json.dumps(catalog)
    drifted_cat_json = json.dumps({**catalog, "catalog_digest": "f" * 64})

    expired_grant = _sign_custom_grant(
        state,
        {
            "version": 2,
            "grant_id": "grant-expired",
            "room_id": "room-expired",
            "home_install_id": "install:hermes",
            "authority_gateway_id": "install:hermes",
            "authority_epoch": 1,
            "member_id": "jaeger",
            "target_install_id": install_id,
            "target_profile": "jaeger",
            "execution_policy_digest": catalog["execution_policy"]["policy_digest"],
            "permissions": ["approve", "dispatch", "status", "stop"],
            "issued_at": now - 90000.0,
            "expires_at": now - 3600.0,
            "status_expires_at": now - 3600.0,
        },
    )
    healthy_grant = mint_room_invite_grant(
        state,
        room_id="room-healthy",
        authority_gateway_id="install:hermes",
        target_install_id=install_id,
        member_id="jaeger",
        profile="jaeger",
        ttl_seconds=DEFAULT_DISPATCH_TTL_S,
        status_ttl_seconds=DEFAULT_STATUS_TTL_S,
        endpoint_url=local_url,
    )["grant"]
    revoked_grant = mint_room_invite_grant(
        state,
        room_id="room-revoked",
        authority_gateway_id="install:hermes",
        target_install_id=install_id,
        member_id="jaeger",
        profile="jaeger",
        ttl_seconds=300.0,
        status_ttl_seconds=600.0,
        endpoint_url=local_url,
    )["grant"]
    revoke_room_invite_grant(state, revoked_grant)

    _create_hermes_rooms_db(
        db_path,
        rooms=[
            ("room-expired", "Hermes + Jaeger", "install:hermes", 1, None),
            ("room-healthy", "Healthy Room", "install:hermes", 1, None),
            ("room-revoked", "Revoked Room", "install:hermes", 1, None),
            ("room-drift", "Policy Drift Room", "install:hermes", 1, None),
            ("room-remote", "Remote Room", "install:hermes", 1, None),
            ("room-disbanded", "Old Room", "install:hermes", 1, now - 100.0),
        ],
        links=[
            ("room-expired", "jaeger", local_url, "jaeger", expired_grant, cat_json, "needs_reauthorization"),
            ("room-healthy", "jaeger", local_url, "jaeger", healthy_grant, cat_json, "ready"),
            ("room-revoked", "jaeger", local_url, "jaeger", revoked_grant, cat_json, "needs_reauthorization"),
            ("room-drift", "jaeger", local_url, "jaeger", expired_grant, drifted_cat_json, "needs_reauthorization"),
            ("room-remote", "jaeger", "https://remote.example.com", "jaeger", expired_grant, cat_json, "needs_reauthorization"),
            ("room-disbanded", "jaeger", local_url, "jaeger", expired_grant, cat_json, "needs_reauthorization"),
        ],
    )

    rpc_calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        rpc_calls.append((method, params))
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "UPDATE hosted_room_links SET status = 'ready', grant = ? WHERE room_id = ? AND member_id = ?",
                (params["grant"], params["room_id"], params["member_id"]),
            )
        return {"registered": True}

    # 1. E-Stop blocks all renewals fail-closed
    class _EstopGov:
        estop_active = True

    res_estop = await renew_local_hermes_room_links(
        state=state,
        install_id=install_id,
        governor=_EstopGov(),
        hermes_home=hermes_home,
        endpoint_url=local_url,
        rpc_caller=fake_rpc,
        now=now,
    )
    assert res_estop["renewed"] == []
    assert res_estop["skipped"] == [{"reason": "estop_active"}]
    assert rpc_calls == []

    # 2. Normal run renews ONLY room-expired and skips healthy/revoked/drift/remote/disbanded
    res = await renew_local_hermes_room_links(
        state=state,
        install_id=install_id,
        hermes_home=hermes_home,
        endpoint_url=local_url,
        rpc_caller=fake_rpc,
        now=now,
    )
    assert res["ok"] is True
    assert len(res["renewed"]) == 1
    assert res["renewed"][0]["room_id"] == "room-expired"
    assert res["renewed"][0]["status"] == "ready"
    assert len(rpc_calls) == 1
    assert rpc_calls[0][0] == "groups.peer.register"
    fresh_claims = verify_room_invite_grant(state, rpc_calls[0][1]["grant"], permission="dispatch")
    assert fresh_claims["status_expires_at"] - fresh_claims["issued_at"] == pytest.approx(DEFAULT_STATUS_TTL_S, abs=1.0)

    skip_map = {s["room_id"]: s["reason"] for s in res["skipped"]}
    assert skip_map == {
        "room-healthy": "healthy",
        "room-revoked": "revoked",
        "room-drift": "policy_changed",
        "room-remote": "different_target",
    }

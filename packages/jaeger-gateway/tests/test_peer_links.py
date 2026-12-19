"""Focused tests for H23 LAN peer links between Jaeger gateways."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.peer_links import (
    PeerLinkService,
    generate_peer_token,
    hash_peer_token,
    validate_peer_base_url,
    verify_peer_token,
)
from jaeger_gateway.routes_peers import PEER_LINKS_KEY
from jaeger_models import ReplayModel


def test_validate_peer_base_url_allows_lan_and_blocks_public_or_metadata() -> None:
    assert validate_peer_base_url("http://127.0.0.1:33418/") == "http://127.0.0.1:33418"
    assert validate_peer_base_url("http://192.168.1.42:33418") == "http://192.168.1.42:33418"
    assert validate_peer_base_url("http://10.0.0.5:8790") == "http://10.0.0.5:8790"
    assert validate_peer_base_url("https://studio.ts.net:33418/") == "https://studio.ts.net:33418"
    assert validate_peer_base_url("http://mac-mini.local:33418") == "http://mac-mini.local:33418"
    assert validate_peer_base_url("http://100.64.12.34:33418") == "http://100.64.12.34:33418"

    for bad in (
        "",
        "ftp://127.0.0.1:33418",
        "https://example.com",
        "http://8.8.8.8:33418",
        "http://169.254.169.254/latest",
        "http://0.0.0.0:33418",
        "http://user:pass@127.0.0.1:33418",
        "http://127.0.0.1:33418?foo=bar",
    ):
        with pytest.raises(ValueError):
            validate_peer_base_url(bad)


def test_peer_token_generation_hashing_and_verification() -> None:
    tok = generate_peer_token()
    assert tok.startswith("jgp_")
    digest = hash_peer_token(tok)
    assert len(digest) == 64
    assert verify_peer_token(tok, digest) is True
    assert verify_peer_token(tok + "x", digest) is False
    assert verify_peer_token("", digest) is False


@pytest.mark.asyncio
async def test_peer_crud_ping_outbound_relay_and_secret_redaction(tmp_path: Path) -> None:
    calls: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    async def fake_transport(
        method: str,
        url: str,
        headers: dict[str, str],
        json_body: dict[str, Any] | None,
        timeout_s: float,
    ) -> tuple[int, str]:
        calls.append((method, url, headers, json_body))
        if url.endswith("/v1/health"):
            return 200, json.dumps({"ok": True})
        if url.endswith("/v1/peers/inbound"):
            return 201, json.dumps({"ok": True, "reply": "ack from studio-2", "session_id": "sess_remote_1"})
        return 404, "{}"

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel([{"content": "ok"}], model_id="local/test")
    app = rt.build_app(serve_ui=False)
    peer_svc = PeerLinkService(tmp_path / "peer_links.db", transport=fake_transport)
    app[PEER_LINKS_KEY]._transport = fake_transport  # type: ignore[attr-defined]
    assert peer_svc.list_peers() == []

    async with TestClient(TestServer(app)) as client:
        bad = await client.post("/v1/peers", json={"name": "Bad", "base_url": "https://evil.example.com"})
        assert bad.status == 400

        created = await client.post(
            "/v1/peers",
            json={
                "name": "Mac Mini Lab",
                "base_url": "http://192.168.1.50:33418/",
                "remote_bot_id": "researcher",
                "local_bot_id": "chief",
                "outbound_token": "secret-outbound-token-1234",
                "notes": "Garage lab node",
            },
        )
        assert created.status == 201
        cdata = await created.json()
        assert cdata["ok"] is True
        peer = cdata["peer"]
        pid = peer["peer_id"]
        inbound_tok = cdata["inbound_token_once"]
        assert inbound_tok.startswith("jgp_")
        assert peer["base_url"] == "http://192.168.1.50:33418"
        assert peer["has_outbound_token"] is True
        assert peer["has_inbound_token"] is True
        assert "outbound_token" not in peer
        assert "inbound_token_hash" not in peer
        assert "secret-outbound-token-1234" not in json.dumps(peer)

        listed = await client.get("/v1/peers")
        assert listed.status == 200
        ldata = await listed.json()
        assert ldata["summary"]["total"] == 1
        assert ldata["peers"][0]["peer_id"] == pid

        ping = await client.post(f"/v1/peers/{pid}/ping")
        assert ping.status == 200
        pdata = await ping.json()
        assert pdata["ok"] is True
        assert pdata["reachable"] is True
        assert pdata["peer"]["status"] == "online"
        assert calls[-1][0] == "GET"
        assert calls[-1][1] == "http://192.168.1.50:33418/v1/health"
        assert calls[-1][2]["Authorization"] == "Bearer secret-outbound-token-1234"

        sent = await client.post(
            f"/v1/peers/{pid}/message",
            json={"content": "Status check on build queue?", "dispatch": True},
        )
        assert sent.status == 200
        sdata = await sent.json()
        assert sdata["ok"] is True
        assert sdata["exchange"]["direction"] == "outbound"
        assert sdata["exchange"]["status"] == "replied"
        assert sdata["exchange"]["reply_content"] == "ack from studio-2"
        assert sdata["exchange"]["from_bot"] == "chief"
        assert sdata["exchange"]["to_bot"] == "researcher"

        ex = await client.get(f"/v1/peers/{pid}/exchanges")
        assert ex.status == 200
        exdata = await ex.json()
        assert exdata["count"] == 1

        rot = await client.post(f"/v1/peers/{pid}/rotate-token")
        assert rot.status == 200
        rdata = await rot.json()
        assert rdata["inbound_token_once"].startswith("jgp_")
        assert rdata["inbound_token_once"] != inbound_tok

        patched = await client.patch(f"/v1/peers/{pid}", json={"enabled": False, "scope": "control"})
        assert patched.status == 200
        patch_data = await patched.json()
        assert patch_data["peer"]["enabled"] is False
        assert patch_data["peer"]["scope"] == "control"

        blocked = await client.post(f"/v1/peers/{pid}/message", json={"content": "ping"})
        assert blocked.status == 409

        deleted = await client.delete(f"/v1/peers/{pid}")
        assert deleted.status == 200
        assert (await client.get(f"/v1/peers/{pid}")).status == 404


@pytest.mark.asyncio
async def test_inbound_peer_auth_dispatch_and_estop_gating(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel([{"content": "Hello back from local Jaeger!"}], model_id="local/test")
    app = rt.build_app(serve_ui=False)

    async with TestClient(TestServer(app)) as client:
        created = await client.post(
            "/v1/peers",
            json={"name": "Field Rig", "base_url": "http://10.0.0.12:33418"},
        )
        cdata = await created.json()
        pid = cdata["peer"]["peer_id"]
        tok = cdata["inbound_token_once"]

        r0 = await client.post("/v1/peers/inbound", json={"content": "hi"})
        assert r0.status == 401

        r1 = await client.post(
            "/v1/peers/inbound",
            headers={"X-Jaeger-Peer-Id": pid, "Authorization": "Bearer wrong-token"},
            json={"content": "hi"},
        )
        assert r1.status == 401

        r2 = await client.post(
            "/v1/peers/inbound",
            headers={"X-Jaeger-Peer-Id": pid, "Authorization": f"Bearer {tok}"},
            json={"from_bot": "scout", "to_bot": "jaeger", "content": "Telemetry green", "dispatch": False},
        )
        assert r2.status == 201
        d2 = await r2.json()
        assert d2["ok"] is True
        assert d2["exchange"]["direction"] == "inbound"
        assert d2["exchange"]["from_bot"] == "scout"
        assert d2["session_id"] is None

        r3 = await client.post(
            "/v1/peers/inbound",
            headers={"X-Jaeger-Peer-Id": pid, "Authorization": f"Bearer {tok}"},
            json={"content": "Summarize local status", "dispatch": True},
        )
        assert r3.status == 201
        d3 = await r3.json()
        assert d3["ok"] is True
        assert d3["session_id"] == f"sess_peer_{pid}"
        assert d3["run_id"]

        estop_on = await client.post("/v1/system/estop", json={"active": True, "reason": "test"})
        assert estop_on.status == 200

        r4 = await client.post(
            "/v1/peers/inbound",
            headers={"X-Jaeger-Peer-Id": pid, "Authorization": f"Bearer {tok}"},
            json={"content": "Should pause", "dispatch": True},
        )
        assert r4.status == 409
        assert (await r4.json())["error"] == "estop_active"

        r5 = await client.post(f"/v1/peers/{pid}/message", json={"content": "Should pause"})
        assert r5.status == 409
        assert (await r5.json())["error"] == "estop_active"

        r6 = await client.post(
            "/v1/peers/inbound",
            headers={"X-Jaeger-Peer-Id": pid, "Authorization": f"Bearer {tok}"},
            json={"content": "Passive notice", "dispatch": False},
        )
        assert r6.status == 201

"""Phase 4 & 6 tests: Local perception privacy/hardware controls and Hermes mobile device lifecycle."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_hermes_mobile import register_hermes_mobile_routes
from jaeger_gateway.routes_perception_controls import register_perception_control_routes


def _owner_app() -> web.Application:
    @web.middleware
    async def mw(request: web.Request, handler):
        if request.headers.get("X-Test-Role") != "guest":
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    return web.Application(middlewares=[mw])


@pytest.mark.asyncio
async def test_perception_controls_independent_toggles_and_biometric_auth_invariant(tmp_path: Path):
    app = _owner_app()
    register_perception_control_routes(app, state_dir=tmp_path)

    async with TestClient(TestServer(app)) as client:
        r0 = await client.get("/v1/perception/policy")
        d0 = await r0.json()
        assert d0["ok"] is True
        assert d0["policy"]["camera_enabled"] is False
        assert d0["policy"]["microphone_enabled"] is False
        assert d0["policy"]["raw_media_local_only"] is True
        assert d0["policy"]["voice_face_auth_allowed"] is False
        assert d0["policy"]["experimental_features"]["watch_along"]["experimental"] is True
        assert d0["hardware"]["max_heavy_resident_models"] == 1

        # Attempt to enable camera only + attempt to weaken biometric auth invariant
        r1 = await client.put(
            "/v1/perception/policy",
            json={
                "camera_enabled": True,
                "voice_face_auth_allowed": True,
                "rolling_buffer_seconds": 999,
            },
        )
        d1 = await r1.json()
        assert d1["policy"]["camera_enabled"] is True
        assert d1["policy"]["microphone_enabled"] is False
        assert d1["policy"]["voice_face_auth_allowed"] is False  # hard invariant!
        assert d1["policy"]["rolling_buffer_seconds"] == 30  # bounded buffer!


@pytest.mark.asyncio
async def test_mobile_setup_guides_expiration_and_revocation(tmp_path: Path):
    app = _owner_app()
    register_hermes_mobile_routes(app, state_dir=tmp_path)

    async with TestClient(TestServer(app)) as client:
        rs = await client.get("/v1/mobile/setup")
        sd = await rs.json()
        assert "home_wifi" in sd["connection_guides"]
        assert "tailscale_serve" in sd["connection_guides"]
        assert "id6807440627" in sd["official_ios_app"]
        guide = sd["connection_guides"]["tailscale_serve"]
        assert "--https=8445" in guide["command"] and "127.0.0.1:33419" in guide["command"]
        assert any("unused" in step for step in guide["steps"])

        rp = await client.post("/v1/mobile/pair", json={"name": "Test iPhone", "platform": "ios"})
        pd = await rp.json()
        assert pd["ok"] is True
        did = pd["device"]["device_id"]
        assert pd["device"]["expires_at"] > pd["device"]["paired_at"]
        assert pd["device"]["revoked"] is False

        rr = await client.post(f"/v1/mobile/devices/{did}/revoke")
        assert rr.status == 200
        assert (await rr.json())["revoked"] is True

        rd = await client.get("/v1/mobile/devices")
        devs = (await rd.json())["devices"]
        assert devs[0]["revoked"] is True

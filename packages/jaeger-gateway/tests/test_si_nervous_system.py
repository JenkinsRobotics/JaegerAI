"""Unit tests for the event-driven SI Nervous System (webhooks, attention gate, GlobalEventBus bridge)."""

from __future__ import annotations

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.routes_avatar_loop import register_avatar_loop_routes


@pytest.mark.asyncio
async def test_si_webhooks_dedupe_self_loop_and_proactivity_dial() -> None:
    bus = GlobalEventBus()
    app = web.Application()
    register_avatar_loop_routes(
        app,
        policy=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        global_bus=bus,
    )

    async with TestClient(TestServer(app)) as client:
        # Default config is balanced
        r_cfg = await client.get("/v1/si/config")
        assert r_cfg.status == 200
        assert (await r_cfg.json())["proactivity"] == "balanced"

        # High-salience inbound webhook emits with should_speak=True in balanced mode
        r_wh = await client.post(
            "/v1/si/webhooks/github",
            json={
                "event": "release.published",
                "summary": "JaegerAI v0.1.0 build passed",
                "salience": "high",
                "idempotency_key": "gh-101",
            },
        )
        assert r_wh.status == 200
        d1 = await r_wh.json()
        assert d1["ok"] is True and d1["emitted"] is True
        assert d1["impulse"]["should_speak"] is True

        # Duplicate idempotency_key is dropped cleanly
        r_dup = await client.post(
            "/v1/si/webhooks/github",
            json={
                "event": "release.published",
                "summary": "JaegerAI v0.1.0 build passed",
                "salience": "high",
                "idempotency_key": "gh-101",
            },
        )
        d_dup = await r_dup.json()
        assert d_dup["emitted"] is False
        assert d_dup["impulse"]["duplicate"] is True

        # Self-triggered events are suppressed to prevent infinite loops
        r_self = await client.post(
            "/v1/si/webhooks/internal",
            json={"summary": "loop", "self_triggered": True},
        )
        assert (await r_self.json())["emitted"] is False

        # Switch to quiet mode -> even urgent webhooks do not speak unprompted
        r_quiet = await client.put("/v1/si/config", json={"proactivity": "quiet"})
        assert r_quiet.status == 200
        r_wh2 = await client.post(
            "/v1/si/webhooks/homeassistant",
            json={"summary": "Front door unlocked", "salience": "urgent", "idempotency_key": "ha-1"},
        )
        d2 = await r_wh2.json()
        assert d2["emitted"] is True and d2["impulse"]["should_speak"] is False

        # Switch to proactive and fire a GlobalEventBus approval event
        await client.put("/v1/si/config", json={"proactivity": "proactive"})
        bus.publish("approval.requested", {"title": "Deploy production build"})

        r_sse = await client.get("/v1/si/events?once=1")
        assert r_sse.status == 200
        sse_body = await r_sse.text()
        assert "event: si.impulse" in sse_body
        assert "JaegerAI v0.1.0 build passed" in sse_body
        assert "Deploy production build" in sse_body

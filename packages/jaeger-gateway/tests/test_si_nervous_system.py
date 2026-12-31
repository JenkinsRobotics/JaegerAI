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


@pytest.mark.asyncio
async def test_si_nervous_system_translates_all_wired_jaeger_subsystems() -> None:
    bus = GlobalEventBus()
    app = web.Application()
    register_avatar_loop_routes(
        app,
        policy=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        global_bus=bus,
    )

    # Normal foreground owner turn must NOT emit a spurious SI impulse
    bus.publish("work.run.finished", {"run_id": "r1", "kind": "turn", "is_background": False, "status": "completed"})
    # Background subagent finish DOES emit
    bus.publish("work.run.finished", {"run_id": "r2", "kind": "subagent", "is_background": True, "agent": "Alpha", "task": "security audit", "status": "completed"})
    bus.publish("reminder.fired", {"message": "Call Jonathan at 4 PM"})
    bus.publish("self_repair.rolled_back", {"summary": "Rolled back bad patch"})
    bus.publish("system.pressure", {"level": "critical"})
    bus.publish("mail.triage.proposed", {"count": 3, "urgent": 1})
    bus.publish("channel.inbound", {"channel": "imessage", "sender": "Jonathan", "preview": "Ready to test?"})
    bus.publish("hardware.power_tier", {"tier": "critical_shutdown"})
    bus.publish("peer.health", {"name": "MacBook", "reachable": False})
    bus.publish("system.backup_verified", {"ok": False})
    bus.publish("workout.audio_cue", {"cue": "Next set in ten seconds"})

    async with TestClient(TestServer(app)) as client:
        r_sse = await client.get("/v1/si/events?once=1")
        body = await r_sse.text()
        assert "Alpha finished security audit" in body
        assert "Call Jonathan at 4 PM" in body
        assert "Rolled back bad patch" in body
        assert "Mac memory pressure is critical" in body
        assert "Mail triage ready (3 items)" in body
        assert "Jonathan (imessage)" in body
        assert "Hardware power mode: critical_shutdown" in body
        assert "MacBook went offline" in body
        assert "Backup verification failed" in body
        assert "Next set in ten seconds" in body


@pytest.mark.asyncio
async def test_chat_audio_filters_whisper_hallucinations_and_self_speech_echo() -> None:
    from jaeger_gateway.routes_chat_audio import register_chat_audio_routes

    samples = iter(["[BLANK_AUDIO]", "Hello Matthew, Alpha finished the build.", "Hello Matthew, Alpha finished the build."])

    def _fake_transcribe(_raw: bytes, **_kw: object) -> dict[str, object]:
        return {"transcript": next(samples), "provider": "whisper_fake"}

    def _fake_synth(_text: str, **_kw: object) -> bytes:
        return b"ID3fake"

    app = web.Application()
    register_chat_audio_routes(
        app,
        policy=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        transcribe_clip_fn=_fake_transcribe,
        synthesize_fn=_fake_synth,
    )

    async with TestClient(TestServer(app)) as client:
        # 1. Whisper hallucination is dropped
        r1 = await client.post("/api/audio/transcribe", data=b"\x00" * 64)
        d1 = await r1.json()
        assert d1["ok"] is True and d1["text"] == "" and d1["filtered"] == "hallucination"

        # 2. Assistant speaks a sentence -> recorded in SelfSpeechFilter
        r_spk = await client.post("/api/audio/speak", json={"text": "Hello Matthew, Alpha finished the build."})
        assert r_spk.status == 200

        # 3. Mic hears the assistant's own echo -> filtered as echo!
        r2 = await client.post("/api/audio/transcribe", data=b"\x00" * 64)
        d2 = await r2.json()
        assert d2["ok"] is True and d2["text"] == "" and d2["filtered"] == "echo"

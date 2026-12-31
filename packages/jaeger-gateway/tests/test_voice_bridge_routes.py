"""Regression tests for FullDuplexVoiceBridge Gateway wiring, async barge-in cancellation, and request_id tagging."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.compat.hermes import phone_api_local_models as local_models
from jaeger_gateway.routes_chat_audio import register_chat_audio_routes
from jaeger_gateway.voice_bridge import (
    VOICE_BRIDGE_RESPONDER_KEY,
    ensure_voice_bridge_registry,
)


def _build_app(
    *,
    responder=None,
    transcribe_clip_fn=None,
    custom_synth=None,
) -> web.Application:
    app = web.Application()
    policy = GatewayAuthPolicy(allow_loopback_unauthenticated=True)
    register_chat_audio_routes(
        app,
        policy=policy,
        transcribe_clip_fn=transcribe_clip_fn,
        synthesize_fn=custom_synth,
    )

    async def _allow_auth(_request: web.Request) -> str:
        return "test-device"

    local_models._register_audio_stream_routes(
        app,
        require_auth=_allow_auth,
        custom_synth=custom_synth,
        transcribe_clip_fn=transcribe_clip_fn,
    )
    if responder is not None:
        app[VOICE_BRIDGE_RESPONDER_KEY] = responder
    return app


def test_voice_config_exposes_full_duplex_voice_bridge() -> None:
    async def _run() -> None:
        app = _build_app()
        async with TestClient(TestServer(app)) as client:
            resp = await client.get("/api/audio/voice-config")
            assert resp.status == 200
            data = await resp.json()
            assert data["ok"] is True
            assert data["mode"] in ("half_duplex", "full_duplex")
            assert data["full_duplex"] is (data["mode"] == "full_duplex")
            assert data["voice_bridge"]["enabled"] is True
            assert data["voice_bridge"]["engine"] == "FullDuplexVoiceBridge"

    asyncio.run(_run())


def test_speak_stream_echoes_request_id_on_meta_done_and_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        def fake_stream(text: str, *, voice: str = "", cancel_event=None):
            yield b"\x01\x00\x02\x00", 24000, "kokoro_mlx"

        monkeypatch.setattr(local_models, "kokoro_mlx_available", lambda: True)
        monkeypatch.setattr(local_models, "synthesize_pcm_stream", fake_stream)

        app = _build_app()
        async with TestClient(TestServer(app)) as client, client.ws_connect("/api/audio/speak-stream?session_id=req-tag") as ws:
                await ws.send_json({
                    "type": "speak",
                    "text": "Hello tagged stream.",
                    "format": "pcm",
                    "request_id": "req-42",
                })
                frames = []
                while True:
                    msg = await ws.receive(timeout=2.0)
                    if msg.type == web.WSMsgType.TEXT:
                        data = msg.json()
                        frames.append(data)
                        if data.get("type") == "done":
                            break
                meta = next(f for f in frames if f["type"] == "meta")
                done = next(f for f in frames if f["type"] == "done")
                assert meta["request_id"] == "req-42"
                assert done["request_id"] == "req-42"

                await ws.send_json({"type": "barge_in", "request_id": "req-42"})
                cancel_msg = await ws.receive_json(timeout=2.0)
                assert cancel_msg["type"] == "cancelled"
                assert cancel_msg["request_id"] == "req-42"

    asyncio.run(_run())


def test_speak_stream_utterance_barge_in_cancels_inflight_llm_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        llm_started = asyncio.Event()
        llm_cancelled = asyncio.Event()

        async def streaming_responder(prompt: str):
            if "slow" in prompt.lower():
                llm_started.set()
                try:
                    yield "Thinking deeply... "
                    await asyncio.sleep(10)
                    yield "should never arrive"
                except asyncio.CancelledError:
                    llm_cancelled.set()
                    raise
            else:
                yield f"Fast reply: {prompt}"

        def fake_stream(text: str, *, voice: str = "", cancel_event=None):
            yield b"\x01\x00\x02\x00", 24000, "kokoro_mlx"

        monkeypatch.setattr(local_models, "kokoro_mlx_available", lambda: True)
        monkeypatch.setattr(local_models, "synthesize_pcm_stream", fake_stream)

        app = _build_app(responder=streaming_responder)
        async with TestClient(TestServer(app)) as client, client.ws_connect("/api/audio/speak-stream?session_id=llm-barge") as ws:
                await ws.send_json({
                    "type": "utterance",
                    "text": "Give me a slow breakdown",
                    "format": "pcm",
                    "request_id": "utt-1",
                })
                await asyncio.wait_for(llm_started.wait(), timeout=2.0)

                await ws.send_json({"type": "barge_in", "request_id": "utt-1"})
                cancelled_frame = None
                for _ in range(10):
                    msg = await ws.receive(timeout=2.0)
                    if msg.type == web.WSMsgType.TEXT:
                        data = msg.json()
                        if data.get("type") == "cancelled":
                            cancelled_frame = data
                            break
                assert cancelled_frame is not None
                assert cancelled_frame["request_id"] == "utt-1"
                assert cancelled_frame["llm_cancelled"] is True
                assert llm_cancelled.is_set()

                # Subsequent turn succeeds cleanly on the same session.
                await ws.send_json({
                    "type": "utterance",
                    "text": "Quick status",
                    "format": "pcm",
                    "request_id": "utt-2",
                })
                turn_frame = None
                for _ in range(15):
                    msg = await ws.receive(timeout=2.0)
                    if msg.type == web.WSMsgType.TEXT:
                        data = msg.json()
                        if data.get("type") == "turn":
                            turn_frame = data
                            break
                assert turn_frame is not None
                assert turn_frame["request_id"] == "utt-2"
                assert turn_frame["action"] == "reply"
                assert turn_frame["reply"] == "Fast reply: Quick status"

    asyncio.run(_run())


def test_speak_stream_utterance_barge_in_cancels_inflight_tts_synthesis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        tts_started = threading.Event()
        tts_saw_cancel = threading.Event()

        async def fast_responder(prompt: str) -> str:
            return f"Spoken response for {prompt}"

        def slow_tts_stream(text: str, *, voice: str = "", cancel_event=None):
            if "first" in text.lower():
                tts_started.set()
                yield b"\x01\x00\x02\x00", 24000, "kokoro_mlx"
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if cancel_event is not None and cancel_event.is_set():
                        tts_saw_cancel.set()
                        return
                    time.sleep(0.01)
            else:
                yield b"\x03\x00\x04\x00", 24000, "kokoro_mlx"

        monkeypatch.setattr(local_models, "kokoro_mlx_available", lambda: True)
        monkeypatch.setattr(local_models, "synthesize_pcm_stream", slow_tts_stream)

        app = _build_app(responder=fast_responder)
        async with TestClient(TestServer(app)) as client, client.ws_connect("/api/audio/speak-stream?session_id=tts-barge") as ws:
                await ws.send_json({
                    "type": "utterance",
                    "text": "first long spoken turn",
                    "format": "pcm",
                    "request_id": "tts-1",
                })
                deadline = time.monotonic() + 2.0
                while not tts_started.is_set() and time.monotonic() < deadline:
                    await asyncio.sleep(0.01)
                assert tts_started.is_set()

                await ws.send_json({"type": "barge_in", "request_id": "tts-1"})
                cancelled_frame = None
                for _ in range(15):
                    msg = await ws.receive(timeout=2.0)
                    if msg.type == web.WSMsgType.TEXT:
                        data = msg.json()
                        if data.get("type") == "cancelled":
                            cancelled_frame = data
                            break
                assert cancelled_frame is not None
                assert cancelled_frame["request_id"] == "tts-1"
                assert cancelled_frame["tts_cancelled"] is True
                assert tts_saw_cancel.wait(timeout=2.0)

                # Subsequent turn succeeds cleanly.
                await ws.send_json({
                    "type": "utterance",
                    "text": "second clean turn",
                    "format": "pcm",
                    "request_id": "tts-2",
                })
                turn_frame = None
                for _ in range(15):
                    msg = await ws.receive(timeout=2.0)
                    if msg.type == web.WSMsgType.TEXT:
                        data = msg.json()
                        if data.get("type") == "turn":
                            turn_frame = data
                            break
                assert turn_frame is not None
                assert turn_frame["request_id"] == "tts-2"
                assert turn_frame["action"] == "reply"
                assert "second clean turn" in turn_frame["reply"]

    asyncio.run(_run())


def test_transcribe_stream_barge_in_cancels_shared_bridge_session() -> None:
    async def _run() -> None:
        app = _build_app(
            transcribe_clip_fn=lambda _raw, **_kw: {"transcript": "Stop and check status", "provider": "mlx"},
        )
        registry = ensure_voice_bridge_registry(app)
        session = registry.get_or_create("shared-1")

        cancel_ev = threading.Event()
        cancelled_flag = asyncio.Event()

        async def _fake_tts() -> None:
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled_flag.set()
                raise

        tts_task = asyncio.create_task(_fake_tts())
        session.register_tts(tts_task, cancel_ev, "Currently speaking a long paragraph.")

        async with TestClient(TestServer(app)) as client, client.ws_connect("/api/audio/transcribe-stream?session_id=shared-1") as ws:
                await ws.send_bytes(b"RIFFfakewav")
                await ws.send_json({"type": "end"})
                data = await ws.receive_json(timeout=2.0)
                assert data["type"] == "transcript"
                assert data["text"] == "Stop and check status"
                assert data["barge_in"] is True

        assert cancel_ev.is_set()
        assert cancelled_flag.is_set()
        assert not session.has_active_turn

    asyncio.run(_run())


def test_default_gateway_app_resolves_runtime_responder_and_override_wins() -> None:
    from concurrent.futures import Future

    from jaeger_gateway.compat.hermes.phone_ws_rpc_dispatch import PHONE_RUNTIME_KEY
    from jaeger_gateway.voice_bridge import resolve_voice_bridge_responder

    calls: list[tuple[str, str]] = []

    class _Coordinator:
        def submit(self, session_id: str, prompt: str, **_kw):
            calls.append((session_id, prompt))
            fut: Future = Future()
            fut.set_result({"content": f"runtime reply: {prompt}"})
            return "rid-1", fut

    class _Runtime:
        coordinator = _Coordinator()

    async def _run() -> None:
        app = _build_app(custom_synth=lambda _t, **_kw: b"")
        app[PHONE_RUNTIME_KEY] = _Runtime()
        responder = resolve_voice_bridge_responder(app, "prod")
        assert callable(responder)
        reply = await responder("hello there")
        assert reply == "runtime reply: hello there"
        assert calls == [("voice-bridge:prod", "hello there")]

        async with TestClient(TestServer(app)) as client, client.ws_connect(
            "/api/audio/speak-stream?session_id=prod"
        ) as ws:
            await ws.send_json({"type": "utterance", "text": "hello there", "request_id": "u-1"})
            turn = None
            for _ in range(15):
                msg = await ws.receive(timeout=3.0)
                if msg.type == web.WSMsgType.TEXT:
                    data = msg.json()
                    assert data.get("detail") != "Voice bridge responder is not configured."
                    if data.get("type") == "turn":
                        turn = data
                        break
            assert turn is not None
            assert turn["action"] == "reply"
            assert "runtime reply: hello there" in turn["reply"]

        async def override(prompt: str) -> str:
            return f"override: {prompt}"

        app[VOICE_BRIDGE_RESPONDER_KEY] = override
        assert resolve_voice_bridge_responder(app, "prod") is override

    asyncio.run(_run())


def test_idle_second_barge_in_tags_cancelled_with_last_request_id(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _run() -> None:
        def fake_stream(text: str, *, voice: str = "", cancel_event=None):
            yield b"\x01\x00\x02\x00", 24000, "kokoro_mlx"

        monkeypatch.setattr(local_models, "kokoro_mlx_available", lambda: True)
        monkeypatch.setattr(local_models, "synthesize_pcm_stream", fake_stream)

        app = _build_app()
        async with TestClient(TestServer(app)) as client, client.ws_connect(
            "/api/audio/speak-stream?session_id=idle-tag"
        ) as ws:
            await ws.send_json({
                "type": "speak",
                "text": "Hello tagged stream.",
                "format": "pcm",
                "request_id": "req-1",
            })
            while True:
                msg = await ws.receive(timeout=2.0)
                if msg.type == web.WSMsgType.TEXT and msg.json().get("type") == "done":
                    break
            await ws.send_json({"type": "barge_in"})
            first = await ws.receive_json(timeout=2.0)
            assert first["type"] == "cancelled"
            assert first["request_id"] == "req-1"
            await ws.send_json({"type": "barge_in"})
            second = await ws.receive_json(timeout=2.0)
            assert second["type"] == "cancelled"
            assert second.get("request_id") == "req-1"

    asyncio.run(_run())


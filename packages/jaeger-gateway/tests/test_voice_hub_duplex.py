"""Acceptance tests: every audio route uses VoiceEngineRegistry, wake stream works, duplex respects modules.json."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.modules import ModuleToggleRegistry
from jaeger_gateway.routes_chat_audio import register_chat_audio_routes
from jaeger_gateway.voice_session_hub import VOICE_SESSION_HUB_KEY, VoiceSessionHub
from jaeger_gateway.wake_service import WAKE_SERVICE_KEY, WakeWordService
from jaeger_realtime.engines import (
    EngineCapability,
    EngineProbeResult,
    SynthesisResult,
    TranscriptionResult,
    VoiceEngineRegistry,
)
from jaeger_wake import CallbackWakeBackend


class _StubStt:
    capability = EngineCapability(name="stub_whisper", kind="stt", model_id="whisper-base.en")

    def __init__(self) -> None:
        self.calls = 0

    def probe(self) -> EngineProbeResult:
        return EngineProbeResult(name="stub_whisper", kind="stt", model_id="whisper-base.en", available=True, reason="ok")

    def transcribe(self, _audio: object, *, sample_rate: int = 16000) -> TranscriptionResult:
        self.calls += 1
        return TranscriptionResult(engine="stub_whisper", model_id="whisper-base.en", text="hello jaeger", latency_ms=12.0)


class _StubTts:
    capability = EngineCapability(name="stub_kokoro", kind="tts", model_id="kokoro-82m")

    def __init__(self) -> None:
        self.calls = 0

    def probe(self) -> EngineProbeResult:
        return EngineProbeResult(name="stub_kokoro", kind="tts", model_id="kokoro-82m", available=True, reason="ok", sample_rate=24000)

    def synthesize(self, text: str, *, voice: str = "", speed: float = 1.0) -> SynthesisResult:
        self.calls += 1
        return SynthesisResult(engine="stub_kokoro", model_id="kokoro-82m", audio=b"\x00\x00" * 240, sample_rate=24000, latency_ms=8.0)


@pytest.mark.asyncio
async def test_audio_routes_use_voice_engine_registry_and_wake_stream_detects(tmp_path: Path) -> None:
    stt = _StubStt()
    tts = _StubTts()
    reg = VoiceEngineRegistry()
    reg.register_stt(stt)
    reg.register_tts(tts)
    modules = ModuleToggleRegistry(tmp_path)
    hub = VoiceSessionHub(registry=reg, modules=modules, state_dir=tmp_path)
    wake_events: list[dict[str, object]] = []
    wake_svc = WakeWordService(
        backend=CallbackWakeBackend(lambda pcm, _sr: ("hey jaeger", 0.99) if b"WAKE" in pcm else None),
        hub=hub,
        on_wake=wake_events.append,
    )

    app = web.Application()
    app[VOICE_SESSION_HUB_KEY] = hub
    app[WAKE_SERVICE_KEY] = wake_svc
    register_chat_audio_routes(app, policy=GatewayAuthPolicy(allow_loopback_unauthenticated=True))

    async with TestClient(TestServer(app)) as client:
        cfg = await (await client.get("/api/audio/voice-config")).json()
        assert cfg["ok"] is True
        assert cfg["mode"] == "half_duplex"
        assert cfg["full_duplex"] is False
        assert cfg["stt"]["provider"] == "stub_whisper"
        assert cfg["tts"]["provider"] == "stub_kokoro"

        sp = await (await client.post("/api/audio/speak", json={"text": "test", "format": "pcm"})).json()
        assert sp["ok"] is True and sp["provider"] == "stub_kokoro"
        assert tts.calls == 1

        pcm = struct.pack("<160h", *([0] * 160))
        tr = await (await client.post("/api/audio/transcribe", data=pcm)).json()
        assert tr["ok"] is True and tr["transcript"] == "hello jaeger"
        assert stt.calls == 1

        async with client.ws_connect("/api/audio/wake-stream") as ws:
            ready = await ws.receive_json()
            assert ready["type"] == "ready"
            await ws.send_bytes(b"WAKE" * 40)
            hit = await ws.receive_json()
            assert hit["type"] == "wake_detected"
            assert hit["keyword"] == "hey jaeger"
            assert hit["voice_session_id"]
            assert len(wake_events) == 1


def test_privacy_preset_blocks_full_duplex_even_with_passing_cert_and_toggle_stops_adapter(tmp_path: Path) -> None:
    cert = tmp_path / "voice_duplex_hardware_cert.json"
    cert.write_text(json.dumps({"mode": "real", "path": "acoustic", "passed": True}), encoding="utf-8")

    # Persisted privacy preset (voice_duplex: false) must win over passing cert
    (tmp_path / "modules.json").write_text(
        json.dumps({"version": 1, "preset": "privacy", "modules": {"voice_duplex": False}}),
        encoding="utf-8",
    )
    mods = ModuleToggleRegistry(tmp_path)
    assert mods.is_enabled("voice_duplex") is False

    reg = VoiceEngineRegistry()
    reg.register_stt(_StubStt())
    reg.register_tts(_StubTts())
    hub = VoiceSessionHub(registry=reg, modules=mods, state_dir=tmp_path)
    dec_off = hub.duplex_decision()
    assert dec_off.mode == "half_duplex"
    assert dec_off.reason == "module_disabled"

    # Enabling module + passing hardware cert -> full_duplex
    mods.set_module("voice_duplex", True)
    dec_on = hub.duplex_decision()
    assert dec_on.mode == "full_duplex"
    assert dec_on.certified is True

    # Toggling voice_duplex off invokes listener that stops active adapter immediately
    stopped = {"count": 0}
    fake_adapter = SimpleNamespace(stop=lambda: stopped.__setitem__("count", stopped["count"] + 1))
    mods.add_change_listener(lambda changed: fake_adapter.stop() if changed.get("voice_duplex") is False else None)
    mods.set_module("voice_duplex", False)
    assert stopped["count"] == 1
    assert hub.duplex_decision().mode == "half_duplex"

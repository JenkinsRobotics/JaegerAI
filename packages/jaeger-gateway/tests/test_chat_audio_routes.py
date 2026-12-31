from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from pathlib import Path

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.droid_voice import is_whisper_hallucination, transcribe_clip
from jaeger_gateway.local_voice_mlx import pcm16_to_wav, split_speech_sentences
from jaeger_gateway.routes_chat_audio import register_chat_audio_routes


def _make_app() -> web.Application:
    app = web.Application()
    policy = GatewayAuthPolicy(allow_loopback_unauthenticated=True)

    def _fake_transcribe(raw: bytes, *, require_speaker_gate: bool = True) -> dict:
        assert require_speaker_gate is False
        assert raw == b"fake-mp3-bytes"
        return {"transcript": "Hello Jaeger chat voice", "provider": "mlx_whisper"}

    def _fake_synth(text: str, *, voice: str = "") -> bytes:
        assert text == "Hello back"
        return b"fake-mp3-bytes"

    register_chat_audio_routes(
        app,
        policy=policy,
        transcribe_clip_fn=_fake_transcribe,
        synthesize_fn=_fake_synth,
    )
    return app


def test_chat_audio_routes_roundtrip():
    async def _run():
        hdr = {}
        async with TestClient(TestServer(_make_app())) as client:
            r_cfg = await client.get("/api/audio/voice-config", headers=hdr)
            assert r_cfg.status == 200
            cfg = await r_cfg.json()
            assert cfg["ok"] is True
            assert cfg["mode"] in ("half_duplex", "full_duplex")
            assert cfg["full_duplex"] is (cfg["mode"] == "full_duplex")
            assert cfg["stt"]["provider"] in ("whisper", "mlx_whisper", "local_whisper")
            assert cfg["tts"]["provider"] in ("kokoro_mlx", "macos_say", "custom")

            r_lease = await client.post("/api/audio/stt-lease", json={"active": True, "lease": "chat:1"}, headers=hdr)
            assert r_lease.status == 200 and (await r_lease.json())["ok"] is True

            r_speak = await client.post("/api/audio/speak", json={"text": "Hello back"}, headers=hdr)
            assert r_speak.status == 200
            spoken = await r_speak.json()
            assert spoken["ok"] is True
            assert spoken["mime_type"] == "audio/mpeg"
            assert spoken["data_url"] == "data:audio/mpeg;base64," + base64.b64encode(b"fake-mp3-bytes").decode("ascii")

            r_stt = await client.post(
                "/api/audio/transcribe",
                json={"data_url": spoken["data_url"], "mime_type": "audio/mpeg"},
                headers=hdr,
            )
            assert r_stt.status == 200
            stt = await r_stt.json()
            assert stt["ok"] is True
            assert stt["provider"] == "mlx_whisper"
            assert stt["transcript"] == "Hello Jaeger chat voice"
            assert stt["text"] == "Hello Jaeger chat voice"

    asyncio.run(_run())


def test_chat_audio_speak_pcm_uses_mlx_kokoro_stream():
    from jaeger_gateway.voice_session_hub import VOICE_SESSION_HUB_KEY, VoiceSessionHub
    from jaeger_realtime.engines import (
        EngineCapability,
        EngineProbeResult,
        SynthesisResult,
        VoiceEngineRegistry,
    )

    fake_pcm = b"\x01\x00\x02\x00" * 600

    class _FakeKokoro:
        capability = EngineCapability(name="kokoro", kind="tts", model_id="kokoro-82m")

        def probe(self) -> EngineProbeResult:
            return EngineProbeResult(name="kokoro", kind="tts", model_id="kokoro-82m", available=True, reason="ok", sample_rate=24000)

        def synthesize(self, text: str, *, voice: str = "", speed: float = 1.0) -> SynthesisResult:
            return SynthesisResult(engine="kokoro", model_id="kokoro-82m", audio=fake_pcm, sample_rate=24000, latency_ms=5.0)

    async def _run():
        reg = VoiceEngineRegistry()
        reg.register_tts(_FakeKokoro())
        app = web.Application()
        app[VOICE_SESSION_HUB_KEY] = VoiceSessionHub(registry=reg)
        policy = GatewayAuthPolicy(allow_loopback_unauthenticated=True)
        register_chat_audio_routes(app, policy=policy)
        async with TestClient(TestServer(app)) as client:
            r_cfg = await client.get("/api/audio/voice-config")
            cfg = await r_cfg.json()
            assert cfg["tts"]["provider"] == "kokoro"

            r_pcm = await client.post("/api/audio/speak", json={"text": "Hello Kokoro.", "format": "pcm"})
            assert r_pcm.status == 200
            body = await r_pcm.json()
            assert body["ok"] is True
            assert body["provider"] == "kokoro"
            assert body["mime_type"] == "audio/pcm"
            assert body["sample_rate"] == 24000
            assert base64.b64decode(body["pcm"]) == fake_pcm

            r_wav = await client.post("/api/audio/speak", json={"text": "Hello Kokoro.", "format": "wav"})
            assert r_wav.status == 200
            wav_body = await r_wav.json()
            assert wav_body["provider"] == "kokoro"
            assert wav_body["mime_type"] == "audio/wav"
            assert base64.b64decode(wav_body["audio"])[:4] == b"RIFF"

    asyncio.run(_run())


def test_chat_audio_transcribe_rejects_oversized_payload():
    async def _run():
        app = web.Application(client_max_size=24 * 1024 * 1024)
        policy = GatewayAuthPolicy(allow_loopback_unauthenticated=True)
        register_chat_audio_routes(
            app,
            policy=policy,
            transcribe_clip_fn=lambda raw, *, require_speaker_gate=True: {"transcript": "ok"},
            synthesize_fn=lambda text, *, voice="": b"ok",
        )
        oversized = b"x" * (16 * 1024 * 1024 + 1)
        async with TestClient(TestServer(app)) as client:
            resp = await client.post("/api/audio/transcribe", data=oversized)
            assert resp.status == 413
            body = await resp.json()
            assert body["ok"] is False
            assert "16 MB" in body["error"]

    asyncio.run(_run())


def test_audio_stream_ws_supports_cancel_and_enforces_size_limit():
    from jaeger_gateway.compat.hermes.phone_api_local_models import (
        register_phone_local_models_and_audio_routes,
    )

    async def _run():
        app = web.Application()
        transcribe_calls = 0

        async def _allow(_req: web.Request) -> str:
            return "dev-test"

        def _fake_transcribe(raw: bytes, *, require_speaker_gate: bool = True) -> dict:
            nonlocal transcribe_calls
            transcribe_calls += 1
            return {"transcript": f"len={len(raw)}", "provider": "mlx_whisper"}

        register_phone_local_models_and_audio_routes(
            app,
            require_auth=_allow,
            transcribe_clip_fn=_fake_transcribe,
            synthesize_fn=lambda text, *, voice="": b"mp3-bytes",
        )

        async with TestClient(TestServer(app)) as client:
            # 1. speak-stream cancel / barge_in frame acknowledged cleanly
            async with client.ws_connect("/api/audio/speak-stream") as ws:
                await ws.send_json({"type": "barge_in"})
                msg = await ws.receive_json()
                assert msg == {"type": "cancelled"}

            # 2. transcribe-stream cancel frame clears buffer without calling STT
            async with client.ws_connect("/api/audio/transcribe-stream") as ws:
                await ws.send_bytes(b"partial-audio")
                await ws.send_json({"type": "cancel"})
                msg = await ws.receive_json()
                assert msg == {"type": "cancelled"}
            assert transcribe_calls == 0

            # 3. transcribe-stream rejects > 16 MB stream cleanly
            async with client.ws_connect("/api/audio/transcribe-stream") as ws:
                chunk = b"a" * (4 * 1024 * 1024)
                for _ in range(4):
                    await ws.send_bytes(chunk)
                await ws.send_bytes(b"overflow")
                msg = await ws.receive_json()
                assert msg["type"] == "error"
                assert "16 MB" in msg["detail"]
            assert transcribe_calls == 0

    asyncio.run(_run())


def test_speak_stream_ws_concurrent_barge_in_interrupts_mid_synthesis(monkeypatch):
    """Regression test for BUG-005 & BUG-012: barge_in interrupts Kokoro streaming mid-synthesis."""
    import jaeger_gateway.compat.hermes.phone_api_local_models as lm_mod
    from jaeger_gateway.compat.hermes.phone_api_local_models import (
        register_phone_local_models_and_audio_routes,
    )

    monkeypatch.setattr(lm_mod, "kokoro_mlx_available", lambda: True)
    first_chunk_sent = threading.Event()
    cancelled_mid_stream = threading.Event()

    def _slow_pcm_stream(text: str, *, voice: str = "", cancel_event: threading.Event | None = None):
        yield b"\x01\x00" * 512, 24000, "kokoro_mlx"
        first_chunk_sent.set()
        for _ in range(40):
            if cancel_event is not None and cancel_event.is_set():
                cancelled_mid_stream.set()
                return
            time.sleep(0.02)
        yield b"\x02\x00" * 512, 24000, "kokoro_mlx"

    monkeypatch.setattr(lm_mod, "synthesize_pcm_stream", _slow_pcm_stream)

    async def _run():
        app = web.Application()

        async def _allow(_req: web.Request) -> str:
            return "dev-test"

        register_phone_local_models_and_audio_routes(app, require_auth=_allow)

        async with TestClient(TestServer(app)) as client, client.ws_connect("/api/audio/speak-stream") as ws:
                await ws.send_json({"type": "speak", "text": "Sentence one. Sentence two.", "format": "pcm"})
                meta = await ws.receive_json()
                assert meta["type"] == "meta"
                assert meta["provider"] == "kokoro_mlx"
                assert meta["mime_type"] == "audio/pcm"
                assert meta["sample_rate"] == 24000

                first_bin = await ws.receive()
                assert first_bin.type == WSMsgType.BINARY
                assert len(first_bin.data) == 1024

                # Send barge_in WHILE the synthesizer is still waiting to produce chunk 2
                t0 = time.perf_counter()
                await ws.send_json({"type": "barge_in"})
                ack = await ws.receive_json()
                elapsed = time.perf_counter() - t0
                assert ack == {"type": "cancelled"}
                assert elapsed < 0.5, f"barge_in waited too long ({elapsed:.2f}s)"
                assert cancelled_mid_stream.is_set()

    asyncio.run(_run())


def test_droid_voice_uses_in_process_mlx_stt_without_ffmpeg_for_16k_wav(monkeypatch):
    """Regression test for BUG-006: 16 kHz mono WAV bypasses ffmpeg and uses VoiceEngineRegistry."""
    from types import SimpleNamespace

    import jaeger_gateway.droid_voice as dv

    called_paths = []
    fake_reg = SimpleNamespace(
        transcribe=lambda p, sample_rate=16000: (called_paths.append(p), SimpleNamespace(text="Open the pod bay doors", engine="whisper"))[1]
    )
    monkeypatch.setattr(dv, "build_default_voice_registry", lambda: fake_reg)
    monkeypatch.setattr(dv.shutil, "which", lambda _name: None)

    wav_bytes = pcm16_to_wav(b"\x00\x00" * 1600, sample_rate=16000)
    res = transcribe_clip(wav_bytes, require_speaker_gate=False)
    assert res["transcript"] == "Open the pod bay doors"
    assert res["provider"] == "whisper"
    assert len(called_paths) == 1


def test_hallucination_filter_catches_amara_org_and_sentence_splitter():
    assert is_whisper_hallucination("Subtitles by Amara.org community") is True
    chunks = split_speech_sentences("First sentence is here. Second sentence follows right after! Third one?")
    assert len(chunks) >= 2


def test_speak_stream_delivers_more_than_sixteen_chunks_and_done(monkeypatch):
    """Regression for D-2: >16 PCM chunks must all arrive and the stream must send done."""
    import jaeger_gateway.compat.hermes.phone_api_local_models as lm_mod
    from jaeger_gateway.compat.hermes.phone_api_local_models import (
        register_phone_local_models_and_audio_routes,
    )

    monkeypatch.setattr(lm_mod, "kokoro_mlx_available", lambda: True)

    def _many_chunks(text: str, *, voice: str = "", cancel_event: threading.Event | None = None):
        for i in range(25):
            yield bytes([i, 0]) * 4, 24000, "kokoro_mlx"

    monkeypatch.setattr(lm_mod, "synthesize_pcm_stream", _many_chunks)

    async def _run():
        app = web.Application()

        async def _allow(_req: web.Request) -> str:
            return "dev-test"

        register_phone_local_models_and_audio_routes(app, require_auth=_allow)
        async with TestClient(TestServer(app)) as client, client.ws_connect("/api/audio/speak-stream") as ws:
            await ws.send_json({"type": "speak", "text": "Long streamed reply.", "format": "pcm"})
            meta = await asyncio.wait_for(ws.receive_json(), timeout=3)
            assert meta["type"] == "meta"
            frames = []
            done = None
            while True:
                msg = await asyncio.wait_for(ws.receive(), timeout=3)
                if msg.type == WSMsgType.BINARY:
                    frames.append(msg.data)
                    continue
                if msg.type == WSMsgType.TEXT:
                    payload = json.loads(msg.data)
                    if payload.get("type") == "done":
                        done = payload
                        break
                    raise AssertionError(payload)
                raise AssertionError(msg.type)
            assert len(frames) == 25
            assert [frame[0] for frame in frames] == list(range(25))
            assert done is not None and done["type"] == "done"
            assert done["bytes"] == sum(len(frame) for frame in frames)

    asyncio.run(_run())


def test_macos_say_omits_kokoro_voice_id(monkeypatch, tmp_path):
    """Regression for D-3: Kokoro voice IDs must not be passed to macOS say -v."""
    import jaeger_gateway.local_voice_mlx as mlx_mod

    calls = []

    def _fake_which(name: str):
        return f"/usr/bin/{name}"

    def _fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if "-o" in cmd:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"aiff")
        else:
            Path(cmd[-1]).write_bytes(b"mp3-bytes")
        class _Proc:
            stdout = b"mp3-bytes"
        return _Proc()

    monkeypatch.setattr(mlx_mod.shutil, "which", _fake_which)
    monkeypatch.setattr(mlx_mod.subprocess, "run", _fake_run)
    monkeypatch.delenv("JAEGER_VOICE_TTS_VOICE", raising=False)

    out = mlx_mod.synthesize_macos_say_mp3("Hello fallback", voice="af_heart")
    assert out == b"mp3-bytes"
    say_cmd = calls[0]
    assert "-v" not in say_cmd
    assert "af_heart" not in say_cmd

    calls.clear()
    mlx_mod.synthesize_macos_say_mp3("Hello fallback", voice="Samantha")
    assert "-v" in calls[0]
    assert "Samantha" in calls[0]


def test_speak_route_returns_json_error_on_subprocess_failure(monkeypatch):
    """Regression for D-3: subprocess failures become a JSON 500 instead of escaping."""
    import subprocess as sp

    def _boom(text: str, *, voice: str = "") -> bytes:
        raise sp.CalledProcessError(1, ["say"])

    async def _run():
        app = web.Application()
        policy = GatewayAuthPolicy(allow_loopback_unauthenticated=True)
        register_chat_audio_routes(app, policy=policy, synthesize_fn=_boom)
        async with TestClient(TestServer(app)) as client:
            resp = await client.post("/api/audio/speak", json={"text": "Hello"})
            assert resp.status == 500
            body = await resp.json()
            assert body["ok"] is False
            assert body["error"]

    asyncio.run(_run())


def test_kokoro_lock_held_during_stream_and_released_on_cancel(monkeypatch):
    """Regression for D-4: shared Kokoro pipeline runs under _kokoro_lock and releases it."""
    import jaeger_gateway.local_voice_mlx as mlx_mod
    import numpy as np

    seen = []

    class _Result:
        def __init__(self):
            self.audio = np.zeros(16, dtype=np.float32)

    class _Engine:
        voice = "af_heart"
        sample_rate = 24000

        def _pipeline(self, sentence, voice="", speed=1.0):
            seen.append(mlx_mod._kokoro_lock.locked())
            yield _Result()
            seen.append(mlx_mod._kokoro_lock.locked())
            yield _Result()

    monkeypatch.setattr(mlx_mod, "_get_kokoro_engine", lambda: _Engine())

    chunks = list(mlx_mod.synthesize_pcm_stream("Hello lock."))
    assert len(chunks) == 2
    assert seen and all(seen)
    assert mlx_mod._kokoro_lock.locked() is False

    cancel = threading.Event()
    stream = mlx_mod.synthesize_pcm_stream("Hello lock.", cancel_event=cancel)
    first = next(stream)
    assert first[2] == "kokoro_mlx"
    assert mlx_mod._kokoro_lock.locked() is True
    cancel.set()
    stream.close()
    assert mlx_mod._kokoro_lock.locked() is False

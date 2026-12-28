from __future__ import annotations

import asyncio
import base64

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.routes_chat_audio import register_chat_audio_routes


def _make_app() -> web.Application:
    app = web.Application()
    policy = GatewayAuthPolicy(allow_loopback_unauthenticated=True)

    def _fake_transcribe(raw: bytes, *, require_speaker_gate: bool = True) -> dict:
        assert require_speaker_gate is False
        assert raw == b"fake-mp3-bytes"
        return {"transcript": "Hello Jaeger chat voice"}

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
            assert cfg["mode"] == "chained"
            assert cfg["stt"]["provider"] == "local_whisper"
            assert cfg["tts"]["provider"] == "macos_say"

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
            assert stt["transcript"] == "Hello Jaeger chat voice"
            assert stt["text"] == "Hello Jaeger chat voice"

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
            return {"transcript": f"len={len(raw)}"}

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

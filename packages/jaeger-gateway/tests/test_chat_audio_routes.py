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

"""Acceptance tests for /v1/avatar/loop/* routes, VoiceSessionHub reuse, SSE stream, and viseme frames."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import local_voice_mlx as mlx_mod
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.routes_avatar_loop import (
    AVATAR_LOOP_MANAGER_KEY,
    register_avatar_loop_routes,
)
from jaeger_gateway.voice_session_hub import VOICE_SESSION_HUB_KEY, VoiceSessionHub


class _FakeStore:
    def get_active_session_for_agent(self, _agent_id: str) -> dict[str, object]:
        return {"id": "conv-lead-avatar", "generation": 2}


@pytest.mark.asyncio
async def test_avatar_loop_routes_reuse_voice_session_and_stream_sse(tmp_path: Path) -> None:
    hub = VoiceSessionHub(store=_FakeStore(), state_dir=tmp_path)
    # Pre-open G's shared VoiceSession so Avatar Loop reuses it
    opened_voice, _ = hub.open_session(door="composer")

    app = web.Application()
    app[VOICE_SESSION_HUB_KEY] = hub
    register_avatar_loop_routes(app, policy=GatewayAuthPolicy(allow_loopback_unauthenticated=True))

    async with TestClient(TestServer(app)) as client:
        r_start = await client.post("/v1/avatar/loop/start", json={"character_id": "ares"})
        assert r_start.status == 200
        data = await r_start.json()
        assert data["ok"] is True
        assert data["character_id"] == "ares"
        assert data["session_id"] == "conv-lead-avatar"
        assert data["voice_session_id"] == opened_voice.voice_session_id
        assert data["state"] == "listening"
        loop_id = data["loop_id"]

        # Switch character
        r_char = await client.put(f"/v1/avatar/loop/{loop_id}/character", json={"character_id": "lyra"})
        assert r_char.status == 200
        char_data = await r_char.json()
        assert char_data["ok"] is True and char_data["character_id"] == "lyra"

        # Publish viseme and handoff events and read SSE snapshot
        mgr = app[AVATAR_LOOP_MANAGER_KEY]
        mgr.emit_event(loop_id, "avatar.viseme", {"t_ms": 25.0, "viseme": "aa", "weight": 0.85})
        mgr.emit_event(loop_id, "avatar.handoff", {"run_id": "run-9", "status": "working"})

        r_sse = await client.get(f"/v1/avatar/loop/{loop_id}/events?once=1")
        assert r_sse.status == 200
        assert "text/event-stream" in r_sse.headers["Content-Type"]
        body = await r_sse.text()
        assert "event: avatar.loop.state" in body
        assert "event: avatar.cue" in body
        assert "event: avatar.viseme" in body
        assert "event: avatar.handoff" in body

        # Stop loop
        r_stop = await client.post(f"/v1/avatar/loop/{loop_id}/stop")
        assert r_stop.status == 200
        stop_data = await r_stop.json()
        assert stop_data["ok"] is True and stop_data["state"] == "off"


def test_synthesize_pcm_stream_emits_visemes_frame_before_each_pcm_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeEngine:
        voice = "af_heart"
        sample_rate = 24000

        def _pipeline(self, _sentence: str, voice: str = "", speed: float = 1.0):
            yield SimpleNamespace(
                audio=np.ones(2400, dtype=np.float32) * 0.2,
                phonemes="ma",
                pred_dur=[3, 2, 2, 1],
            )

    monkeypatch.setattr(mlx_mod, "_get_kokoro_engine", lambda: _FakeEngine())

    # Default mode remains backward-compatible 3-tuple stream
    compat_items = list(mlx_mod.synthesize_pcm_stream("Hello Ares."))
    assert len(compat_items) == 1
    pcm, sr, prov = compat_items[0]
    assert isinstance(pcm, bytes) and sr == 24000 and prov == "kokoro_mlx"

    # include_visemes=True emits a visemes frame immediately before each PCM chunk
    viseme_items = list(mlx_mod.synthesize_pcm_stream("Hello Ares.", include_visemes=True))
    assert len(viseme_items) == 2
    assert isinstance(viseme_items[0], dict)
    assert viseme_items[0]["type"] == "visemes"
    assert viseme_items[0]["source"] == "pred_dur"
    assert len(viseme_items[0]["visemes"]) == 4
    assert isinstance(viseme_items[1], tuple) and viseme_items[1][2] == "kokoro_mlx"

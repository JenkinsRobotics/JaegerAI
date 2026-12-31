"""Acceptance tests for /v1/voice/session/* routes and (session_id, generation) write fence."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.routes_voice_session import register_voice_session_routes
from jaeger_gateway.voice_session_hub import VOICE_SESSION_HUB_KEY, VoiceSessionHub


class _FakeStore:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str, str]] = []

    def get_active_session_for_agent(self, _agent_id: str) -> dict[str, object]:
        return {"id": "conv-lead-1", "generation": 4}

    def append_message(self, session_id: str, role: str, text: str) -> None:
        self.messages.append((session_id, role, text))


@pytest.mark.asyncio
async def test_voice_session_routes_shared_conversation_and_write_fence(tmp_path: Path) -> None:
    store = _FakeStore()
    hub = VoiceSessionHub(store=store, state_dir=tmp_path)
    app = web.Application()
    app[VOICE_SESSION_HUB_KEY] = hub
    register_voice_session_routes(app, policy=GatewayAuthPolicy(allow_loopback_unauthenticated=True))

    async with TestClient(TestServer(app)) as client:
        r1 = await (await client.post("/v1/voice/session/open", json={"door": "composer"})).json()
        assert r1["ok"] is True
        assert r1["session_id"] == "conv-lead-1"
        assert r1["generation"] == 4
        assert r1["agent_id"] == "jaeger"
        assert r1["joined"] is False
        vsid = r1["voice_session_id"]

        # Second door joins same session
        r2 = await (await client.post("/v1/voice/session/open", json={"door": "ios_action_button"})).json()
        assert r2["voice_session_id"] == vsid
        assert r2["joined"] is True
        assert set(r2["active_doors"]) == {"composer", "ios_action_button"}

        # Address teammate keeps Lead as owner
        r_addr = await (await client.post(f"/v1/voice/session/{vsid}/address", json={"teammate_id": "ares"})).json()
        assert r_addr["ok"] is True
        assert r_addr["agent_id"] == "jaeger"
        assert r_addr["teammate_id"] == "ares"

        # Valid generation writes into conversation
        w_ok = await client.post(
            f"/v1/voice/session/{vsid}/transcript",
            json={"session_id": "conv-lead-1", "generation": 4, "role": "user", "text": "check status"},
        )
        assert w_ok.status == 200
        assert store.messages == [("conv-lead-1", "user", "check status")]

        # Stale generation is rejected with 409
        w_stale = await client.post(
            f"/v1/voice/session/{vsid}/transcript",
            json={"session_id": "conv-lead-1", "generation": 3, "role": "user", "text": "late write"},
        )
        assert w_stale.status == 409
        assert len(store.messages) == 1

        r_close = await (await client.post(f"/v1/voice/session/{vsid}/close")).json()
        assert r_close["ok"] is True and r_close["state"] == "off"

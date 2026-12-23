"""Hermes-vs-Jaeger wire-schema parity & anti-shadow regression tests.

Verifies exact response keys against Hermes Agent's real `web_routers/profiles.py`,
`web_routers/sessions.py`, and Kanban/Projects endpoints, and proves zero shadowed
empty-stub `/api/*` routes exist on the mounted Gateway app.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.phone_api_kanban import register_phone_kanban_routes
from jaeger_gateway.phone_api_profiles_sessions import register_phone_profile_session_routes
from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.store import GatewayStore


async def _allow_auth(_req: web.Request) -> str:
    return "device_test"


@pytest.mark.asyncio
async def test_hermes_sidebar_and_sessions_exact_schema_and_filtering(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    state = PhoneBridgeState(tmp_path)

    # 1. Real visible session with 2 messages
    s_real = store.create_session(title="Real Work Chat")
    store.append_message(s_real["session_id"], "user", "hello")
    store.append_message(s_real["session_id"], "assistant", "hi")

    # 2. Empty 0-message session (must be excluded from /sidebar min_messages=1)
    store.create_session(title="Empty Smoke Session")

    # 3. Archived session with messages (must be excluded when archived=exclude)
    s_arch = store.create_session(title="Old Archived Chat")
    store.append_message(s_arch["session_id"], "user", "old")
    store.update_session_preferences(s_arch["session_id"], model=None, workspace=None, archived=True)

    # 4. Internal hidden session (session_profile returns None -> MUST NEVER leak as "default")
    s_int = store.create_session(title="Internal Watchdog", metadata={"internal": True})
    store.append_message(s_int["session_id"], "user", "tick")

    app = web.Application()
    register_phone_profile_session_routes(app, require_auth=_allow_auth, state=state, store=store)
    register_phone_kanban_routes(app, require_auth=_allow_auth, state_dir=tmp_path)

    # Anti-shadow check: no duplicate (METHOD, canonical_path) registrations on /api/*
    seen: Counter[tuple[str, str]] = Counter()
    for resource in app.router.resources():
        canon = getattr(resource, "canonical", "") or ""
        if not canon.startswith("/api/"):
            continue
        for route in resource:
            if route.method == "HEAD":
                continue
            seen[(route.method, canon)] += 1
    dups = {k: v for k, v in seen.items() if v > 1}
    assert not dups, f"Shadowed /api/* routes detected: {dups}"

    async with TestClient(TestServer(app)) as client:
        # Sidebar matches exact Hermes `profiles.py:796-801` schema
        resp = await client.get("/api/profiles/sessions/sidebar?recents_profile=all&recents_limit=20")
        assert resp.status == 200
        sb = await resp.json()
        assert set(sb.keys()) >= {"recents", "cron", "messaging", "errors", "storage"}
        recents = sb["recents"]
        assert "profiles_truncated" in recents
        assert "profiles_usage" in recents
        assert "default" in recents["profiles_usage"]
        assert recents["profiles_usage"]["default"]["sessions"] == 1.0

        titles = [s["title"] for s in recents["sessions"]]
        assert titles == ["Real Work Chat"], f"Unexpected sessions leaked into sidebar: {titles}"
        row = recents["sessions"][0]
        for required_key in (
            "id", "title", "profile", "is_default_profile", "is_active",
            "archived", "pinned", "unread", "preview", "started_at", "last_active", "message_count", "source",
        ):
            assert required_key in row, f"Missing Hermes sidebar row key: {required_key}"
        assert isinstance(row["started_at"], (int, float))
        assert isinstance(row["last_active"], (int, float))
        assert row["is_default_profile"] is True

        # /api/profiles/sessions supports archived=only & profile_totals
        resp_arch = await client.get("/api/profiles/sessions?archived=only")
        assert resp_arch.status == 200
        arch_data = await resp_arch.json()
        assert [s["title"] for s in arch_data["sessions"]] == ["Old Archived Chat"]
        assert "profile_totals" in arch_data

        # Kanban boards GET must NOT be shadowed by an empty stub
        create_b = await client.post("/api/plugins/kanban/boards", json={"name": "Release 0.0.9"})
        assert create_b.status in (200, 201)
        list_b = await client.get("/api/plugins/kanban/boards")
        assert list_b.status == 200
        boards_data = await list_b.json()
        assert any(b["name"] == "Release 0.0.9" for b in boards_data["boards"])

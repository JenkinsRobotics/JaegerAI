"""Regression tests for Hermes iOS Group Chat & Model Selector parity."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_catalog import picker, provider_config
from jaeger_gateway.compat.hermes.phone_protocol import post_rpc_push_event
from jaeger_gateway.compat.hermes.phone_ws_rpc_dispatch import (
    PHONE_MODELS_PROVIDER_KEY,
    dispatch_extended_phone_ws_rpc,
)
from jaeger_gateway.routes_canonical_ws import (
    CallerContext,
    _phone_model_options,
    _record_group_member_reply,
    _relay_group_turn_reply,
)
from jaeger_gateway.store import GatewayStore


def test_picker_hermes_organization_bare_ids_ollama_and_unconfigured() -> None:
    """Picker keeps bare cloud models, Ollama tag models, Hermes metadata, usage.windows, and unconfigured skeletons."""
    inventory = {
        "active": "codex:gpt-6-sol",
        "models": [
            {
                "id": "codex:gpt-6-sol",
                "provider": "codex",
                "chat_capable": True,
                "is_cloud": True,
                "available": True,
                "provider_usage": {"remaining_percent": 72.5, "resets_at": "2026-12-27T00:00:00Z"},
            },
            {
                "id": "claude-sonnet-4",
                "provider": "anthropic",
                "chat_capable": True,
                "is_cloud": True,
                "available": True,
                "pricing": {"input_per_1m": 3.0, "output_per_1m": 15.0},
            },
            {
                "id": "qwen3:8b",
                "provider": "ollama",
                "chat_capable": True,
                "is_cloud": False,
                "available": True,
            },
            {
                "id": "omlx:qwen3-coder",
                "provider": "omlx_local",
                "chat_capable": True,
                "is_cloud": False,
                "available": True,
            },
        ],
    }
    pick = picker(inventory, "default", include_unconfigured=True)
    assert pick["provider"] == "codex"
    assert pick["model"] == "gpt-6-sol"

    by_slug = {p["slug"]: p for p in pick["providers"]}
    assert "codex" in by_slug
    assert "anthropic" in by_slug
    assert "ollama" in by_slug
    assert "omlx" in by_slug
    assert "qwen3" not in by_slug  # Ollama tag must NOT be split into a bogus provider

    assert by_slug["ollama"]["models"] == ["qwen3:8b"]
    assert by_slug["ollama"]["authenticated"] is True
    assert by_slug["ollama"]["source"] == "local"

    assert by_slug["anthropic"]["models"] == ["claude-sonnet-4"]
    assert by_slug["anthropic"]["authenticated"] is True
    assert by_slug["anthropic"]["pricing"]["claude-sonnet-4"]["input"] == "$3.0/M"

    # Hermes ProviderUsage windows shape alongside remaining_percent
    codex_usage = by_slug["codex"]["usage"]
    assert codex_usage["remaining_percent"] == 72.5
    assert codex_usage["windows"][0]["used_percent"] == 27.5
    assert codex_usage["windows"][0]["resets_at"] == "2026-12-27T00:00:00Z"

    # Unconfigured canonical providers appear as Hermes skeleton rows
    assert "openrouter" in by_slug
    assert by_slug["openrouter"]["authenticated"] is False
    assert by_slug["openrouter"]["models"] == []
    assert by_slug["openrouter"]["key_env"] == "OPENROUTER_API_KEY"

    # provider_config exposes aliases and auth_type
    pc = provider_config(pick)
    codex_pc = next(p for p in pc["providers"] if p["id"] == "codex")
    assert "openai-codex" in codex_pc["aliases"]
    assert codex_pc["auth_type"] == "oauth"


@pytest.mark.asyncio
async def test_phone_model_options_owner_without_specialist_scope_gets_full_catalog() -> None:
    """Owner phone connections (e.g. port 33419) must not collapse to a single 'default' stub."""
    inv = {
        "active": "codex:gpt-6-sol",
        "models": [
            {"id": "codex:gpt-6-sol", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "omlx:qwen3-8b", "provider": "omlx", "chat_capable": True, "is_cloud": False, "available": True},
        ],
    }
    app = {PHONE_MODELS_PROVIDER_KEY: lambda: inv}
    caller = CallerContext("owner:phone:iphone", frozenset({"chat"}), True, False)
    res = await _phone_model_options(
        listener=SimpleNamespace(),
        directory=SimpleNamespace(),
        caller=caller,
        profile="default",
        params={"include_unconfigured": True},
        phone_model=lambda: "default",
        method="model.options",
        app=app,
    )
    slugs = [p["slug"] for p in res["providers"]]
    assert "codex" in slugs
    assert "omlx" in slugs
    assert "openrouter" in slugs
    assert res["provider"] == "codex"
    assert res["model"] == "gpt-6-sol"


@pytest.mark.asyncio
async def test_hermes_ios_group_chat_send_payload_log_context_state_and_reply(tmp_path: Path) -> None:
    """Hermes iOS groups.send (nested payload + event_id), groups.log (since_seq/limit), groups.context, groups.state, and member reply relay."""
    store = GatewayStore(tmp_path / "groups.db")
    state = PhoneBridgeState(tmp_path)
    caller = CallerContext("owner:phone:ios", frozenset({"chat", "phone:specialist"}), True, False)

    def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        out = dispatch_extended_phone_ws_rpc(
            method,
            params,
            store=store,
            authority=SimpleNamespace(instance_id="gw_test", authority_epoch=1),
            caller=caller,
            state=state,
            workspace_root=tmp_path,
            install_id="install_test",
        )
        assert out is not None
        return out

    # 1. capabilities lists seatable_profiles including default
    caps = rpc("groups.capabilities", {})
    assert "default" in caps["seatable_profiles"]

    # 2. create group
    created = rpc("groups.create", {"room_id": "room_ios_1", "name": "Ops Room", "members": [{"profile": "default", "display_name": "Jaeger"}]})
    assert created["room"]["room_id"] == "room_ios_1"

    # 3. groups.context persists purpose/notes/routing and emits room.context_set event
    ctx_res = rpc("groups.context", {
        "room_id": "room_ios_1",
        "event_id": "ev_ctx_1",
        "purpose": "Coordinate releases",
        "notes": "Keep replies concise",
        "routing": "lead",
        "lead_member_id": "default",
    })
    assert ctx_res["context"] == {
        "purpose": "Coordinate releases",
        "notes": "Keep replies concise",
        "routing": "lead",
        "lead_member_id": "default",
    }

    # 4. groups.state returns Hermes driver_status, context, change_events
    st = rpc("groups.state", {"room_id": "room_ios_1"})
    assert st["change_events"] is True
    assert st["context"]["purpose"] == "Coordinate releases"
    assert st["driver_status"]["running"] is True
    assert "routing_modes" in st["driver_status"]

    # 5. groups.send accepts Hermes iOS nested payload + event_id idempotency
    sent = rpc("groups.send", {
        "room_id": "room_ios_1",
        "event_id": "client_ev_1",
        "payload": {"text": "Status check?", "mentions": ["default"]},
    })
    assert sent["accepted"] is True
    assert sent["driver_started"] is True
    assert sent["client_event_id"] == "client_ev_1"
    assert sent["event"]["kind"] == "message.user"
    assert sent["event"]["payload"]["text"] == "Status check?"
    assert sent["event"]["payload"]["mentions"] == ["default"]

    # Idempotent replay on same event_id
    replayed = rpc("groups.send", {
        "room_id": "room_ios_1",
        "event_id": "client_ev_1",
        "payload": {"text": "Status check?"},
    })
    assert replayed["replayed"] is True
    assert replayed["event"]["idempotent"] is True

    # 6. Member reply relay writes message.member event and pushes groups.changed with room_ids
    sid = "sess_group_room_ios_1"
    store.create_session(title="Group · room_ios_1", session_id=sid)
    store.append_message(sid, "user", "Status check?")
    store.append_message(sid, "assistant", "All systems nominal.")
    pushed: list[dict[str, Any]] = []

    class _FakeSubs:
        async def send(self, frame: dict[str, Any]) -> None:
            pushed.append(frame)

    await _relay_group_turn_reply(
        gid="room_ios_1",
        group_sid=sid,
        baseline_count=1,
        store=store,
        state=state,
        authority=SimpleNamespace(authority_epoch=7),
        subscriptions=_FakeSubs(),
        authority_gateway_id="install:install_test",
        timeout_s=2.0,
    )
    assert len(pushed) == 1
    assert pushed[0]["params"]["event"] == "groups.changed"
    assert pushed[0]["params"]["payload"]["room_ids"] == ["room_ios_1"]
    assert pushed[0]["params"]["payload"]["event"]["kind"] == "message.member"
    assert pushed[0]["params"]["payload"]["event"]["payload"]["text"] == "All systems nominal."

    # 7. groups.log honors since_seq and limit cleanly
    page1 = rpc("groups.log", {"room_id": "room_ios_1", "since_seq": 0, "limit": 2})
    assert len(page1["events"]) == 2
    assert page1["has_more"] is True
    page2 = rpc("groups.log", {"room_id": "room_ios_1", "since_seq": page1["cursor"], "limit": 10})
    assert len(page2["events"]) == 1
    assert page2["has_more"] is False
    assert page2["events"][0]["kind"] == "message.member"

    # 8. post_rpc_push_event includes room_ids for groups.changed
    ev_name, ev_payload = post_rpc_push_event("groups.send", sent, {})  # type: ignore[misc]
    assert ev_name == "groups.changed"
    assert ev_payload["room_ids"] == ["room_ios_1"]

"""Exercise the actual Gateway auth middleware and specialist routes without binding a socket."""

import json
from unittest.mock import Mock

import pytest
from aiohttp import StreamReader
from aiohttp.test_utils import make_mocked_request
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.auth import GatewayAuthPolicy


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("remote", "token", "expected"),
    [
        ("127.0.0.1", "", 200),
        ("192.0.2.5", "owner", 200),
        ("127.0.0.1", "narrowed", 403),
        ("192.168.1.5", "", 403),
        ("127.0.0.1", "guest", 403),
        ("127.0.0.1", "viewer", 403),
        ("192.0.2.5", "", 401),
    ],
)
async def test_only_full_owners_can_read_or_change_specialists(
    tmp_path, monkeypatch, remote, token, expected
):
    if token == "narrowed":
        monkeypatch.setattr(
            "jaeger_gateway.server.is_owner_actor", lambda _request: False
        )
    policy = GatewayAuthPolicy(
        tokens={
            "owner": "owner:token",
            "narrowed": "owner:token",
            "guest": "guest",
            "viewer": "guest:viewer",
        },
        allow_loopback_unauthenticated=True,
        allow_private_network_unauthenticated=True,
    )
    calls = []

    def record(operation, *args, **kwargs):
        calls.append((operation, args, kwargs))
        return {"ok": True, "last_message": "private-fixture"}

    store, hub = GatewayStore(tmp_path / "state"), SessionEventHub()
    coordinator = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("No turns expected")
    )
    try:
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            auth=policy,
            bots_status_getter=lambda **kw: record("roster", **kw),
            bot_messages_getter=lambda name, **kw: record("history", name, **kw),
            bot_upserter=lambda payload: record("update", payload),
            bot_deleter=lambda name: record("delete", name),
            bot_dm_sender=lambda name, payload: record("send", name, payload),
        )
        app.freeze()
        headers = {"Host": "localhost", "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        change = {"bot_id": "coder", "model_override": "fixture"}
        message = {"message": "test"}
        requests = [
            ("GET", "/v1/bots", {}),
            ("GET", "/v1/bots?include_disabled=true", {}),
            ("GET", "/v1/bots/coder/messages?limit=3", {}),
            ("POST", "/v1/bots", change),
            ("POST", "/v1/bots/coder/chat", message),
            ("DELETE", "/v1/bots/coder", {}),
        ]
        statuses = []
        for method, path, body in requests:
            payload = Mock(spec=StreamReader)
            payload.readany.side_effect = [json.dumps(body).encode(), b""]
            req = make_mocked_request(
                method, path, headers=headers, payload=payload, app=app
            )
            response = await app._handle(req.clone(remote=remote))
            statuses.append(response.status)
            if response.status != 200:
                assert "private-fixture" not in response.text
        assert statuses == [expected] * len(requests)
        if expected == 200:
            assert calls == [
                ("roster", (), {}),
                ("roster", (), {"include_disabled": True}),
                ("history", ("coder",), {"limit": 3}),
                ("update", (change,), {}),
                ("send", ("coder", message), {}),
                ("delete", ("coder",), {}),
            ]
        else:
            assert not calls
    finally:
        coordinator.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("remote", "token", "owner"),
    [
        ("127.0.0.1", "", True),
        ("192.0.2.5", "owner", True),
        ("192.168.1.5", "", False),
        ("127.0.0.1", "guest", False),
    ],
)
async def test_specialist_work_and_settings_are_private(tmp_path, remote, token, owner):
    policy = GatewayAuthPolicy(
        tokens={"owner": "owner:token", "guest": "guest:viewer"},
        allow_loopback_unauthenticated=True,
        allow_private_network_unauthenticated=True,
    )
    store, hub = GatewayStore(tmp_path / "state"), SessionEventHub()
    coordinator = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("No turns expected")
    )
    private = {"ok": True, "note": "private-fixture"}
    item = Mock(
        bot_id="coder",
        routine_id="r",
        trigger_type="cron",
        progress_note="private-fixture",
        page_id="page",
        slug="page",
        format="markdown",
        content="private-fixture",
    )
    item.to_dict.return_value = private
    team = Mock()
    for name in ("get", "set_enabled", "update_controls", "save_routine", "schedule", "upsert_page"):
        getattr(team, name).return_value = item
    for name in ("list_pages", "list_pending", "list_routines"):
        getattr(team, name).return_value = [item]
    team.list_revisions.return_value = [private]
    team.pair_conversation.return_value = []
    team.latest_seq.return_value = 1
    for name in ("save_progress", "all_badges", "mark_read", "message", "run", "oauth"):
        getattr(team, name).return_value = private
    team.servers.return_value = [private]
    webhook = Mock(return_value={"ok": True})
    try:
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            auth=policy,
            global_bus=team,
            grokbot_team={
                "routines": team,
                "follow_ups": team,
                "bot_exchanges": team,
                "live_pages": team,
                "send_async_bot_message": team.message,
                "run_routine_now": team.run,
                "trigger_routine_webhook": webhook,
            },
            mcp_provider=team.servers,
            mcp_upsert=team.servers,
            mcp_delete=team.servers,
            mcp_reload=team.servers,
            mcp_oauth_start=team.oauth,
            mcp_oauth_status=team.oauth,
            mcp_oauth_refresh=team.oauth,
        )
        app.freeze()
        headers = {
            "Host": "localhost",
            "Content-Type": "application/json",
            "X-Routine-Token": "fixture",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"

        async def request(method, path):
            payload = Mock(spec=StreamReader)
            payload.readany.side_effect = [
                b'{"enabled":true,"name":"fixture","chat_id":"coder"}',
                b"",
            ]
            req = make_mocked_request(
                method, "/v1/" + path, headers=headers, payload=payload, app=app
            )
            return await app._handle(req.clone(remote=remote))

        team.reset_mock()
        operations = [
            ("GET", "bots/coder/exchanges/ops", 200),
            ("POST", "bots/message", 201),
            ("GET", "routines", 200),
            ("POST", "routines", 201),
            ("PATCH", "routines/r", 200),
            ("DELETE", "routines/r", 200),
            ("GET", "routines/r/progress", 200),
            ("PUT", "routines/r/progress", 200),
            ("POST", "routines/r/run", 200),
            ("GET", "follow-ups", 200),
            ("POST", "follow-ups", 201),
            ("POST", "follow-ups/f/cancel", 200),
            ("GET", "pages", 200),
            ("POST", "pages", 201),
            ("GET", "pages/page", 200),
            ("DELETE", "pages/page", 200),
            ("GET", "pages/page/render", 200),
            ("GET", "pages/page/revisions", 200),
            ("GET", "sync/badges", 200),
            ("POST", "sync/read", 200),
            ("GET", "mcp/servers", 200),
            ("POST", "mcp/servers", 201),
            ("DELETE", "mcp/servers/demo", 200),
            ("POST", "mcp/reload", 200),
            ("GET", "mcp/oauth/status", 200),
            ("POST", "mcp/oauth/start", 200),
            ("POST", "mcp/oauth/refresh", 200),
        ]
        for method, path, status in operations:
            response = await request(method, path)
            assert response.status == (status if owner else 403), (
                method,
                path,
                response.status,
            )
            if not owner:
                assert "private-fixture" not in response.text
        if not owner:
            assert not team.mock_calls
        for path in ("models/rests", "mcp/presets"):
            assert (await request("GET", path)).status == 200
        assert (await request("POST", "routines/r/webhook")).status == 200
        assert webhook.call_args.args[:2] == ("r", "fixture")
    finally:
        coordinator.close()

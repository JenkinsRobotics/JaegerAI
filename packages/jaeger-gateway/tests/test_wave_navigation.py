"""Offline navigation contract, with explicit substitutes for optional readers."""

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY

pytestmark = pytest.mark.asyncio
ROOT = "/v1/navigation/"


def client(store, actor="owner:token", scope="*", **options):
    from jaeger_gateway.routes_navigation import register_navigation_routes

    @web.middleware
    async def identity(request, handler):
        request[ACTOR_KEY] = actor
        request[SCOPES_KEY] = frozenset([scope])
        return await handler(request)

    app = web.Application(middlewares=[identity])
    register_navigation_routes(app, store, **options)
    return TestClient(TestServer(app))


async def test_status_does_not_invent_badges():
    async with client(object()) as api:
        response = await api.get(ROOT + "status")
        assert response.status == 200
        assert await response.json() == {"ok": True}


async def test_delivery_receipts(tmp_path):
    from jaeger_gateway.navigation_inbox import InboxStore
    inbox = InboxStore(tmp_path / 'mail.db', owner_id='test', connection_id='fixture', profile_id='test')
    inbox.initialize()
    for key in ('a', 'b'):
        inbox.deliver(delivery_id=key, session_id='chat', job_name='example', delivered_at=1, result=key)
    pair = dict(session_id='chat', delivery_id='b')
    action = dict(id='inbox', action='read', input=dict(pair, unread=False))
    async with client(object(), inbox=inbox, scope='read') as api:
        assert (await api.post(ROOT + 'action', json=action)).status == 403
    async with client(object(), inbox=inbox) as api:
        assert (await (await api.get(ROOT+'status')).json())['inbox_unread'] == 2
        detail = await api.post(ROOT+'read', json=dict(id='inbox', params=pair))
        assert (await detail.json())['result'] == 'b'
        assert inbox.unread_count() == 2
        for invalid in (dict(pair, unread=0), dict(pair, unread=False, owner_id='test')):
            assert (await api.post(ROOT+'action', json=dict(action, input=invalid))).status == 400
        assert (await api.post(ROOT+'action', json=action)).status == 200
        assert inbox.unread_count() == 1


async def test_diagram_access_uses_owner_session_and_message(tmp_path):
    from jaeger_gateway.store import GatewayStore
    from jaeger_gateway.visuals import extract_reply_visuals

    store = GatewayStore(tmp_path / "store.db")
    store.create_session(session_id="mine", title="Private")
    answer = "```mermaid\nflowchart LR\nA --> B\n```"
    store.append_message("mine", "assistant", answer, metadata={"visuals": extract_reply_visuals(answer)})
    body = dict(id="library", params={})
    async with client(store) as api:
        row, = (await (await api.post(ROOT + "read", json=body)).json())["items"]
        body["params"] = dict(id=row["id"], sessionId="mine", preview="diagram")
        result = await api.post(ROOT + "read", json=body)
        assert (await result.json())["text"] == "flowchart LR\nA --> B"
        wrong = dict(body, params={**body["params"], "sessionId": "another"})
        assert (await api.post(ROOT + "read", json=wrong)).status == 404
    for identity in (dict(scope="read"), dict(actor="channel:other")):
        async with client(store, **identity) as api:
            assert (await api.post(ROOT + "read", json=body)).status == 403

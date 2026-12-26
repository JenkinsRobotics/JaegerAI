import pytest
from jaeger_gateway.compat.hermes.phone_profiles import home_id
from jaeger_gateway.dispatch import promote
from jaeger_gateway.store import GatewayStore, MAIN_CHAT_SESSION_ID


def test_switch(tmp_path):
    db = tmp_path / "gateway.db"
    store = GatewayStore(db)
    old = store.main_chat_session()["session_id"]
    new = store.create_session()["session_id"]
    for sid in (old, new):
        store.append_message(sid, "user", sid)
    promote(store, new, expected=old)
    store = GatewayStore(db)
    assert store.main_chat_session()["session_id"] == home_id("default", store) == new
    assert home_id("other", store) == "sess_phone_home_other"
    assert store.get_session(old)["status"] == "archived"
    assert not store.delete_session(new)
    assert new not in store.auto_archive_sessions(now=9000000000)
    for sid in (old, new):
        assert [m["content"] for m in store.list_messages(sid)] == [sid]
    promote(store, old, expected=new)
    assert store.dispatch_id == old
    assert store.get_session(old)["status"] == "idle"


def test_reject(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    old = store.main_chat_session()["session_id"]
    new = store.create_session(metadata={"private": True})["session_id"]
    for expected in (old, "stale"):
        with pytest.raises(ValueError):
            promote(store, new, expected=expected)
    assert store.dispatch_id == MAIN_CHAT_SESSION_ID
    assert store.get_session(old)["status"] == "idle"


def test_dispatch_api(tmp_path):
    import asyncio
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.routes_helpers import ACTOR_KEY
    from jaeger_gateway.routes_sessions import register_session_routes

    store = GatewayStore(tmp_path / 'gateway.db')
    old = store.main_chat_session()['session_id']
    new = store.create_session()['session_id']
    path = '/v1/chat/session/dispatch'
    body = {'expected': old, 'session_id': new}

    @web.middleware
    async def actor(request, handler):
        request[ACTOR_KEY] = role
        return await handler(request)

    async def run():
        nonlocal role
        app = web.Application(middlewares=[actor])
        register_session_routes(app, store=store, coordinator=None, hub=None)
        async with TestClient(TestServer(app)) as client:
            assert (await client.post(path, json=body)).status == 403
            role = 'owner:loopback'
            assert (await (await client.get(path)).json())['session_id'] == old
            assert (await client.post(path, json={})).status == 400
            assert (await client.post(path, json=body)).status == 200
            assert (await client.post(path, json=body)).status == 409
            rows = (await (await client.get("/v1/sessions?archived=include")).json())["sessions"]
            assert [r["session_id"] for r in rows if r["is_dispatcher"]] == [new]
            assert store.dispatch_id == new
            assert store.get_session(old)['status'] == 'archived'

    role = 'guest'
    asyncio.run(run())


def test_phone_dispatch_listing(tmp_path):
    from types import SimpleNamespace as NS
    from jaeger_gateway.compat.hermes.phone_directory import PhoneDirectory

    store = GatewayStore(tmp_path / 'gateway.db')
    old = store.main_chat_session()['session_id']
    new = store.create_session()['session_id']
    for sid in (old, new):
        store.append_message(sid, 'user', sid)
    authority = NS(_session_handle=lambda row, caller: dict(id=row['session_id'], execution_state='running'))
    directory = PhoneDirectory(store, authority, None)
    from jaeger_gateway.session_visibility import FULL_JOURNAL
    caller = NS(approvals=NS(sessions=FULL_JOURNAL))
    for previous, target in ((old, new), (new, old)):
        promote(store, target, expected=previous)
        for scope in ('stored', 'live'):
            visible = directory.listing(caller, 'default', dict(scope=scope, archived='include'))['sessions']
            assert target not in [r['id'] for r in visible]
            rows = directory.listing(caller, 'default', dict(scope=scope, archived='include', include_hidden=True))['sessions']
            assert [r['id'] for r in rows if r['is_dispatch']] == [target]
            assert [r['id'] for r in rows if r['is_home']] == [target]
            home_row = next(r for r in rows if r['id'] == target)
            assert home_row['title'] == 'Bot Chat' and home_row['hidden'] is True


def test_phone_home_tracks_promoted_dispatch(tmp_path):
    from aiohttp import web
    from jaeger_gateway import RunCoordinator, SessionEventHub
    from jaeger_gateway.compat.hermes.phone_transport import PHONE_SESSIONS
    from jaeger_gateway.routes_canonical_ws import register_canonical_ws_routes

    store, hub = GatewayStore(tmp_path / 'gateway.db'), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_a: {"ok": True, "content": ""})
    try:
        old = store.main_chat_session()['session_id']
        new = store.create_session(title='Promoted Main')['session_id']
        store.append_message(new, 'user', 'hello promoted')
        promote(store, new, expected=old)

        app = web.Application()
        register_canonical_ws_routes(app, store=store, coordinator=coordinator, hub=hub)
        phone_sessions = app[PHONE_SESSIONS]
        home = phone_sessions('dev1', 'phone.home', {})
        assert home['chat'] is not None
        assert home['chat']['session_id'] == new
        assert home['chat']['message_count'] == 1
    finally:
        coordinator.close()


def test_phone_http_dispatch(tmp_path):
    import asyncio
    import json
    from types import SimpleNamespace
    from jaeger_gateway.compat.hermes.phone_transport import PhoneListener

    class Listener(PhoneListener):
        async def authenticated(self, token):
            return 'test'

    row = dict(session_id='promoted', title='Chat', message_count=4, created_at=1, updated_at=2,
               is_home=True, is_dispatch=True)

    def listing(device, method, params):
        if method == 'phone.home':
            return dict(chat=row, model='test', provider='test')
        return dict(sessions=[row])

    listener = Listener(GatewayStore(tmp_path / 'test.db'), None, session_list=listing)
    request = SimpleNamespace(headers={'Authorization': 'Bearer test'}, query={})
    response = asyncio.run(listener.list_sessions(request))
    session, = json.loads(response.text)['sessions']
    assert session['id'] == 'promoted' and session['is_home'] and session['is_dispatch']
    profile, = asyncio.run(listener.profile_listing('test'))['profiles']
    assert profile['canonical_session']['is_dispatch']
    assert not profile.get('last_session')

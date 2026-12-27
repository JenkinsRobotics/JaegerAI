import asyncio
from urllib.parse import parse_qs, urlsplit

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway import plan_access
from jaeger_gateway.phone_transport import CHAT_WS, PHONE_SESSIONS, PhoneListener
from jaeger_gateway.routes_hermes_mobile import MobileBridgeStore
from jaeger_models import plan_responses


@pytest.mark.asyncio
async def test_local_account_callback_tool_proof_and_429(tmp_path, monkeypatch):
    access = plan_access.PlanAccess(tmp_path)
    activated = []
    attempt_url = await access.begin(activated.append)
    query = parse_qs(urlsplit(attempt_url).query)
    callback = query["redirect_uri"][0]
    assert query["client_id"] == ["dynamic_agent_client"]
    with pytest.raises(ValueError):
        access.token()
    monkeypatch.setattr(plan_access, "_exchange", lambda params: {
        "access_token": "fixture", "refresh_token": "renew", "scope": plan_access.GRANT,
    })
    monkeypatch.setattr(plan_access, "_validate", lambda data, issued, nonce: "fixture-account")
    class Catalog:
        def raise_for_status(self): pass
        def json(self): return {"models": [{"slug": "demo", "visibility": "list"}]}
    monkeypatch.setattr(plan_access.httpx, "get", lambda *a, **kw: Catalog())
    def probe(token, body, **kwargs):
        assert token == "fixture" and body["stream"] and not body["store"]
        assert body["tools"][0]["type"] == "namespace"
        if len(body["input"]) == 1:
            return {"output": [{"type":"function_call","name":"check_connection","call_id":"one","arguments":"{}"}]}
        return {"output": [{"type":"message", "content":[{"type":"output_text","text":body["input"][-1]["output"]}]}]}
    monkeypatch.setattr(plan_access, "stream_plan", probe)
    async with aiohttp.ClientSession() as client:
        bad = await client.get(callback, params={"state":"not-ours"})
        assert bad.status == 400 and not activated
        good = await client.get(callback, params={"state":query["state"][0],"code":"code","client_id":"issued"})
        assert good.status == 200
    await access.stop()
    assert activated == ["chatgpt:demo"]
    assert access.manager.usage_summary()["by_provider"][0]["requests"] == 2
    assert plan_access.PlanAccess(tmp_path).manager.get_connection("chatgpt")["qualified"]
    model = access.model(activated[0])
    attempts = []
    def exhausted(*args):
        attempts.append(1)
        raise plan_responses.PlanLimit()
    monkeypatch.setattr(plan_responses, "stream_plan", exhausted)
    for _ in range(37):
        with pytest.raises(RuntimeError):
            model.complete([{"role":"user","content":"hello"}])
    assert len(attempts) == 1
    assert access.manager.usage_summary()["active_reservations"] == 0
    assert access.manager.get_connection("chatgpt")["suspended"]


@pytest.mark.asyncio
async def test_phone_session_owned_by_gateway_and_live_revocation(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_MODEL", "omlx:local-phone-model")
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"content":"done","ok":True})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
    devices = MobileBridgeStore(tmp_path / "mobile_bridge.sqlite3")
    listener = PhoneListener(devices, app[CHAT_WS], session_list=app[PHONE_SESSIONS])
    try:
        async with TestClient(TestServer(app)) as desktop, aiohttp.ClientSession() as client:
            assert (await desktop.get("/api/sessions")).status == 401
            device = devices.pair_device(name="Test phone", capabilities=["jaeger_chat"])
            await listener.start(port=0)
            base = "http://127.0.0.1:" + str(listener.runner.addresses[0][1])
            assert (await client.get(base+"/v1/intelligence/usage")).status == 404
            credentials = {"provider":"basic", "username":device["device_id"],"password":device["pair_token"]}
            login = await client.post(base+"/auth/password-login", json=credentials)
            headers = {"Authorization":"Bearer " + (await login.json())["access_token"]}
            key = await (await client.post(base+"/api/auth/ws-ticket",headers=headers)).json()
            url = base+"/api/ws?ticket="+key["ticket"]
            async with client.ws_connect(url, protocols=["hermes-gateway-v1"]) as ws:
                ready = (await ws.receive_json(timeout=5))["params"]
                assert ready["event"] == ready["type"] == "gateway.ready"
                assert ready["payload"]["resumed_handshake"] is False
                await ws.send_json({"jsonrpc":"2.0", "id":1, "method":"client.capabilities",
                                    "params":{"server_requests":True, "desktop_local":True}})
                features = (await ws.receive_json(timeout=5))["result"]
                assert isinstance(features["server_requests"], list) and "approval" in features["server_requests"]
                assert features["device_bridge"] is True
                await ws.send_json({"jsonrpc":"2.0", "id":2, "method":"ping", "params":{}})
                assert (await ws.receive_json(timeout=5))["result"]["pong"]
                with pytest.raises(aiohttp.WSServerHandshakeError):
                    await client.ws_connect(url)
                await ws.send_json({"jsonrpc":"2.0","method":"profiles.list","params":{},"id":31})
                roster = await ws.receive_json(timeout=5)
                assert roster["id"] == 31 and "result" in roster, roster
                assert (await client.get(base+"/api/profiles")).status == 401
                listing = await (await client.get(base+"/api/profiles", headers=headers)).json()
                assert roster["result"]["profiles"] == listing["profiles"]
                assert listing["profiles"][0]["display_name"] == "JaegerAI"
                assert listing["profiles"][0]["is_default"] is True
                main = listing["profiles"][0]["canonical_session"]
                home = main["resolved_id"]
                assert home == main["id"] == store.main_chat_session()["session_id"]
                assert main["message_count"] == 0
                async def phone_request(method, **kwargs):
                    await ws.send_json(dict(id=55, jsonrpc="2.0", method=method,
                                            params=dict(profile="default", **kwargs)))
                    reply = await ws.receive_json(timeout=4)
                    assert reply["id"] == 55 and "result" in reply, reply
                    return reply["result"]
                caps = await phone_request("groups.capabilities")
                assert caps["driver"] is True
                assert caps["room_link"]["enabled"] is True
                assert "default" in caps["seatable_profiles"]
                assert (await phone_request("groups.list"))["rooms"] == []
                for path in ("/api/skills", "/api/cron/jobs", "/api/dashboard/plugins/hub"):
                    assert (await client.get(base + path)).status == 401
                    catalog = await (await client.get(base + path, headers=headers)).json()
                    assert (catalog["plugins"] if path.endswith("/hub") else catalog) == []
                boards = base + "/api/plugins/kanban/boards"
                assert (await client.get(boards)).status == 401
                assert (await (await client.get(boards, headers=headers)).json())["boards"] == []
                assert not (await phone_request("display.status"))["supported"]
                assert (await phone_request("projects.tree", preview_limit=5))["projects"] == []
                assert (await phone_request("projects.list"))["active_id"] is None
                assert (await phone_request("model.options"))["model"] == "local-phone-model"
                assert (await phone_request("session.active_list"))["sessions"] == []
                restored = await phone_request("session.resume", session_id=home, cols=50, source="ios",
                                               defer_history=True, omit_messages=True)
                assert restored["info"]["stored_session_id"] == restored["session_id"] == home
                assert "queued" not in restored and "handle" not in restored
                assert restored["session_key"] == home
                assert (await phone_request("process.list", session_id=home))["processes"] == []
                assert isinstance((await phone_request("rollback.list", session_id=home))["enabled"], bool)
                assert (await phone_request("session.usage", session_id=home))["model"] == "local-phone-model"
                assert (await phone_request("session.control.read", session_id=home))["control"]["goal"] is None
                assert isinstance((await phone_request("commands.catalog", session_id=home))["commands"], dict)
                cfg_full = await phone_request("config.get", session_id=home, key="full")
                assert isinstance(cfg_full.get("config"), dict) and "api_key" not in cfg_full["config"]
                assert (await phone_request("config.get", key="api_key")) == {"value": None}
                assert (await phone_request("delegation.status"))["active"] == []
                assert (await phone_request("mcp.servers.list"))["servers"] == []
                assert (await phone_request("connectors.accounts"))["accounts"] == []
                await ws.send_json(dict(id=97, jsonrpc="2.0", method="session.control.read",
                                        params=dict(session_id="missing")))
                assert (await ws.receive_json(timeout=5))["error"]["code"] == 4004
                assert restored["messages_omitted"] and restored["messages"] == []
                assert (await phone_request("session.active_list"))["sessions"][0]["id"] == home
                assert (await phone_request("session.close", session_id=home))["closed"]
                assert not (await phone_request("session.close", session_id=home))["closed"]
                assert (await phone_request("session.active_list"))["sessions"] == []
                assert (await client.get(base+"/api/sessions/"+home+"/messages",headers=headers)).status == 200
                assert str(tmp_path) not in str(listing)
                status = await (await client.get(base+"/api/status")).json()
                assert roster["result"]["install_id"] == status["install_id"]
                assert status["install_id"] == MobileBridgeStore(devices.db_path).phone_install_id()
                providers = await (await client.get(base+"/api/auth/providers")).json()
                assert providers["providers"][0]["display_name"]
                await ws.send_json({"jsonrpc":"2.0","method":"profiles.create","params":{},"id":0})
                denied = await ws.receive_json(timeout=5)
                assert denied["id"] == 0 and denied["error"]["code"] == 4003
                await ws.send_json({"jsonrpc":"2.0","method":"session.create","params":{"title":"From phone","source":"ios","profile":"default","cols":80},"id":"1"})
                created = (await ws.receive_json(timeout=5))["result"]
                sid = created["session_id"]
                assert "handle" not in created and "queued" not in created
                assert created["session_id"] == sid == created["stored_session_id"]
                assert store.get_session(sid)["title"] == "From phone"
                sessions = await (await client.get(base+"/api/sessions", headers=headers)).json()
                assert sessions["sessions"][0]["id"] == sid
                profiles = await (await client.get(base+"/api/profiles", headers=headers)).json()
                assert profiles["profiles"][0]["last_session"]["id"] == sid
                assert profiles["profiles"][0]["canonical_session"]["id"] == home != sid
                workspaces = await (await client.get(base+"/api/chat/workspaces", headers=headers)).json()
                assert workspaces["repos"] == workspaces["projects"] == [] and workspaces["home"] == ""
                await ws.send_json({"jsonrpc":"2.0","method":"profiles.list","params":{"include_sessions":True},"id":32})
                assert (await ws.receive_json(timeout=5))["result"] == profiles
                assert str(tmp_path) not in str(sessions)
                async with desktop.ws_connect("/v1/rpc/ws") as mac:
                    await mac.receive_json(timeout=5)
                    await mac.send_json({"id":"resume","jsonrpc":"2.0","method":"session.resume","params":{"session_id":sid}})
                    resumed = await mac.receive_json(timeout=5)
                    assert resumed["result"]["handle"]["session_id"] == sid
                    assert resumed["result"]["queued"] == []
                    await ws.send_json({"id":"submit","jsonrpc":"2.0","method":"prompt.submit",
                                        "params":{"session_id":sid,"input_id":"mobile-1","text":"hello","surface":"mobile"}})
                    for _ in range(20):
                        message = await mac.receive_json(timeout=5)
                        if message.get("params", {}).get("event") == "message.complete":
                            assert message["params"]["payload"]["content"] == "done"
                            break
                    else:
                        pytest.fail("Mac did not see the phone turn")
                for _ in range(30):
                    event = (await ws.receive_json(timeout=5)).get("params", {})
                    if event.get("type") == "message.complete":
                        assert event["payload"] == {"text": "done", "status": "complete"}
                        break
                else:
                    pytest.fail("Missing Hermes completion")
                path = base + "/api/sessions/" + sid + "/messages"
                snap = base + "/api/sessions/" + sid + "/mutation-snapshot"
                assert (await client.get(snap)).status == 401
                assert (await (await client.get(snap, headers=headers)).json())["exists"]
                assert (await client.get(path)).status == 401
                response = await client.get(path, headers=headers)
                assert response.status == 200
                stored = (await response.json())["messages"]
                assert stored[-1]["text"] == "done" and stored[-1]["session_id"] == sid
                deferred = await phone_request("session.resume", session_id=sid, omit_messages=True, defer_history=True)
                assert deferred["message_count"] == len(stored) > 0 and not deferred["messages"]
                assert (await client.get(base + "/api/sessions/missing/messages", headers=headers)).status == 404
                first = await phone_request("session.create", idempotency_key="new-chat", cols=80)
                retry = await phone_request("session.create", idempotency_key="new-chat", cols=80)
                assert first["session_id"] == retry["session_id"] != sid
                devices.revoke_device(device["device_id"])
                assert (await client.post(base+"/api/auth/ws-ticket",headers=headers)).status == 401
                while not ws.closed:
                    await asyncio.wait_for(ws.receive(), timeout=4)
    finally:
        await listener.stop()


@pytest.mark.asyncio
async def test_unpaired_capture_blocked_and_claims_invalidated(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"ok":True})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
    async with TestClient(TestServer(app)) as client:
        for route in ("capture", "live-vision/start", "voice/start", "people/scan"):
            assert (await client.post("/v1/droid/"+route, json={})).status == 403
        assert (await client.put("/v1/perception/policy", json={"microphone_enabled":"false"})).status == 400
    devices = MobileBridgeStore(tmp_path / "phone.db")
    pair = devices.pair_device(name="Device", capabilities=["jaeger_chat"])
    did = pair["device_id"]
    rid = devices.enqueue_request(did, "demo")["request_id"]
    assert len(devices.claim_pending(did)) == 1
    assert not devices.claim_pending(did)
    devices.revoke_device(did)
    assert devices.submit_result(did, rid) is None
    with pytest.raises(KeyError):
        devices.enqueue_request(did, "demo")
    assert not devices.authenticate_chat(did, pair["pair_token"])


def test_allowance_reset_and_duplicate_settlement(tmp_path, monkeypatch):
    from jaeger_models.intelligence_manager import IntelligenceUsageManager, explain_model_route
    manager = IntelligenceUsageManager(tmp_path / "budget.db")
    assert explain_model_route(manager)["available"] is False
    manager.upsert_connection("chatgpt", qualified=True, model_id="chatgpt:demo")
    first = manager.reserve(preferred_provider="chatgpt",request_id="same")
    assert not manager.reserve(preferred_provider="chatgpt",request_id="same").allowed
    now = plan_access.time.time()
    manager.settle(first.reservation_id, exhausted=True, reset_at=now+60)
    assert manager.settle(first.reservation_id, tokens_in=100) is None
    assert not manager.reserve(preferred_provider="chatgpt").allowed
    monkeypatch.setattr(plan_access.time, "time", lambda:now+65)
    assert manager.reserve(preferred_provider="chatgpt").allowed


def test_pre_release_client_assertions_do_not_survive_upgrade(tmp_path):
    import sqlite3

    manager = plan_access.PlanAccess(tmp_path).manager
    manager.upsert_connection("chatgpt", qualified=True, model_id="fake")
    with sqlite3.connect(manager.db_path) as db:
        db.execute("PRAGMA user_version = 0")
    manager = plan_access.PlanAccess(tmp_path).manager
    assert not manager.get_connection("chatgpt")["qualified"]
    assert not manager.reserve(preferred_provider="chatgpt").allowed


def test_phone_is_not_a_local_approval_authority():
    from jaeger_gateway.canonical_ws_helpers import CallerContext
    phone = CallerContext("owner:phone:abc", frozenset({"chat", "phone:approve"}), True, False)
    assert phone.approvals.accepts({"tool_name": "read_file"})
    assert not phone.approvals.accepts({"tool_name": "schedule-proposal"})
    assert not CallerContext("owner:phone:abc", frozenset({"chat"}), True, False).approvals.allowed


def test_media_and_oversize_requests_stop_before_token_access(tmp_path):
    manager = plan_access.PlanAccess(tmp_path).manager
    manager.upsert_connection("chatgpt", qualified=True, model_id="chatgpt:demo")
    model = plan_responses.PlanModel("demo", manager, lambda: pytest.fail("no provider access"))
    with pytest.raises(ValueError, match="context exceeded"):
        model.complete([{"role": "user", "content": "a" * 60000}])
    with pytest.raises(ValueError, match="text only"):
        model.complete([{"role": "user", "content": "look", "images": ["frame"]}])
    assert manager.usage_summary()["by_provider"] == []


def test_sse_response_and_quota(monkeypatch):
    from contextlib import contextmanager

    events = ['data: {"type":"response.completed","response":{"model":"demo","output":[]}}']
    class Stream:
        status_code = 200
        headers = {"retry-after": "60"}

        def iter_lines(self):
            return iter(events)

        def raise_for_status(self):
            pass

    @contextmanager
    def stream(method, url, **options):
        assert method == "POST" and url == "https://api.openai.com/v1/responses"
        assert options["headers"]["Authorization"] == "Bearer fixture"
        assert options["follow_redirects"] is False
        yield Stream()

    monkeypatch.setattr(plan_responses.httpx, "stream", stream)
    assert plan_responses.stream_plan("fixture", {})["model"] == "demo"
    events.clear()
    with pytest.raises(RuntimeError, match="ended"):
        plan_responses.stream_plan("fixture", {})
    Stream.status_code = 429
    with pytest.raises(plan_responses.PlanLimit) as failure:
        plan_responses.stream_plan("fixture", {})
    assert failure.value.reset_at


def test_hermes_session_resume_projects_one_queued_prompt_without_changing_gateway_queue():
    from jaeger_gateway.phone_protocol import phone_result

    queue = [dict(text="one", input_id="a"), dict(text="two", input_id="b")]
    result = dict(handle=dict(session_id="s", execution_state="running", title="Test", created_at=1),
                  messages=[], queued=queue)
    native = phone_result("session.resume", result, hermes_wire=True)
    assert native["queued"] == {"user": "one"}
    assert phone_result("session.resume", result)["queued"] == queue
    assert len(result["queued"]) == 2


@pytest.mark.parametrize("name,raw,kind,body", [
    ("message.delta", {"delta":"yes"}, "message.delta", {"text":"yes"}),
    ("message.delta", {"delta":"note", "channel":"reasoning"}, "reasoning.delta", {"text":"note"}),
    ("message.complete", {"content":"partial", "verdict":"cancelled"}, "message.complete",
     {"text":"partial", "status":"interrupted"}),
    ("tool.start", {"call_id":"1", "tool_name":"list", "arguments":{"key":"private"}}, "tool.start",
     {"tool_id":"1", "name":"list", "preview":""}),
    ("tool.complete", {"call_id":"1", "tool_name":"list", "output_preview":"ok"}, "tool.complete",
     {"tool_id":"1", "name":"list", "result_text":"ok"}),
    ("turn.state", {"state":"running"}, "status.update", {"kind":"running", "text":"running"}),
])
def test_hermes_replay_matches_stream(name, raw, kind, body):
    from jaeger_gateway.phone_protocol import event_params, phone_result

    event = dict(event=name, payload=raw, seq=1, authority_epoch=4, session_id="phone")
    live = event_params(event, hermes_wire=True)
    assert live["type"] == kind and live["payload"] == body
    result = dict(events=[event], authority_epoch=4, latest_seq=1, truncated=False)
    assert phone_result("session.events.since", result, hermes_wire=True) == dict(
        events=[live], epoch="4", replay_epoch="4", count=1, latest_seq=1, last_sequence=1,
        truncated=False, snapshot_required=False, open_requests=[])


def test_against_local_hermes_contracts(monkeypatch):
    """Optional independent validation. Hermes is never imported by the product."""
    import os
    from jaeger_gateway.phone_protocol import CHAT_READS, chat_read, event_params, phone_probe, phone_result, strict_hermes_result
    from scripts.hermes_phone_inventory import OBSERVED, STREAM

    source = os.environ.get("HERMES_CONTRACT_SOURCE")
    if not source:
        pytest.skip("Point HERMES_CONTRACT_SOURCE at a trusted Hermes checkout")
    monkeypatch.syspath_prepend(source)
    from tui_gateway.contracts import registry

    model = "local:chat"
    handle = dict(session_id="phone", execution_state="idle", title="Chat", created_at=1)
    snapshot = dict(handle=handle, messages=[], queued=[])
    cases = {
        "session.create": snapshot, "session.resume": snapshot,
        "session.history": {"messages":[]}, "session.list": {"sessions":[handle]},
        "session.events.since": dict(events=[], authority_epoch=5, latest_seq=0, truncated=False),
        "prompt.submit": dict(admitted=True, queued=False),
    }
    for method, result in cases.items():
        wire = phone_result(method, result, model=model, hermes_wire=True)
        registry.METHODS[method].result.model_validate(strict_hermes_result(method, wire))
    for method in OBSERVED:
        value = phone_probe(method)
        if method in CHAT_READS:
            value = chat_read(method, {"key":"theme"}, model)
        if value is not None:
            registry.METHODS[method].result.model_validate(strict_hermes_result(method, value))
    payload = dict(delta="fragment", content="done", state="running", call_id="1", tool_name="list")
    seen = set()
    for name in ("gateway.ready", "message.delta", "message.complete", "turn.state", "tool.start", "tool.complete",
                 "message.delta"):
        if name == "message.delta" and name in seen:
            payload["channel"] = "reasoning"
        event = event_params(dict(event=name, authority_epoch=4, payload=payload), hermes_wire=True)
        registry.EVENTS[event["type"]].payload.model_validate(event["payload"])
        seen.add(event["type"])
    assert seen == STREAM

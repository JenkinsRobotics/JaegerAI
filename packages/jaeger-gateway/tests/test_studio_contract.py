"""Desktop restrictions preserve the existing loop's authority and default budget."""
from types import SimpleNamespace
from unittest.mock import Mock
import threading
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.client_controls import ClientControls, ClientToolGate
from jaeger_loop import AgentLoop
from jaeger_models import ReplayModel


def test_optional_controls_preserve_budget_and_can_only_reduce_it():
    budget = {'max_steps': 30, 'max_tool_calls': 20, 'extra_slices': 3, 'turn_timeout_s': 120}
    assert ClientControls().budget(budget) == budget
    lower = ClientControls(max_iterations=5, max_tool_calls=999).budget(budget)
    assert lower['max_steps'] == 5 and lower['max_tool_calls'] == 20 and lower['extra_slices'] == 0
    for invalid in ({'max_iterations': True}, {'disabled_tools': 'shell'}, {'tools_enabled': 'yes'}, {'unknown': 1}):
        with pytest.raises(ValueError):
            ClientControls.parse(invalid)


def test_restricted_tools_cannot_escape_through_delegation_or_progressive_wrapper():
    tools = SimpleNamespace(get_spec=lambda name: SimpleNamespace(read_only=name == "read_file"), list_tools=lambda: [])
    next_call = Mock()
    gate = ClientToolGate(ClientControls(read_only_tools=True), tools)
    for name, args in [('write_file', {}), ('delegate_task', {}), ('tool_call', {'name': 'shell'}), ('execute_with_tools', {})]:
        assert gate.on_tool_call(None, name, args, next_call).ok is False
    next_call.assert_not_called()
    gate.on_tool_call(None, 'read_file', {}, next_call)
    next_call.assert_called_once()


@pytest.mark.asyncio
async def test_gateway_contract_rename_durable_runs_and_validated_controls(tmp_path):
    store, hub = GatewayStore(tmp_path / 'gateway.sqlite3'), SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *a: {'verdict': 'complete', 'content': 'done', 'usage': {'prompt_tokens': 3}})
    app = create_gateway_app(store=store, coordinator=coord, hub=hub, auth=GatewayAuthPolicy(tokens={'test': 'owner:test'}))
    headers = {'Authorization': 'Bearer test'}
    try:
        async with TestClient(TestServer(app)) as client:
            assert (await (await client.get('/health')).json())['studio_contract'] == 1
            sid = (await (await client.post('/v1/sessions', headers=headers, json={'title': 'Original'})).json())['session']['session_id']
            path = '/v1/sessions/' + sid
            response = await client.patch(path, headers=headers, json={'title': 'Renamed'})
            assert response.status == 200
            assert store.get_session(sid)['title'] == 'Renamed'
            assert (await client.patch(path, headers=headers, json={'title': ''})).status == 400
            assert (await client.post(path + '/runs', headers=headers, json={'prompt': 'hi', 'client_controls': {'tools_enabled': 'yes'}})).status == 400
            response = await client.post(path + '/runs', headers=headers, json={'prompt': 'hi', 'request_id': 'durable', 'wait': True})
            assert response.status == 200
            durable = await client.get(path + '/runs/durable', headers=headers)
            assert durable.status == 200
            assert (await durable.json())['status'] == 'completed'
            assert (await client.get('/v1/sessions/other/runs/durable', headers=headers)).status == 404
            assert (await client.get(path + '/runs/durable')).status == 401
            response = await client.post(path + '/steer', headers=headers, json={'prompt': 'later', 'existing_only': True})
            assert (await response.json())['steered'] is False
            assert len(store.list_messages(sid)) == 2
    finally:
        coord.close()


def test_steer_receipt_is_emitted_after_mailbox_is_applied(tmp_path):
    store, hub = GatewayStore(tmp_path / 'gateway.sqlite3'), SessionEventHub()
    entered, proceed = threading.Event(), threading.Event()
    def executor(sid, prompt, generation, events):
        mailbox = coord.get_active_mailbox(sid)
        entered.set()
        assert proceed.wait(5)
        for message in mailbox.drain():
            message.acknowledge()
        return {'verdict': 'complete', 'content': 'done'}
    coord = RunCoordinator(store=store, hub=hub, executor=executor)
    sid = store.create_session()['session_id']
    try:
        rid, future = coord.submit(sid, 'start')
        assert entered.wait(5)
        response = coord.steer(sid, 'new direction', existing_only=True)
        assert response['steered'] and response['receipt_id']
        assert not any(row['content'] == 'new direction' for row in store.list_messages(sid))
        proceed.set()
        future.result(5)
        events = hub.replay_after(sid, after_seq=0)
        ack = [ev['payload'] for ev in events if ev['event'] == 'steer.applied']
        assert len(ack) == 1 and ack[0]['receipt_id'] == response['receipt_id']
        assert ack[0]['request_id'] == rid
        assert any(row['content'] == 'new direction' for row in store.list_messages(sid))
    finally:
        proceed.set()
        coord.close()


def test_read_only_run_does_not_enter_authorized_workflow_recovery(tmp_path):
    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
    rt = ModularGatewayRuntime(state_dir=tmp_path/'state', workspace=tmp_path/'workspace')
    rt.model = ReplayModel([{'content': 'I cannot do that.'}])
    rt.authorized_tasks.recover_from_provider_refusal = Mock()
    rt._chat_goal = Mock()
    sid = rt.store.create_session()['session_id']
    generation = rt.hub.open_generation(sid, request_id='restricted')
    token = ACTIVE_RUN_CONTEXT.set({'client_controls': {'read_only_tools': True}})
    try:
        rt._execute_turn(sid, 'Find a file', generation, rt.hub)
        rt.authorized_tasks.recover_from_provider_refusal.assert_not_called()
        rt._chat_goal.assert_not_called()
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)
        rt.close()


def test_per_run_model_override_does_not_change_primary_model(tmp_path):
    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
    rt = ModularGatewayRuntime(state_dir=tmp_path/'state', workspace=tmp_path/'workspace')
    primary = ReplayModel([{'content': 'primary'}])
    override = ReplayModel([{'content': 'temporary'}])
    rt.model = primary
    rt._build_active_model = Mock(return_value=override)
    sid = rt.store.create_session()['session_id']
    generation = rt.hub.open_generation(sid, request_id='temporary')
    token = ACTIVE_RUN_CONTEXT.set({'client_controls': {'model': 'local/temporary', 'read_only_tools': True}})
    try:
        result = rt._execute_turn(sid, 'Say hello', generation, rt.hub)
        assert result['content'] == 'temporary'
        assert rt.model is primary and not primary.calls
        rt._build_active_model.assert_called_once_with(explicit_model_id='local/temporary', allow_fallback=False)
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)
        rt.close()


def test_explicit_model_route_does_not_build_the_default_fallback(monkeypatch):
    from types import SimpleNamespace

    from jaeger_gateway.runtime_modules.turn_model_router import build_active_model

    config = SimpleNamespace(routing_mode="static", primary="cloud-default", fallback="local-fallback")
    runtime = SimpleNamespace(routing=SimpleNamespace(load=lambda: config))
    primary = ReplayModel([{"content": "model response"}])
    build = Mock(return_value=primary)
    monkeypatch.setattr("jaeger_gateway.runtime_modules.turn_model_router.build_default_model", build)
    assert build_active_model(runtime, explicit_model_id="cloud:dated", allow_fallback=False) is primary
    build.assert_called_once_with(model="cloud:dated")


def test_goal_boost_respects_client_ceiling():
    base = {"max_steps": 15, "extra_slices": 2, "max_tool_calls": 30}
    goal = {"boost_budget": True, "goal_mode": True}
    assert ClientControls().budget(base, goal)["max_tool_calls"] == 280
    controls = ClientControls.parse({"max_iterations": 3, "max_tool_calls": 5})
    assert controls.budget(base, goal) == {"max_steps": 3, "extra_slices": 0, "max_tool_calls": 5}


def test_focused_work_order_preserves_invariants_without_history_scan():
    from jaeger_gateway.runtime_modules.turn_context_builder import collect_hysteresis_history

    assert not ClientControls.parse({}).focused_context
    with pytest.raises(ValueError):
        ClientControls.parse({"focused_context": "true"})
    controls = ClientControls.parse({"focused_context": True})
    store = Mock()
    store.get_session.return_value = {"metadata": {"preserved_invariants": ["Do not publish."]}}
    runtime = SimpleNamespace(store=store)
    history, note = collect_hysteresis_history(runtime, "one", "test", "test", None, focused=controls.focused_context)
    assert history == [] and "Do not publish" in note
    store.list_messages.assert_not_called()
    store.sync_single_thread_context.assert_not_called()


@pytest.mark.parametrize("name", ["intake_search", "commitments_list"])
def test_primary_retains_knowledge_tools_while_separate_identities_do_not(name):
    from jaeger_gateway.client_controls import requires_owner_context

    tools = SimpleNamespace(list_tools=lambda: [{"name": name}])
    assert requires_owner_context(name)
    assert ClientToolGate(ClientControls(), tools).list_tools() == [{"name": name}]
    scoped = frozenset(row["name"] for row in tools.list_tools() if not requires_owner_context(row["name"]))
    restricted = ClientToolGate(ClientControls(), tools, scope=scoped)
    assert not restricted.list_tools()
    dispatch = Mock()
    assert not restricted.on_tool_call(None, "tool_call", {"name": name, "arguments": {}}, dispatch).ok
    dispatch.assert_not_called()

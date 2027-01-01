"""Conversation-to-deliverable checks against the existing Gateway and DAG dispatcher."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.work_completion import verify_workspace_completion
from jaeger_models import ReplayModel
from jaeger_orchestration.task_board import BoardError, TaskBoard


PLAN = {
    "title": "Reconcile the invoice",
    "reason": "Local replays need independently checked totals before writing a summary.",
    "items": [
        {"key": "reconcile", "title": "Calculate line totals", "brief": "Calculate the approved line totals.",
         "for_bot": "researcher", "completion": {"artifacts": ["report.json"], "checks": [
             {"path": "report.json", "pointer": "/tax_total", "equals": 62.4},
         ]}},
        {"key": "summarize", "title": "Summarize the approved results", "brief": "Read the verified report.",
         "needs": ["reconcile"], "completion": {"artifacts": ["summary.md"]}},
    ],
}
SOURCE = {"kind": "inferred", "session_id": "main", "request_id": "id-a", "message_id": 1}


def test_plan_admission_is_atomic_and_idempotent_across_board_instances(tmp_path):
    boards = [TaskBoard(tmp_path) for _ in range(3)]
    plan = boards[0].suggest_plan(source=SOURCE, **PLAN)
    with pytest.raises(BoardError, match="Only the approved plan"):
        boards[0].add_batch([{"title": "Unreviewed task", "goal_id": plan["id"]}])
    assert boards[1].list_items() == []
    with ThreadPoolExecutor(3) as pool:
        admitted = list(pool.map(lambda board: board.move_plan(plan["id"], "run"), boards))
    assert all(p["item_ids"] == admitted[0]["item_ids"] for p in admitted)
    ids = admitted[0]["item_ids"]
    assert len(boards[2].list_items()) == 2
    assert boards[2].get(ids[1]).needs == ids[:1]

    boards[1].move_plan(plan["id"], "pause")
    with pytest.raises(BoardError, match="paused"):
        boards[0].move(ids[0], "take", actor_kind="dispatcher")
    boards[0].move_plan(plan["id"], "resume")
    root = boards[2].move(ids[0], "take", actor_kind="dispatcher")
    assert root.state == "working"
    with pytest.raises(BoardError, match="Only the owner"):
        boards[2].move(ids[1], "cancel", actor_kind="bot", actor_id=root.holder)
    collision = boards[0].suggest_plan(source={**SOURCE, "message_id": 2}, **PLAN)
    with pytest.raises(BoardError, match="already owns"):
        boards[1].move_plan(collision["id"], "run")
    assert len(boards[2].list_items()) == 2


def test_dismissed_cannot_resurface_and_failed_enqueue_does_not_approve(tmp_path, monkeypatch):
    board = TaskBoard(tmp_path)
    initial = board.suggest_plan(source=SOURCE, **PLAN)
    board.move_plan(initial["id"], "dismiss")
    assert board.suggest_plan(source={**SOURCE, "kind": "requested"}, **PLAN)["state"] == "dismissed"
    assert board.list_items() == []

    proposal = board.suggest_plan(source={**SOURCE, "message_id": 2}, **PLAN)
    original_add = board._add_batch_locked

    def burst_then_error(conn, *args, **kw):
        original_add(conn, *args, **kw)
        raise BoardError("fixture", "Synthetic failure between batch and approval")

    monkeypatch.setattr(board, "_add_batch_locked", burst_then_error)
    with pytest.raises(BoardError, match="Synthetic"):
        board.move_plan(proposal["id"], "run")
    assert board.list_plans()[0]["state"] == "suggested"
    assert board.list_items() == []


@pytest.mark.parametrize("value, state", [
    ('{"tax_total":70.38}', "failed"), ('{"tax_total":62.40}', "verified"),
    ('{"tax_total":62.4,"tax_total":62.4}', "failed"), ('{"tax_total":"62.4"}', "failed"),
    ('{"tax_total":NaN}', "failed"),
])
def test_artifact_existence_is_not_a_pass_for_wrong_content(tmp_path, value, state):
    (tmp_path / "report.json").write_text(value)
    spec = PLAN["items"][0]["completion"]
    assert verify_workspace_completion(tmp_path, spec)["status"] == state
    assert verify_workspace_completion(tmp_path, {"artifacts": ["report.json"]})["kind"] == "workspace_files"


def test_boolean_does_not_satisfy_numeric_acceptance(tmp_path):
    (tmp_path / "report.json").write_text('{"answers":{"a/b":[true]}}')
    spec = {"artifacts": ["report.json"], "checks": [
        {"path": "report.json", "pointer": "/answers/a~1b/0", "equals": 1},
    ]}
    assert verify_workspace_completion(tmp_path, spec)["status"] == "failed"


def test_idle_legacy_source_is_review_only_and_stays_quiet_after_restart(tmp_path):
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        rt.initiative.update_config(enabled=True, auto_goal_mode="proactive")
        good = rt.board.create_card("Fix the recurring report", priority=1, column="todo")
        rt.board.create_card("Needs a decision", priority=1, column="todo", tags=["needs-decision"])
        rt.learning.upsert_goal(title="Old chat guess", domain="general", status="active",
                                checkpoint={"source": "auto_promoted"})
        rt.board.create_card("Old chat guess", priority=1, column="todo")
        rt._discover_work_plans({})
        assert rt.task_board.list_plans()[0]["source"]["card_id"] == good.card_id
        second = rt.board.create_card("Explore a second approach", priority=1, column="todo")
        rt._discover_work_plans({})
        restarted = TaskBoard(tmp_path / "state")
        assert len(restarted.list_plans()) == 1
        assert restarted.list_items() == []
        assert rt._list_autonomous_work_items() == []
        # Reopen the persisted cadence window without waiting half an hour.
        with restarted._connect() as conn:
            conn.execute("UPDATE plan_scan SET last_at = 0")
        rt.initiative.update_config(enabled=False)
        rt._discover_work_plans({})
        assert len(restarted.list_plans()) == 1
        rt.initiative.update_config(enabled=True)
        rt._discover_work_plans({})
        assert {p["source"]["card_id"] for p in restarted.list_plans()} == {good.card_id, second.card_id}
        assert restarted.list_items() == []
    finally:
        rt.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("actual, expected, tamper", [
    (70.38, "failed", False), (62.4, "done", True), (62.4, "done", False),
])
async def test_http_owner_review_dispatch_and_persisted_receipt(tmp_path, monkeypatch, actual, expected, tamper):
    from aiohttp.test_utils import TestClient, TestServer

    monkeypatch.delenv("JAEGER_ALL_TOOLS", raising=False)
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    rt.initiative.update_config(enabled=True, auto_goal_mode="balanced")
    rt.authorized_grants.update_settings(owner_autonomy=True, origin="owner")
    sid = rt.store.main_chat_session()["session_id"]
    endpoint = "/v1/autonomy/board/plans"
    chat = f"/v1/sessions/{sid}/runs"
    owner_headers = {"Authorization": "Bearer fixture-owner"}
    agent_headers = {"Authorization": "Bearer fixture-agent"}
    auth = GatewayAuthPolicy(tokens={"fixture-owner": "owner:loopback", "fixture-agent": "agent:reader"})
    proposal_call = {"name": "propose_work_plan", "arguments": {"kind": "inferred", **PLAN}}

    def replay_proposal():
        rt.model = ReplayModel([
            {"content": "", "tool_calls": [{"id": "propose", **proposal_call}]},
            {"content": "See the result of my proposal call."},
        ])

    # The supervisor starts asynchronously. Stopping before start races the
    # manual ticks below and can dispatch the dependent before we verify it.
    import threading

    started = threading.Event()
    start_dispatcher = rt.board_dispatcher.start

    def start_and_signal():
        task = start_dispatcher()
        started.set()
        return task

    monkeypatch.setattr(rt.board_dispatcher, "start", start_and_signal)
    try:
        async with TestClient(TestServer(rt.build_app(auth=auth))) as client:
            assert await asyncio.to_thread(started.wait, 5), "dispatcher never started"
            await rt.board_dispatcher.stop()
            for i, prompt in enumerate([
                "Outline how we would build a pipeline as an ongoing project, do not start yet.",
                "Please don't build anything yet.",
                "Our ongoing project is already finished.",
            ]):
                replay_proposal()
                response = await client.post(chat, headers=owner_headers, json={
                    "prompt": prompt, "request_id": f"veto-{i}", "wait": True,
                })
                assert response.status == 200, await response.text()
                assert not rt.task_board.list_plans()
            rt.initiative.update_config(enabled=False)
            message = {"prompt": "Our numbers often diverge from the independent invoices.", "request_id": "signal", "wait": True}
            replay_proposal()
            response = await client.post(chat, headers=owner_headers, json={**message, "request_id": "off"})
            assert response.status == 200
            assert not rt.task_board.list_plans()
            rt.initiative.update_config(enabled=True)

            replay_proposal()
            response = await client.post(chat, headers=owner_headers, json=message)
            assert response.status == 200, await response.text()
            assert "propose_work_plan" in {tool.get("name") for tool in rt.model.calls[0]["kwargs"]["tools"]}
            assert rt.learning.list_goals(status="active") == []
            assert rt.board.list_cards() == []
            assert rt.task_board.list_items() == []
            assert (await client.get(endpoint, headers=agent_headers)).status == 403
            plan, = (await (await client.get(endpoint, headers=owner_headers)).json())["plans"]
            assert plan["state"] == "suggested"
            assert plan["source"]["request_id"] == "signal"
            source_message = next(m for m in rt.store.list_messages(sid) if m["id"] == plan["source"]["message_id"])
            assert source_message["content"] == message["prompt"]

            assert (await client.post(chat, headers=owner_headers, json=message)).status == 200
            assert len(rt.task_board.list_plans()) == 1
            route = f"{endpoint}/{plan['id']}"
            assert (await client.post(route, headers=agent_headers, json={"move": "run"})).status == 403
            assert rt.task_board.list_items() == []

            rt.model = ReplayModel([
                {"content": "", "tool_calls": [{"id": "write", "name": "write_file", "arguments": {
                    "path": "report.json", "content": f'{{"tax_total":{actual}}}',
                }}]},
                {"content": "Wrote the settlement report."},
            ])
            accepted = await client.post(route, headers=owner_headers, json={"move": "run"})
            assert accepted.status == 200, await accepted.text()
            run = (await accepted.json())["plan"]
            item_id, dependent_id = run["item_ids"]
            again = await client.post(route, headers=owner_headers, json={"move": "run"})
            assert (await again.json())["plan"]["item_ids"] == run["item_ids"]
            rt.board_dispatcher.tick_once()
            for _ in range(120):
                if rt.task_board.get(item_id).state != "working":
                    break
                await asyncio.sleep(0.02)
            assert rt.task_board.get(item_id).state == expected
            assert rt.task_board.get(dependent_id).state == ("ready" if expected == "done" else "waiting")
            assert len(rt.assignments.list_assignments(board_item_id=item_id)) == 1
            assert len(TaskBoard(tmp_path / "state").list_items()) == 2
            if expected == "done":
                assert rt.task_board.get(item_id).verification["artifacts"][0]["verified_checks"]
            if tamper:
                # The same bytes that passed the check must reach downstream.
                (tmp_path / "report.json").write_text('{"tax_total":62.4,"tampered":true}')
                assert rt.board_dispatcher.tick_once()["started"] == 0
                assert rt.task_board.get(dependent_id).state == "failed"
            elif expected == "done":
                rt.model = ReplayModel([
                    {"content": "", "tool_calls": [{"id": "summary", "name": "write_file", "arguments": {
                        "path": "summary.md", "content": "Verified total: $62.40\n",
                    }}]},
                    {"content": "Wrote the summary."},
                ])
                assert rt.board_dispatcher.tick_once()["started"] == 1
                for _ in range(120):
                    if rt.task_board.get(dependent_id).state == "done":
                        break
                    await asyncio.sleep(0.02)
                assert TaskBoard(tmp_path / "state").list_plans()[0]["state"] == "done"
                assert (tmp_path / "summary.md").read_text() == "Verified total: $62.40\n"
    finally:
        rt.close()


def test_review_outcomes_have_real_horizons_and_exclude_other_sources(tmp_path, monkeypatch):
    from jaeger_orchestration import task_board as module

    board = TaskBoard(tmp_path)
    hour = 3600
    start = 100 * hour
    monkeypatch.setattr(module.time, "time", lambda: start)
    ids = [board.suggest_plan(source={**SOURCE, "message_id": i}, **PLAN)["id"] for i in range(1, 5)]
    ignored = board.suggest_plan(source={**SOURCE, "kind": "requested", "message_id": 5}, **PLAN)["id"]
    monkeypatch.setattr(module.time, "time", lambda: start + 2 * hour)
    board.move_plan(ids[0], "run")
    board.move_plan(ids[0], "pause")
    board.move_plan(ids[1], "dismiss")
    board.move_plan(ignored, "dismiss")
    assert board.plan_review_outcomes(now=start + 23 * hour) == {"approve": 0, "dismiss": 0, "no_decision": 0}
    monkeypatch.setattr(module.time, "time", lambda: start + 25 * hour)
    board.move_plan(ids[2], "dismiss")
    assert TaskBoard(tmp_path).plan_review_outcomes(now=start + 26 * hour) == {
        "approve": 1, "dismiss": 1, "no_decision": 2,
    }


@pytest.mark.parametrize('case', ['review', 'auto', 'old', 'unsupervised', 'remote', 'linked', 'invalid', 'scheduled'])
def test_promoted_dispatch_admission(tmp_path, case):
    from types import SimpleNamespace as NS
    from jaeger_gateway.runtime_modules import predictive_synthesis as ps
    from jaeger_gateway.store import MAIN_CHAT_SESSION_ID

    active = 'sess_123456789abc'
    sid = MAIN_CHAT_SESSION_ID if case == 'old' else active
    board = TaskBoard(tmp_path / 'state')
    rt = NS(global_bus=NS(publish=lambda *_: None), store=NS(dispatch_id=active), task_board=board, workspace=tmp_path,
            _workspace_for_session=lambda _: tmp_path / 'other' if case == 'linked' else tmp_path,
            authorized_grants=NS(get_settings=lambda: NS(owner_autonomy=True)))
    context = ps.ACTIVE_RUN_CONTEXT.set(dict(session_id=sid, owner_local=case != 'remote', message_id=1,
        request_id='r1', owner_prompt='[SCHEDULED JOB]' if case == 'scheduled' else 'Build this plan'))
    token = ps._TRUSTED_SUPERVISED_SESSION.set(None if case == 'unsupervised' else sid)
    args = dict(PLAN, kind='requested', review_only='false' if case == 'invalid' else case != 'auto')
    try:
        if case in ('review', 'auto'):
            assert ps.propose_work_plan(rt, args)['ok']
            assert len(board.list_items()) == (2 if case == 'auto' else 0)
            assert board.list_plans()[0]['state'] == ('active' if case == 'auto' else 'suggested')
        else:
            with pytest.raises(ValueError if case in ('invalid', 'scheduled') else PermissionError):
                ps.propose_work_plan(rt, args)
            assert not board.list_plans()
    finally:
        ps._TRUSTED_SUPERVISED_SESSION.reset(token)
        ps.ACTIVE_RUN_CONTEXT.reset(context)


@pytest.mark.parametrize('paused', [False, True])
def test_owner_plan_cancel_survives_restart(tmp_path, paused):
    board = TaskBoard(tmp_path)
    pid = board.suggest_plan(source=SOURCE, **PLAN)['id']
    first, second = board.move_plan(pid, 'run')['item_ids']
    board.move(first, 'take', actor_kind='dispatcher')
    if paused:
        board.move_plan(pid, 'pause')
    with pytest.raises(BoardError, match='Only the owner'):
        board.move_plan(pid, 'cancel')
    assert board.get(first).state == 'working'
    assert board.move_plan(pid, 'cancel', is_owner=True)['state'] == 'cancelled'
    other = TaskBoard(tmp_path)
    assert other.move_plan(pid, 'cancel', is_owner=True)['state'] == 'cancelled'
    with pytest.raises(BoardError):
        other.move_plan(pid, 'resume')
    with pytest.raises(BoardError):
        board.move(first, 'done', actor_kind='dispatcher', verification={'status': 'verified'})
    with pytest.raises(BoardError):
        other.move(second, 'take', actor_kind='dispatcher')
    assert [other.get(i).state for i in (first, second)] == ['cancelled', 'cancelled']


def test_plan_cancel_keeps_completed_history(tmp_path):
    board = TaskBoard(tmp_path)
    pid = board.suggest_plan(source=SOURCE, **PLAN)['id']
    first, second = board.move_plan(pid, 'run')['item_ids']
    board.move(first, 'done', actor_kind='dispatcher', text='receipt', verification={'status': 'verified'})
    assert board.get(second).state == 'ready'
    board.move_plan(pid, 'cancel', is_owner=True)
    assert board.get(first).result == 'receipt' and board.get(first).state == 'done'
    assert board.get(second).state == 'cancelled'


@pytest.mark.asyncio
async def test_cancel_http_owner_only_and_terminal(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / 'state')
    try:
        pid = rt.task_board.suggest_plan(source=SOURCE, **PLAN)['id']
        ids = rt.task_board.move_plan(pid, 'run')['item_ids']
        route = f'/v1/autonomy/board/plans/{pid}'
        auth = GatewayAuthPolicy(tokens={'fixture-owner': 'owner:loopback', 'fixture-agent': 'agent:reader'})
        async with TestClient(TestServer(rt.build_app(auth=auth))) as client:
            for who, move, code in [('agent', 'cancel', 403), ('owner', 'cancel', 200),
                                    ('owner', 'cancel', 200), ('owner', 'resume', 409)]:
                response = await client.post(route, headers={'Authorization': f'Bearer fixture-{who}'},
                                             json={'move': move})
                assert response.status == code, await response.text()
                states = [rt.task_board.get(i).state for i in ids]
                assert states == (['ready', 'waiting'] if code == 403 else ['cancelled'] * 2)
    finally:
        rt.close()


def test_paused_due_wake_and_lost_worker(tmp_path):
    from jaeger_orchestration.task_board import TaskBoardDispatcher

    board = TaskBoard(tmp_path)
    pid = board.suggest_plan(source=SOURCE, **PLAN)['id']
    root, child = board.move_plan(pid, 'run')['item_ids']
    board.move(root, 'take', actor_kind='dispatcher', bot_id='researcher')
    due = board.move(root, 'later', actor_kind='dispatcher', minutes=1, text='check receipt').later_at
    board.move_plan(pid, 'pause')
    board = TaskBoard(tmp_path)
    starts = []
    dispatcher = TaskBoardDispatcher(board=board, list_bots=lambda: ['researcher'],
        is_bot_free=lambda _: True, is_item_active=lambda _: False,
        start_item=lambda item, bot, note: starts.append((item.item_id, note)) is None)
    assert dispatcher.tick_once(now=due + 1)['woken'] == 0
    assert not starts and board.get(root).later_at == due
    board.move_plan(pid, 'resume')
    assert dispatcher.tick_once(now=due + 2)['woken'] == 1
    assert starts == [(root, 'check receipt')]
    board.move_plan(pid, 'pause')
    assert dispatcher.tick_once(now=board.get(root).holder_since + 26)['reconciled'] == 1
    assert board.get(root).state == 'ready' and len(starts) == 1
    board.move_plan(pid, 'resume')
    assert dispatcher.tick_once()['started'] == 1
    assert starts[-1][0] == root and board.get(child).state == 'waiting'

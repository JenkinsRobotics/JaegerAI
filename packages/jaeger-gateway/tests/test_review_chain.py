from jaeger_gateway.runtime_modules.board_worker_coordinator import reviewed_batch, preferred_bot_for_board_item
from jaeger_orchestration import TaskBoard


def test_durable_review_chain(tmp_path):
    board = TaskBoard(tmp_path)
    source = dict(key='build', title='Build', goal_id='dispatch-lifecycle', for_bot='systems_principal', completion={'artifacts':['out/build.txt']})
    after = dict(title='Use result', needs=['build'])
    build, audit, fix, verify, use = board.add_batch(reviewed_batch([source, after]), created_by='chief')
    reopened = TaskBoard(tmp_path)
    for prev, current in zip([build,audit,fix,verify], [audit,fix,verify,use]):
        row = reopened.get(current.item_id)
        assert list(row.needs) == [prev.item_id] and row.state == 'waiting'
    assert [preferred_bot_for_board_item(None, x) for x in (build,audit,fix,verify)] == ['systems_principal','reliability_auditor'] * 2
    assert verify.completion['checks'][0]['equals'] is True
    assert after['needs'] == ['build']


def test_unrelated_unchanged():
    items = [dict(title='Unrelated', goal_id='other')]
    assert reviewed_batch(items) == items


def test_recovery_budget_and_outward_actions(tmp_path):
    from jaeger_orchestration import AssignmentRuntime
    rt = AssignmentRuntime(tmp_path)
    safe, sent = [rt.enqueue(assignee='systems_principal', title=t, brief=t)['assignment']['assignment_id'] for t in ('compute', 'send')]
    for aid in (safe, sent):
        assert rt.start_execution(aid)
    assert rt.record_outward_action(sent, 'sent')
    rt = AssignmentRuntime(tmp_path)
    first = rt.reconcile_on_boot()
    assert first['rerun'] == [safe] and first['interrupted'] == [sent]
    assert rt.start_execution(safe)
    assert AssignmentRuntime(tmp_path).reconcile_on_boot()['interrupted'] == [safe]


def test_review_cannot_pass_missing_output_or_rejection(tmp_path):
    from jaeger_gateway.work_completion import verify_workspace_completion
    chain = reviewed_batch([dict(title='[review] example', for_bot='systems_principal', completion={'artifacts':['output.txt']})])
    spec = chain[-1]['completion']
    path = tmp_path / spec['artifacts'][0]
    path.parent.mkdir(parents=True)
    path.write_text('{"accepted":true}')
    assert verify_workspace_completion(tmp_path, spec)['status'] == 'failed'
    (tmp_path/'output.txt').write_text('result')
    assert verify_workspace_completion(tmp_path, spec)['status'] == 'verified'
    path.write_text('{"accepted":false}')
    assert verify_workspace_completion(tmp_path, spec)['status'] == 'failed'

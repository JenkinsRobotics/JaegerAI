from jaeger_orchestration.assignment_runtime import AssignmentRuntime

def test_reconcile_on_boot_distinguishes_completed_vs_inflight_outward_actions(tmp_path):
    rt = AssignmentRuntime(tmp_path)
    rec = rt.enqueue(title='Shell task', brief='run command', requester='chief', assignee='systems_principal')
    aid = rec['assignment']['assignment_id']
    rt.start_execution(aid, agent_id='agent-1')
    assert rt.record_outward_action(aid, 'attempt:shell', agent_id='agent-1')
    assert rt.record_outward_action(aid, 'done:shell:ok', agent_id='agent-1')
    assert rt.record_outward_action(aid, 'attempt:remote_exec', agent_id='agent-1')
    out = rt.reconcile_on_boot()
    assert aid in out['interrupted']
    updated = rt.get(aid)
    assert updated is not None and updated.status == 'failed' and updated.outcome == 'interrupted'
    assert 'completed before cut: shell:ok' in updated.outcome_detail
    assert 'in-flight at cut: remote_exec' in updated.outcome_detail
    assert 'not replayed' in updated.outcome_detail

def test_reconcile_on_boot_verifies_deliverables_without_replay(tmp_path):
    rt = AssignmentRuntime(tmp_path)
    rec = rt.enqueue(title='Verified task', brief='build artifact', requester='chief', assignee='systems_principal')
    aid = rec['assignment']['assignment_id']
    rt.start_execution(aid, agent_id='agent-2')
    assert rt.record_outward_action(aid, 'attempt:shell', agent_id='agent-2')
    assert rt.record_outward_action(aid, 'done:shell:ok', agent_id='agent-2')
    out = rt.reconcile_on_boot(
        outward_reconciler=lambda r: {'status': 'completed', 'result': 'Artifact verified on disk.'}
    )
    assert aid in out['reconciled']
    assert aid not in out['interrupted']
    updated = rt.get(aid)
    assert updated is not None and updated.status == 'completed' and updated.outcome == 'reconciled_verified'
    assert updated.result == 'Artifact verified on disk.'

from jaeger_orchestration import AssignmentRuntime


def test_late_worker_messages_cannot_resume_parked_task(tmp_path):
    owner = AssignmentRuntime(tmp_path)
    worker = AssignmentRuntime(tmp_path)
    key = owner.enqueue(assignee='alpha', title='Review', brief='Review task control')['assignment']['assignment_id']
    worker.start_execution(key, agent_id='alpha')
    assert owner.change_pause(key, pause=True)['ok']
    assert worker.mark_waiting_for_children(key).status == 'pausing'
    ack = worker.record_execution_end(key, verdict='interrupted', content='Stopped')
    assert ack['assignment']['status'] == 'paused'
    late = worker.record_execution_end(key, verdict='complete', content='Late result')
    assert late['assignment']['status'] == 'paused'
    restarted = AssignmentRuntime(tmp_path)
    assert restarted.start_execution(key).status == 'paused'
    assert restarted.change_pause(key, pause=False)['ok']
    assert worker.start_execution(key, agent_id='alpha').executions == 2
    assert owner.cancel(key)['ok']
    assert worker.record_execution_end(key, verdict='complete', content='Late')['assignment']['status'] == 'cancelled'

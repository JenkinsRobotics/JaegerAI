from jaeger_orchestration.assignment_runtime import AssignmentRuntime


def test_owner_stop_survives_restart_and_peer_retry(tmp_path):
    rt = AssignmentRuntime(tmp_path)
    for lead, peer in [('alpha', 'ares'), ('ares', 'alpha')]:
        job = rt.enqueue(assignee=lead, title=f'Review {lead}', brief='Review only')['assignment']['assignment_id']
        assert rt.start_execution(job, agent_id=lead).status == 'running'
        assert job in rt.cancel(job)['cancelled_ids']
        rt = AssignmentRuntime(tmp_path)
        assert rt.start_execution(job, agent_id=peer).status == 'cancelled'


def test_independent_runtimes_share_one_execution_lease(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    first, second = AssignmentRuntime(tmp_path), AssignmentRuntime(tmp_path)
    job = first.enqueue(assignee='alpha', title='Lease check', brief='Inert')['assignment']['assignment_id']
    ready = Barrier(2, timeout=5)

    def claim(runtime, worker):
        ready.wait()
        record = runtime.start_execution(job, agent_id=worker)
        return record.agent_id, record.executions

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(claim, first, 'worker-a')
        b = pool.submit(claim, second, 'worker-b')
        assert a.result() == b.result()
        assert a.result()[1] == 1

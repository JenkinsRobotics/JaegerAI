from types import SimpleNamespace

import pytest

from jaeger_orchestration import RoutineStore


def read(runtime, params):
    from jaeger_gateway.navigation_routines import read_routines

    return read_routines(None, params, runtime=runtime)


def test_paused_metadata_only(tmp_path):
    routines = RoutineStore(tmp_path)
    runtime = SimpleNamespace(routines=routines)
    row = routines.save_routine(bot_id='chief', name='Daily', instruction='Review',
                                cron_expr='0 9 * * *', folder='private', enabled=False)
    assert read(runtime, {}) == {'routines': [{
        'id': row.routine_id, 'agent': 'chief', 'name': 'Daily', 'instruction': 'Review',
        'cron': '0 9 * * *', 'schedule': '0 9 * * * (local)', 'delivery': 'Bot DM',
        'actions': [],
    }]}
    assert routines.get(row.routine_id) == row


def test_owner_inventory_only(tmp_path):
    runtime = SimpleNamespace(routines=RoutineStore(tmp_path))
    assert read(runtime, {}) == {'routines': []}
    for params in (None, [], {'profile': 'other'}, {'id': 'x'}, {'bot_id': 'chief'}):
        with pytest.raises(ValueError):
            read(runtime, params)


@pytest.mark.parametrize('runtime', [None, SimpleNamespace(routines=None)])
def test_unavailable_not_empty(runtime):
    with pytest.raises(NotImplementedError):
        read(runtime, {})


def test_schedule_and_last_outcome_without_inventing_history(tmp_path):
    from datetime import datetime

    routines = RoutineStore(tmp_path)
    runtime = SimpleNamespace(routines=routines)
    row = routines.save_routine(bot_id='ops', name='Check', instruction='Review',
                                trigger_type='interval', interval_s=60)
    routines.claim_due(now=row.next_run_at)
    info, = read(runtime, {})['routines']
    assert info['schedule'] == 'Every 60 seconds'
    assert info['status'] == 'running'
    assert datetime.fromisoformat(info['last']).timestamp() == pytest.approx(row.next_run_at, abs=1e-6)
    next_run = routines.get(row.routine_id).next_run_at
    assert datetime.fromisoformat(info['next']).timestamp() == pytest.approx(next_run, abs=1e-6)
    assert 'runs' not in info and info['actions'] == []
    routines.record_outcome(row.routine_id, 'failed')
    assert read(runtime, {})['routines'][0]['status'] == 'failed'
    routines.record_outcome(row.routine_id, 'completed')
    assert 'status' not in read(runtime, {})['routines'][0]


@pytest.mark.parametrize('trigger', ['event', 'webhook'])
def test_external_trigger_excludes_configuration(tmp_path, trigger):
    routines = RoutineStore(tmp_path)
    routines.save_routine(bot_id='ops', name='Check', instruction='Review',
                          trigger_type=trigger, event_filter='private')
    info, = read(SimpleNamespace(routines=routines), {})['routines']
    assert info['schedule'] == trigger.title()
    assert set(info) == {'id', 'agent', 'name', 'instruction', 'schedule', 'delivery', 'actions'}

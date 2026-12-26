from types import SimpleNamespace as NS

import pytest
from jaeger_gateway.runtime_modules.bot_dm_service import list_bots_status
from jaeger_gateway.specialist_workspace import specialist_context, workspace
from jaeger_orchestration.roster import BotRoster


def test_workspace_isolation_and_status(tmp_path):
    roster = BotRoster(tmp_path, seed_specialists=False)
    a = roster.upsert(bot_id='analyst', name='Analyst', aliases=['atlas'], specialty='Research')
    b = roster.upsert(bot_id='editor', name='Editor', specialty='Writing')
    runner = roster.upsert(bot_id='tool', name='Tool', kind='runner', specialty='Execution')
    rt = NS(state_dir=tmp_path, bot_roster=roster, subagents=NS(list_agents=lambda **kw: []),
            assignments=NS(list_assignments=lambda **kw: []), store=NS(get_session=lambda sid: None))
    rows = {row['bot_id']: row for row in list_bots_status(rt)['bots']}
    assert rows['tool']['kind'] == 'runner'
    assert rows['analyst']['aliases'] == ['atlas']
    workspace(tmp_path, a, {'memory': 'reference-123'})
    workspace(tmp_path, roster.resolve('atlas'), {'skills': ['research', 'research']})
    assert workspace(tmp_path, a)['skills'] == ['research']
    assert 'reference-123' in specialist_context(rt, a)
    assert 'reference-123' not in specialist_context(rt, b)
    assert specialist_context(rt, runner) == ''
    for patch in [{'memory': 'a' * 4001}, {'skills': ['../escape']}, {'bot_id': 'other'}]:
        with pytest.raises(ValueError):
            workspace(tmp_path, a, patch)
    with pytest.raises(ValueError):
        workspace(tmp_path, runner)
    assert workspace(tmp_path, a)['memory'] == 'reference-123'


def test_reject_workspace_link(tmp_path):
    (tmp_path / 'specialist-workspaces').symlink_to(tmp_path)
    with pytest.raises(ValueError):
        workspace(tmp_path, NS(bot_id='test', kind='agent'))

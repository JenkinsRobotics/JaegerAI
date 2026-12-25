from unittest.mock import Mock

from jaeger_ai import cli


def test_backup_cli(monkeypatch):
    api = Mock(return_value={'ok': True, 'valid': False})
    monkeypatch.setattr(cli, '_api_json', api)
    for args in (['restore', 'id'], ['prune'], ['verify', '../id']):
        assert cli.main(['backup', *args]) == 2
    api.assert_not_called()
    assert cli.main(['backup', 'create', '--label', 'deploy']) == 0
    api.assert_called_with('POST', '/v1/system/backups', {'verify': True, 'label': 'deploy'}, timeout=300)
    assert cli.main(['backup', 'verify', 'id']) == 1
    assert cli.main(['backup', 'restore', 'id', '--confirm']) == 0
    assert api.call_args.args[2] == {'confirm': True}
    assert cli.main(['backup', 'prune', '--confirm']) == 0
    assert cli.main(['backup', 'list']) == 0


def test_dispatch_cli(monkeypatch):
    api = Mock(side_effect=[{'ok': True, 'session_id': sid} for sid in ('old', 'new')])
    monkeypatch.setattr(cli, '_api_json', api)
    assert cli.main(['dispatch', 'promote', 'new']) == 0
    assert api.call_args.args[2] == {'expected': 'old', 'session_id': 'new'}

import json

import pytest
from jaeger_models import omlx, omlx_trace


@pytest.mark.parametrize('fail', [True, False])
def test_provider_journal(tmp_path, monkeypatch, fail):
    monkeypatch.setenv('JAEGER_STATE_DIR', str(tmp_path))
    path = tmp_path / 'logs/omlx-requests.jsonl'

    def fake(*args, **kwargs):
        assert json.loads(path.read_text())['event'] == 'start'
        if fail:
            raise TimeoutError('private')
        return {'content': 'private'}

    monkeypatch.setattr(omlx.OpenAICompatModel, 'complete', fake)
    model = omlx.OmlxLocalModel('test', api_key='private')
    if fail:
        with pytest.raises(TimeoutError):
            model.complete([{'content': 'private'}])
    else:
        assert model.complete([{'content': 'private'}])['content'] == 'private'
    assert 'private' not in path.read_text()
    a, b = map(json.loads, path.read_text().splitlines())
    assert a['request'] == b['request'] and 'test' in a['model']
    assert b['error'] == ('TimeoutError' if fail else None)
    assert path.stat().st_mode & 0o077 == 0


def test_rotation_and_unwritable(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv('JAEGER_STATE_DIR', str(tmp_path))
    monkeypatch.setattr(omlx_trace, '_LIMIT', 1)
    with omlx_trace.trace_completion('test'):
        pass
    assert (tmp_path / 'logs/omlx-requests.jsonl.1').exists()
    monkeypatch.setenv('JAEGER_STATE_DIR', str(tmp_path / 'logs/omlx-requests.jsonl'))
    with omlx_trace.trace_completion('test'):
        pass
    assert 'Request journal unavailable:' in caplog.text
    assert str(tmp_path) not in caplog.text

from types import SimpleNamespace

import pytest
from jaeger_channels import ChannelHub


def test_only_registered_public_channels_without_probing(tmp_path, monkeypatch):
    from jaeger_gateway.navigation_connections import read_connections

    hub = ChannelHub(tmp_path)
    runtime = SimpleNamespace(channels=hub)
    monkeypatch.setattr(hub, '_connect', lambda: pytest.fail('outbox access'))
    assert read_connections(None, {}, runtime=runtime) == {'connections': []}
    hub.register_adapter('slack', lambda *_: pytest.fail('probe'))
    hub.register_adapter('private@example.invalid', lambda *_: pytest.fail('probe'))
    assert read_connections(None, {}, runtime=runtime) == {'connections': [{
        'id': 'channel:slack', 'name': 'Slack', 'category': 'Channels',
        'state': 'unknown', 'description': 'Outbound adapter registered. Connection not tested.',
    }]}


@pytest.mark.parametrize('params', [None, [], {'profile': 'other'}, {'id': 'slack'}])
def test_rejects_client_scope_before_inventory(params):
    from jaeger_gateway.navigation_connections import read_connections

    with pytest.raises(ValueError):
        read_connections(None, params, runtime=None)


def test_missing_inventory_is_not_an_empty_catalog():
    from jaeger_gateway.navigation_connections import read_connections

    with pytest.raises(NotImplementedError):
        read_connections(None, {}, runtime=None)

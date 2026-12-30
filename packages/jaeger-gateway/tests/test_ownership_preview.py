from copy import deepcopy

import pytest

from jaeger_gateway.compat.hermes.ownership_preview import Preview, preview_owner


@pytest.mark.parametrize('metadata,creation,expected', [
    ({}, None, Preview('unassigned')),
    ({}, 'engineer', Preview('candidate', 'engineer')),
    ({'bot_id': 'engineer'}, 'other', Preview('conflict')),
    ({'agent_id': 'other', 'bot_id': 'engineer'}, None, Preview('conflict')),
    ({'agent_id': 'retired'}, None, Preview('review')),
    ({'agent_id': 'hermes'}, None, Preview('review')),
    ({'agent_id': 'Rivet'}, 'systems_principal', Preview('consistent', 'systems_principal')),
    ({'hidden': True}, 'engineer', Preview('excluded')),
    ({'room_id': 'group'}, 'engineer', Preview('excluded')),
    ({'source': 'external_channel'}, 'engineer', Preview('excluded')),
    ({'agent_id': 3}, None, Preview('invalid')),
])
def test_preview(metadata, creation, expected):
    row = {'session_id': 'sess_example', 'metadata': metadata, 'title': 'engineer', 'model': 'engineer'}
    original = deepcopy(row)
    assert preview_owner(row, active_ids={'engineer', 'systems_principal'}, creation_owner=creation) == expected
    assert original == row

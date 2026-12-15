import pytest

from jaeger_cognition import BUILTIN_SPECIALIST_AGENTS


def read(params):
    from jaeger_gateway.navigation_agents import read_agents

    # Neither store nor runtime should be consulted for Office data.
    return read_agents(object(), params, runtime=object())


def test_directory_matches_specialists_without_inventing_profile_settings():
    assert BUILTIN_SPECIALIST_AGENTS
    assert read({}) == {
        'sections': [],
        'agents': [
            {'id': a.agent_id, 'machine': None, 'isDefault': None, 'section': None}
            for a in BUILTIN_SPECIALIST_AGENTS
        ],
    }


def test_exact_specialist_overview_exposes_labels_not_prompt_or_tools():
    for agent in BUILTIN_SPECIALIST_AGENTS:
        assert read({'agentId': agent.agent_id}) == {
            'agentId': agent.agent_id,
            'overview': {
                'name': agent.name,
                'instructions': 'Configured' if agent.discipline else 'Not configured',
                'actions': f'{len(agent.tool_scope)} tool scopes',
                **({'limits': 'Read only'} if agent.read_only else {}),
            },
        }


def test_missing_specialist_does_not_fall_back_to_directory():
    with pytest.raises(KeyError):
        read({'agentId': 'absent_specialist'})


@pytest.mark.parametrize('params', [
    None, [], {'scope': '*'}, {'agentId': 'x', 'owner': 'other'},
    {'agentId': None}, {'agentId': False}, {'agentId': ''}, {'agentId': ' x '},
])
def test_rejects_invalid_or_scoped_reads(params):
    with pytest.raises(ValueError):
        read(params)

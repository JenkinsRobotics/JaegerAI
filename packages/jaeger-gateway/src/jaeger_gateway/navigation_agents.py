"""Read the same specialist definitions as GET /v1/agents, without Office."""
from jaeger_cognition import BUILTIN_SPECIALIST_AGENTS


def read_agents(store, params, *, runtime) -> dict:
    if not isinstance(params, dict) or set(params) - {'agentId'}:
        raise ValueError
    if params:
        key = params['agentId']
        if not isinstance(key, str) or not key or key != key.strip():
            raise ValueError
        for agent in BUILTIN_SPECIALIST_AGENTS:
            if agent.agent_id == key:
                overview = dict(name=agent.name, instructions='Configured' if agent.discipline else 'Not configured',
                                actions=f'{len(agent.tool_scope)} tool scopes')
                if agent.read_only:
                    overview['limits'] = 'Read only'
                return dict(agentId=key, overview=overview)
        if key.startswith('profile-'):
            from .native_identity import load
            result = load(store, key)
            if result:
                return dict(agentId=key, overview=dict(name=result[0].name, style='Custom identity'))
        raise KeyError(key)
    # Specialist definitions have no host, default-profile or section binding.
    return {
        'sections': [],
        'agents': [
            {'id': a.agent_id, 'machine': None, 'isDefault': None, 'section': None}
            for a in BUILTIN_SPECIALIST_AGENTS
        ],
    }

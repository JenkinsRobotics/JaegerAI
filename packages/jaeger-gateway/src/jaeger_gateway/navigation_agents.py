"""Read the same specialist definitions as GET /v1/agents, without Office."""
import logging

from jaeger_cognition import BUILTIN_SPECIALIST_AGENTS

logger = logging.getLogger(__name__)


def _profile_rows(store) -> list[dict]:
    if not hasattr(store, '_connect'):
        return []
    try:
        with store._connect() as db:
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='nexus_agent_profiles'"
            ).fetchone()
            if not exists:
                return []
            return [
                {'id': str(r[0]), 'name': str(r[1])}
                for r in db.execute('SELECT agent_id, name FROM nexus_agent_profiles ORDER BY rowid')
                if r and r[0]
            ]
    except Exception:  # noqa: BLE001
        logger.debug('Could not list nexus_agent_profiles in read_agents', exc_info=True)
        return []


def _roster_bots(runtime) -> list:
    roster = getattr(runtime, 'bot_roster', None)
    list_fn = getattr(roster, 'list_bots', None)
    if not callable(list_fn):
        return []
    try:
        return [
            b for b in list_fn()
            if getattr(b, 'enabled', True) and str(getattr(b, 'kind', 'agent') or 'agent') != 'runner'
        ]
    except Exception:  # noqa: BLE001
        logger.debug('Could not list bot_roster in read_agents', exc_info=True)
        return []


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
        for bot in _roster_bots(runtime):
            if str(getattr(bot, 'bot_id', '') or '') == key:
                overview = dict(
                    name=str(getattr(bot, 'name', '') or key),
                    instructions='Configured' if str(getattr(bot, 'instructions', '') or '').strip() else 'Not configured',
                    actions=str(getattr(bot, 'specialty', '') or 'Roster agent'),
                )
                return dict(agentId=key, overview=overview)
        raise KeyError(key)
    # Specialist definitions have no host, default-profile or section binding.
    agents = [
        {'id': a.agent_id, 'machine': None, 'isDefault': None, 'section': None}
        for a in BUILTIN_SPECIALIST_AGENTS
    ]
    seen = {a['id'] for a in agents}
    for row in _profile_rows(store):
        if row['id'] not in seen:
            agents.append({'id': row['id'], 'machine': None, 'isDefault': None, 'section': None})
            seen.add(row['id'])
    for bot in _roster_bots(runtime):
        bid = str(getattr(bot, 'bot_id', '') or '').strip()
        if bid and bid not in seen:
            agents.append({'id': bid, 'machine': None, 'isDefault': None, 'section': None})
            seen.add(bid)
    return {
        'sections': [],
        'agents': agents,
    }

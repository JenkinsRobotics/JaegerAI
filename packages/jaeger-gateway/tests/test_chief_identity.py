from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jaeger_gateway.routes_canonical_ws import CanonicalRpcAuthority
from jaeger_gateway.runtime_modules import bot_dm_service as dm
from jaeger_gateway.store import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID, GatewayStore
from jaeger_orchestration.roster import BotRoster


@pytest.fixture
def rt(tmp_path):
    store = GatewayStore(tmp_path / 'identity.db')
    store.main_chat_session()
    return SimpleNamespace(store=store, bot_roster=BotRoster(tmp_path, seed_specialists=False), global_bus=Mock())


def test_chief_is_jaeger_internal_work_not_a_dm(rt):
    assert dm.ensure_bot_dm_session(rt, ' Chief ') == AGENT_SESSION_ID
    assert dm.append_bot_dm_message(rt, 'chief', 'assistant', 'internal update')
    assert rt.store.get_session('sess_bot_chief') is None
    assert not rt.store.list_messages(MAIN_CHAT_SESSION_ID)
    assert len(rt.store.list_messages(AGENT_SESSION_ID)) == 1
    assert rt.global_bus.publish.call_args.args[0] == 'agent_session.message'
    assert dm.ensure_bot_dm_session(rt, 'hermes') == 'sess_bot_hermes'


def test_legacy_session_does_not_advertise_phantom_agent(rt):
    sid = 'sess_bot_chief'
    rt.store.create_session(title='Direct Chat · @chief', session_id=sid,
                            metadata={'kind': 'bot_dm', 'internal': True, 'bot_id': 'chief'})
    rt.store.append_message(sid, 'assistant', 'previous entry')
    auth = Mock(_coordinator=Mock(active_generation=lambda _: 0),
                           _hub=Mock(current_generation=lambda _: 0),
                           _visible_requests=lambda *a, **k: [], _revision=lambda _: 1,
                           instance_id='test', authority_epoch=1)
    handle = CanonicalRpcAuthority._session_handle(auth, rt.store.get_session(sid), caller=Mock())
    assert handle['agent_id'] is None
    assert dm.ensure_bot_dm_session(rt, 'chief') == AGENT_SESSION_ID
    assert len(rt.store.list_messages(sid)) == 1
    assert not rt.store.list_messages(AGENT_SESSION_ID)


def test_reserved_lead_cannot_be_registered_as_specialist(rt):
    result = dm.upsert_bot_profile(rt, {'bot_id': 'Chief', 'name': 'Duplicate'})
    assert result['ok'] is False
    assert not dm.upsert_bot_profile(rt, {'name': 'Chief'})['ok']
    assert not dm.upsert_bot_profile(rt, {'name': 'Worker', 'is_chief': True})['ok']
    assert not rt.bot_roster.list_bots()


def test_existing_chief_is_not_a_specialist_or_dm_target(rt):
    from jaeger_orchestration.roster import SpecialistBot

    legacy = SpecialistBot.from_dict({'bot_id': 'chief', 'name': 'Chief', 'specialty': 'Dispatch'})
    rt.bot_roster._save_unlocked([legacy])
    assert rt.bot_roster.get('chief') is None
    assert not rt.bot_roster.list_bots()
    assert rt.bot_roster._load_unlocked()[0].bot_id == 'chief'

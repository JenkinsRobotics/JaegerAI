from types import SimpleNamespace as NS

import pytest
from jaeger_gateway.canonical_ws_authority import CanonicalRpcAuthority
from jaeger_gateway.compat.hermes.phone_api_agents_history import _jaeger_agent_roster
from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_directory import PhoneDirectory
from jaeger_gateway.contracts import ContractValidationError
from jaeger_gateway.session_visibility import SessionVisibility
from jaeger_gateway.store import GatewayStore

OWNER = "systems_principal"
PHONE = NS(approvals=NS(sessions=SessionVisibility()), is_owner_local=False)


@pytest.fixture
def device(tmp_path):
    def make(name):
        store = GatewayStore(tmp_path / (name + ".db"))
        bots = [NS(bot_id="rivet", name="Original")]
        store.bot_roster = NS(list_bots=lambda: bots)
        authority = NS(_store=store, _session_handle=lambda row, caller: dict(row))
        authority._check_session_visible = lambda *args: (
            CanonicalRpcAuthority._check_session_visible(authority, *args)
        )
        return PhoneDirectory(store, authority, None), bots

    return make


def ids(d):
    return {
        row["session_id"]
        for row in d.listing(PHONE, OWNER, {"include_hidden": True})["sessions"]
    }


@pytest.mark.parametrize(
    "sid,extra",
    [
        ("sess_job_private", {}),
        ("sess_room", {"room_id": "g"}),
        ("sess_conflict", {"agent_id": "default"}),
        ("sess_group", {"source": "bot_room"}),
    ],
)
def test_filtered_history(device, sid, extra):
    d, _ = device("a")
    d.store.create_session(session_id=sid, metadata={"bot_id": "rivet", **extra})
    assert not ids(d)
    with pytest.raises(ContractValidationError):
        d.require_session(PHONE, sid, OWNER)


def test_duplicate_local_ids_separate_stores(device):
    a, _ = device("a")
    b, _ = device("b")
    for d, owner in [(a, OWNER), (b, "default")]:
        d.store.create_session(session_id="sess_same", metadata={"agent_id": owner})
    assert ids(a) == {"sess_same"} and not ids(b)
    with pytest.raises(ContractValidationError):
        b.require_session(PHONE, "sess_same", OWNER)


def test_concordant_ownership_survives_alias_resolution(device):
    directory, _ = device("owner")
    sid = directory.store.create_session(metadata={"bot_id": "rivet", "agent_id": OWNER})["session_id"]
    assert ids(directory) == {sid}
    assert directory.require_session(PHONE, sid, OWNER)["metadata"]["bot_id"] == "rivet"


def test_rename_and_model(device, tmp_path):
    d, bots = device("a")
    sid = d.store.create_session(metadata={"bot_id": "rivet"})["session_id"]
    assert ids(d) == {sid}
    bots[0].name = "Updated"
    assert d.store.update_session_preferences(sid, model="cloud/other", workspace=None)
    assert d.rows()[OWNER]["display_name"] == "Updated"
    assert {
        r["id"] for r in _jaeger_agent_roster(PhoneBridgeState(tmp_path), d.store)
    } == set(d.rows()) | {"default"}
    assert ids(d) == {sid}
    assert d.require_session(PHONE, sid, OWNER)["metadata"]["bot_id"] == "rivet"


@pytest.mark.parametrize("flag", [{"retired": True}, {"enabled": False}])
def test_retired_canonical_not_revived_by_legacy_alias(device, flag):
    d, bots = device("a")
    bots.append(NS(bot_id=OWNER, **flag))
    assert OWNER not in d.rows()
    with pytest.raises(ContractValidationError):
        d.select({"profile": OWNER})


def test_configured_roster_respects_empty_and_hidden_entries(device, tmp_path):
    directory, bots = device("filtered")
    bots[:] = [NS(bot_id="one", temporary=True), NS(bot_id="two", kind="runner")]
    assert directory.rows() == {}
    state = PhoneBridgeState(tmp_path)
    bots[:] = [NS(bot_id=OWNER, retired=True)]
    state.update_section("custom_profiles", lambda _: {"rivet": {}, "unrelated": {}})
    assert {row["id"] for row in _jaeger_agent_roster(state, directory.store)} == {"default", "unrelated"}


def test_retired_flag_survives_roster_reload_and_an_unrelated_save(tmp_path):
    import json

    from jaeger_orchestration.roster import BotRoster

    roster_file = tmp_path / "bot_roster.json"
    roster_file.write_text(json.dumps({"bots": [
        {"bot_id": "rivet", "name": "Alias"},
        {"bot_id": OWNER, "enabled": True, "retired": True},
        {"bot_id": "worker", "temporary": True},
    ]}))
    store = GatewayStore(tmp_path / "reload.db")
    store.bot_roster = BotRoster(tmp_path, seed_specialists=False)
    directory = PhoneDirectory(store, None, None)
    assert OWNER not in directory.rows()
    assert "worker" not in directory.rows()
    store.bot_roster.upsert(bot_id="peer", name="Peer", specialty="Review")
    store.bot_roster = BotRoster(tmp_path, seed_specialists=False)
    assert set(directory.rows()) == {"peer"}
    assert store.bot_roster.get("rivet") is not None

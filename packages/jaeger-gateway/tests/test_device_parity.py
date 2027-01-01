from types import SimpleNamespace as NS

import pytest
from jaeger_gateway.canonical_ws_authority import CanonicalRpcAuthority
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

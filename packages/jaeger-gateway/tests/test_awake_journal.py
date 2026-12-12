"""Local journal views derive from owner receipts and never index project text."""

import json
from uuid import uuid4

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)

URL = "/v1/awake/journal"
OWNER = {"Sec-Fetch-Site": "same-origin"}
SECRET = "unrelated_private_marker"
PROOF = {
    "verdict": "complete",
    "content": SECRET,
    "reasoning": SECRET,
    "verification": {
        "runs": [
            {"command": SECRET, "exit_code": 1},
            {"command": SECRET, "exit_code": 0},
        ],
        "artifacts": [],
        "issues": [],
    },
}


def configure(repo, action, **values):
    repo.apply(
        {
            "action": action,
            "operation_id": str(uuid4()),
            "revision": repo.snapshot()["revision"],
            **values,
        }
    )


def record(store, sid, rid, result, status="completed"):
    store.admit_request(sid, SECRET, request_id=rid)
    store.settle_request(rid, status, result)


@pytest.fixture
def store(tmp_path):
    db = GatewayStore(tmp_path / "db")
    configure(db.awake, "configure", settings={"journal_work": True})
    configure(db.awake, "wake")
    return db


def test_journal_filters_non_owner_context_at_capture_and_on_read(store):
    for i, meta in enumerate(
        (
            {"restricted": True},
            {"bot_id": "other"},
            {"internal": True},
            {"agent_id": "coder"},
            {"character_id": "separate"},
            {"kind": "guest"},
        )
    ):
        sid = store.create_session(metadata=meta)["session_id"]
        record(store, sid, f"other-{i}", PROOF)
    store.create_session(session_id="sess_guest_fixture")
    record(store, "sess_guest_fixture", "old-guest", PROOF)
    owner = store.create_session()["session_id"]
    record(store, owner, "separate-agent", {**PROOF, "agent_id": "other"})
    record(store, owner, "separate-character", {**PROOF, "character_id": "other"})
    assert not store.awake.journal()
    # Emulate a linked guest from a previous version.
    with store.awake._db.connect() as conn:
        assert not conn.execute("SELECT * FROM awake_work").fetchall()
        conn.execute(
            "INSERT INTO awake_work(agent,request_id,recorded_at) VALUES ('default','old-guest',1)"
        )
    assert not store.awake.journal()


def test_incomplete_or_malformed_receipts_are_never_verified(store):
    sid = store.create_session()["session_id"]
    for i, evidence in enumerate(
        (
            {},
            {"issues": [SECRET]},
            {"artifacts": [{"sha256": "bad"}]},
            {"runs": [{"exit_code": False}]},
            {"runs": [{"exit_code": 1}]},
            {"runs": [{}]},
            {"artifacts": [None]},
            {"runs": "bad"},
        )
    ):
        record(
            store,
            sid,
            f"incomplete-{i}",
            {"verdict": "complete", "verification": evidence},
        )
    record(store, sid, "failed", PROOF, "failed")
    record(store, sid, "cancelled", PROOF, "cancelled")
    assert all(
        row["outcome"] in {"incomplete", "failed", "stopped"}
        for row in store.awake.journal()
    )


@pytest.mark.asyncio
async def test_journal_retrieval_correction_delete_and_restore(store, tmp_path):
    sid = store.create_session(title=SECRET, workspace=SECRET)["session_id"]
    record(store, sid, "early", PROOF)
    for i in range(31):
        record(store, sid, f"later-{i}", {"content": SECRET, "verdict": "complete"})
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected dispatch")
    )
    try:
        app = create_gateway_app(store=store, coordinator=coord, hub=hub)
        async with TestClient(TestServer(app)) as client:

            async def read(query=""):
                response = await client.get(URL + query)
                assert (
                    response.status == 200
                    and response.headers["Cache-Control"] == "no-store"
                )
                data = await response.json()
                assert SECRET not in json.dumps(data)
                return data

            first = await read()
            assert first["has_more"] and len(first["entries"]) == 30
            assert first["entries"][0]["outcome"] == "reported"
            assert not (await read("?q=" + SECRET))["entries"]
            assert len((await read("?offset=30"))["entries"]) == 2
            response = await client.post(
                URL,
                headers=OWNER,
                json={
                    "action": "search",
                    "offset": 0,
                    "q": "verified",
                    "since": 0,
                    "until": 1e12,
                },
            )
            (row,) = (await response.json())["entries"]
            assert (await read("?q=failed"))["entries"] == [row]
            assert row["request_id"] == "early" and row["session_id"] == sid
            assert row["reflection"] and row["proposal"] and row["observation"]
            assert (await read(f"?since={row['recorded_at'] + 5}"))["entries"] == []
            assert (await client.get(URL + "?offset=-1")).status == 400
            assert (
                await client.get(URL, headers={"Origin": "https://outside.invalid"})
            ).status == 403

            async def change(action, receipt, **extra):
                return await client.post(
                    URL,
                    headers=OWNER,
                    json={"action": action, "link": receipt, **extra},
                )

            link = row["link"]
            assert (
                await client.post(URL, json={"action": "remove", "link": link})
            ).status == 403
            assert (await change("assess", link, assessment=SECRET)).status == 400
            assert (await change("assess", link, assessment="incorrect")).status == 200
            (row,) = (await read("?q=incorrect"))["entries"]
            assert (
                row["outcome"] == "verified"
                and row["link"]["assessment"] == "incorrect"
            )
            assert (await change("remove", link)).status == 409  # stale assessment
            backup = row["link"]
            assert (await change("remove", backup)).status == 200
            restarted = GatewayStore(tmp_path / "db")
            assert restarted.get_request("early")["result"]["content"] == SECRET
            assert not (await read("?q=verified"))["entries"]
            configure(store.awake, "defaults")
            assert (await change("restore", backup)).status == 409
            configure(store.awake, "custom")
            assert (await change("restore", backup)).status == 200
            assert (await read("?q=incorrect"))["entries"] == [row]
            assert (await change("remove", backup)).status == 200
            restarted.settle_request("early", "completed", PROOF)
            assert not (await read("?q=verified"))["entries"]
            assert (await change("restore", backup)).status == 409
            store.delete_session(sid)
            assert (await change("restore", backup)).status == 409
            assert not GatewayStore(tmp_path / "db").awake.journal()
    finally:
        coord.close()


def test_migrate_existing_owner_links_with_no_assessment(store, tmp_path):
    sid = store.create_session()["session_id"]
    record(store, sid, "existing", PROOF)
    with store.awake._db.connect() as conn:
        conn.execute("ALTER TABLE awake_work DROP COLUMN assessment")
    migrated = GatewayStore(tmp_path / "db")
    (row,) = migrated.awake.journal()
    assert row["request_id"] == "existing" and row["assessment"] is None
    assert row["outcome"] == "verified"
    assert migrated.awake.change_journal(
        {"action": "assess", "link": row["link"], "assessment": "needs review"}
    )
    assert (
        GatewayStore(tmp_path / "db").awake.journal()[0]["assessment"] == "needs review"
    )


def test_turn_specific_identity_does_not_link_into_the_default_owner_journal(store):
    sid = store.create_session()["session_id"]
    coord = RunCoordinator(
        store=store, hub=SessionEventHub(), executor=lambda *_: PROOF
    )
    try:
        for identity in ({"character_id": "separate"}, {"agent_id": "other"}, {}):
            rid, future = coord.submit(sid, SECRET, **identity)
            future.result(timeout=5)
        (row,) = store.awake.journal()
        assert row["request_id"] == rid and row["outcome"] == "verified"
    finally:
        coord.close()


def test_legacy_unknown_scope_is_preserved_but_not_shown_or_restorable(store, tmp_path):
    sid = store.create_session()["session_id"]
    record(store, sid, "unknown", PROOF)
    backup = store.awake.journal()[0]["link"]
    with store.awake._db.connect() as conn:
        conn.execute("ALTER TABLE requests DROP COLUMN journal_eligible")
        conn.execute("ALTER TABLE awake_work DROP COLUMN assessment")
    migrated = GatewayStore(tmp_path / "db")
    assert migrated.awake.journal() == []
    with migrated.awake._db.connect() as conn:
        assert (
            conn.execute("SELECT request_id FROM awake_work").fetchone()[0] == "unknown"
        )
        conn.execute("DELETE FROM awake_work")
    assert not migrated.awake.change_journal({"action": "restore", "link": backup})


@pytest.mark.parametrize("aborted", [False, True])
def test_implicit_character_exclusion_survives_success_and_failure(store, aborted):
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT

    def executor(*_):
        ACTIVE_RUN_CONTEXT.get()["journal_excluded"] = True
        if aborted:
            raise RuntimeError("synthetic")
        return PROOF

    sid = store.create_session()["session_id"]
    coord = RunCoordinator(store=store, hub=SessionEventHub(), executor=executor)
    try:
        rid, future = coord.submit(sid, SECRET)
        future.exception(timeout=5)
        assert store.get_request(rid)["status"] == (
            "failed" if aborted else "completed"
        )
        assert store.awake.journal() == []
    finally:
        coord.close()


def test_real_runtime_filters_implicit_character_and_acp_before_settlement(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from jaeger_cognition.characters import CharacterCard
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.runtime_modules import acp_turn_runner
    from jaeger_models import ReplayModel

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    rt = ModularGatewayRuntime(
        state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True
    )
    try:
        configure(rt.store.awake, "configure", settings={"journal_work": True})
        configure(rt.store.awake, "wake")
        rt.characters.upsert(
            CharacterCard(character_id="other", name="Oriole", share_owner_memory=False)
        )
        rt.identity.set_active_character("other", allow_external=True)
        rt.model = ReplayModel([{"content": "Agreed."}, {"content": "Okay."}])
        monkeypatch.setattr(rt.reflector, "schedule_reflection", lambda **_: None)

        def dispatch(session_id=None):
            sid = rt.store.create_session(session_id=session_id)["session_id"]
            rid, future = rt.coordinator.submit(sid, "What time of year is spring?")
            future.result(timeout=10)
            assert rt.store.get_request(rid)["status"] == "completed"
            return rid

        dispatch()
        assert "Oriole" in str(rt.model.calls[0]["messages"])
        assert not rt.store.awake.journal()
        rt.identity.set_active_character(None)
        with monkeypatch.context() as acp:
            acp.setattr(
                rt,
                "bot_roster",
                {"test": SimpleNamespace(backend="acp", acp_agent="test")},
                raising=False,
            )
            acp.setattr(acp_turn_runner, "execute_acp_bot_turn", lambda *_: PROOF)
            dispatch("sess_bot_test")
        assert not rt.store.awake.journal()
        rid = dispatch()
        assert len(rt.model.calls) == 2
        assert [row["request_id"] for row in rt.store.awake.journal()] == [rid]
    finally:
        rt.close()


def test_import_cannot_create_a_link_for_work_that_was_never_opted_in(store):
    configure(store.awake, "defaults")
    sid = store.create_session()["session_id"]
    record(store, sid, "never-linked", PROOF)
    with store.awake._db.connect() as conn:
        stamp = conn.execute(
            "SELECT updated_at FROM requests WHERE request_id='never-linked'"
        ).fetchone()[0]
    configure(store.awake, "custom")
    fabricated = {
        "session_id": sid,
        "request_id": "never-linked",
        "updated_at": stamp,
        "recorded_at": stamp,
        "assessment": None,
    }
    assert not store.awake.change_journal({"action": "restore", "link": fabricated})
    assert not store.awake.journal()

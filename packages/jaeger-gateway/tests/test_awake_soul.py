"""Soul describes local evidence. It cannot write identity or authorize an action."""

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

SECRET = "private-project-instruction-742"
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


def configure(store, action="configure", **settings):
    command = {
        "action": action,
        "operation_id": str(uuid4()),
        "revision": store.awake.snapshot()["revision"],
    }
    if settings:
        command["settings"] = settings
    store.awake.apply(command)


@pytest.fixture
def store(tmp_path):
    db = GatewayStore(tmp_path / "db")
    configure(db, journal_work=True)
    configure(db, "wake")
    return db


def record(store, sid=None, result=PROOF):
    sid = sid or store.create_session(workspace=SECRET, title=SECRET)["session_id"]
    rid = str(uuid4())
    store.admit_request(sid, SECRET, request_id=rid)
    store.settle_request(rid, "completed", result)
    return sid, rid


def edit(store, rid, action="assess", **changes):
    (row,) = store.awake.journal_page(q=rid)["entries"]
    assert store.awake.change_journal(
        {"action": action, "link": row["link"], **changes}
    )
    return row["link"]


def test_independent_evidence_contradiction_and_erasure_recompute_from_unchanged_sources(
    store, tmp_path
):
    sid, first = record(store)
    assert store.awake.soul() == {"enabled": False, "traits": []}
    configure(store, soul_learning=True)
    original = store.get_request(first)
    once = store.awake.soul()
    assert [t["state"] for t in once["traits"]] == ["tentative", "tentative"]
    assert once == store.awake.soul()
    assert SECRET not in json.dumps(once)
    edit(store, first, assessment="confirmed")
    _, duplicate = record(store, sid)
    edit(store, duplicate, assessment="confirmed")
    assert all(
        t["confirmed_chats"] == 1 and t["state"] == "tentative"
        for t in store.awake.soul()["traits"]
    )
    _, second = record(store)
    edit(store, second, assessment="confirmed")
    learned = store.awake.soul()
    assert all(
        t["state"] == "learned" and t["confirmed_chats"] == 2 for t in learned["traits"]
    )
    edit(store, duplicate, assessment="incorrect")
    assert all(
        t["state"] == "disputed" and t["challenges"] == 1
        for t in store.awake.soul()["traits"]
    )
    edit(store, duplicate, assessment="confirmed")
    assert all(t["state"] == "learned" for t in store.awake.soul()["traits"])
    link = edit(store, second, "remove")
    reopened = GatewayStore(tmp_path / "db")
    after = reopened.awake.soul()
    assert all(t["state"] == "tentative" for t in after["traits"])
    assert second not in json.dumps(after)
    assert reopened.awake.change_journal({"action": "restore", "link": link})
    assert all(t["state"] == "learned" for t in reopened.awake.soul()["traits"])
    assert reopened.get_request(first) == original
    configure(reopened, soul_learning=False)
    assert reopened.awake.soul() == {"enabled": False, "traits": []}


def test_pin_retains_only_supported_sources_across_pages(store):
    configure(store, soul_learning=True)
    sid, rid = record(store)
    for _ in range(33):
        record(store, sid, {"verdict": "complete", "content": SECRET})
    malformed = {
        **PROOF,
        "verification": {
            "runs": [{"command": SECRET, "exit_code": False}],
            "issues": [],
            "artifacts": [],
        },
    }
    record(store, result=malformed)
    for meta in ({"bot_id": "other"}, {"restricted": True}, {"character_id": "other"}):
        record(store, store.create_session(metadata=meta)["session_id"])
    traits = store.awake.soul()["traits"]
    assert len(traits) == 2
    assert all([s["request_id"] for s in t["sources"]] == [rid] for t in traits)
    expired = traits[0]["sources"][0]["recorded_at"] + 91 * 86400
    assert not store.awake.soul(now=expired)["traits"]
    stale = edit(store, rid, "pin")
    assert not store.awake.change_journal({"action": "remove", "link": stale})
    assert store.awake.soul(now=expired)["traits"][0]["sources"][0]["pinned"]
    edit(store, rid, "unpin")
    assert not store.awake.soul(now=expired)["traits"]
    edit(store, rid, "pin")
    edit(store, rid, "remove")
    assert not store.awake.soul()["traits"]


@pytest.mark.asyncio
async def test_projection_is_local_read_only_and_contains_no_free_text(store):
    configure(store, soul_learning=True)
    _, rid = record(store)
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected model call")
    )
    try:
        app = create_gateway_app(store=store, coordinator=coord, hub=hub)
        async with TestClient(TestServer(app)) as client:
            url = "/v1/awake/soul"
            assert (
                await client.get(url, headers={"Origin": "https://elsewhere.invalid"})
            ).status == 403
            response = await client.get(url)
            assert (
                response.status == 200
                and response.headers["Cache-Control"] == "no-store"
            )
            projection = await response.json()
            assert projection == store.awake.soul() and SECRET not in json.dumps(
                projection
            )
            assert (await client.post(url, json={"trait": SECRET})).status == 405
            link = store.awake.journal()[0]["link"]
            for extra in (
                {"grant": True},
                {"traits": [SECRET]},
                {"instructions": SECRET},
            ):
                response = await client.post(
                    "/v1/awake/journal",
                    headers={"Sec-Fetch-Site": "same-origin"},
                    json={"action": "pin", "link": link, **extra},
                )
                assert response.status == 400
            assert store.get_request(rid)["result"] == PROOF
    finally:
        coord.close()


def test_disabling_link_capture_and_deleting_sources_cannot_recreate_evidence(
    store, tmp_path
):
    configure(store, soul_learning=True)
    sid, first = record(store)
    review_before = store.awake.soul()["traits"][0]["latest_evidence"]
    edit(store, first, assessment="confirmed")
    review_after = store.awake.soul()["traits"][0]["latest_evidence"]
    assert review_after >= review_before
    configure(store, journal_work=False)
    _, second = record(store)
    assert second not in json.dumps(store.awake.soul())
    assert first in json.dumps(store.awake.soul())
    edit(store, first, "pin")
    backup = store.awake.journal()[0]["link"]
    assert backup["pinned"]
    assert store.delete_session(sid)
    reopened = GatewayStore(tmp_path / "db")
    configure(reopened, journal_work=True)
    assert not reopened.awake.change_journal({"action": "restore", "link": backup})
    assert reopened.awake.soul()["traits"] == []


def test_older_corrected_source_is_still_visible_among_recent_examples(store):
    configure(store, soul_learning=True)
    _, first = record(store)
    for _ in range(6):
        _, rid = record(store)
        edit(store, rid, assessment="confirmed")
    edit(store, first, assessment="incorrect")
    assert all(t["state"] == "disputed" for t in store.awake.soul()["traits"])
    edit(store, first, assessment="confirmed")
    for trait in store.awake.soul()["traits"]:
        assert trait["state"] == "learned"
        assert trait["confirmed_chats"] == 7
        assert any(
            s["request_id"] == first and s["reviewed_at"] == trait["latest_evidence"]
            for s in trait["sources"]
        )

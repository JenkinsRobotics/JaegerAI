"""Receipt and transcript failures the installed keyboard and restart gate must detect."""

import pytest
from jaeger_gateway import GatewayStore

from dev.scripts.workbench_recovery import settled_chat

TURNS = [("Initial review", "ONE"), ("Continue review", "TWO")]


@pytest.fixture
def history(tmp_path):
    database = tmp_path / "gateway.sqlite3"
    store = GatewayStore(database)
    sid = store.create_session()["session_id"]

    def add(index, *, session=sid, verdict="complete"):
        prompt, reply = TURNS[index]
        rid = f"review-{index}"
        store.admit_request(session, prompt, request_id=rid)
        store.append_message(session, "user", prompt)
        store.append_message(session, "assistant", reply)
        store.settle_request(rid, "completed", {"verdict": verdict, "content": reply})

    add(0)
    return database, store, sid, add


def test_restart_proof_requires_both_stable_request_ids(history):
    database, _, sid, add = history
    add(1)
    assert settled_chat(database, TURNS) == [(sid, "review-0"), (sid, "review-1")]


def test_visible_answer_cannot_hide_incomplete_verdict(history):
    database, _, _, add = history
    add(1, verdict="incomplete")
    with pytest.raises(RuntimeError, match="verdict"):
        settled_chat(database, TURNS)


def test_restart_proof_rejects_followup_in_another_chat(history):
    database, store, _, add = history
    add(1, session=store.create_session()["session_id"])
    with pytest.raises(RuntimeError, match="session"):
        settled_chat(database, TURNS)


def test_restart_proof_rejects_duplicate_reply(history):
    database, store, sid, add = history
    add(1)
    store.append_message(sid, "assistant", "TWO")
    with pytest.raises(RuntimeError, match="duplicated"):
        settled_chat(database, TURNS)


def test_restart_proof_rejects_extra_admission_even_without_an_answer(history):
    database, store, sid, add = history
    add(1)
    store.admit_request(sid, TURNS[1][0], request_id="duplicate")
    with pytest.raises(RuntimeError, match="Unexpected"):
        settled_chat(database, TURNS)

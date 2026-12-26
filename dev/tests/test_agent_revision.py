from types import SimpleNamespace

import pytest

from jaeger_gateway.runtime_modules import grokbot_team_service as service
from jaeger_orchestration import RoutineError
from jaeger_orchestration.routines import BotExchangeStore


def test_revision_after_reopen(tmp_path, monkeypatch):
    store = BotExchangeStore(tmp_path)

    def save(text, status="completed"):
        eid = store.enqueue(source_bot_id="chief", target_bot_id="auditor", text=text)[
            "exchange_id"
        ]
        store.settle(eid, status=status, reply="result: " + text)
        return eid

    first = save("Safari checklist")
    save("unrelated work")
    failed = save("failed task", "failed")
    bot = SimpleNamespace(bot_id="auditor", created_at=1, kind="agent")
    prompts = []

    def spawn(prompt, **kwargs):
        prompts.append(prompt)
        return "worker-" + str(len(prompts))

    rt = SimpleNamespace(
        bot_exchanges=BotExchangeStore(tmp_path),
        bot_roster=SimpleNamespace(get=lambda _: bot),
        global_bus=SimpleNamespace(publish=lambda *_: None),
        governor=SimpleNamespace(snapshot=lambda: {}),
        subagents=SimpleNamespace(spawn=spawn),
    )
    monkeypatch.setattr(service, "ensure_bot_dm_session", lambda *_: "dm")
    monkeypatch.setattr(service, "_bot_sandbox_profile", lambda *_: None)

    def send(eid, src="chief", dst="auditor"):
        return service.send_async_bot_message(
            rt,
            source_bot_id=src,
            target_bot_id=dst,
            text="revise item two",
            reply_to_exchange_id=eid,
        )

    revision = send(first)["exchange"]["exchange_id"]
    assert BotExchangeStore(tmp_path).get(revision)["reply_to_exchange_id"] == first
    assert (
        "result: Safari checklist" in prompts[0] and "unrelated work" not in prompts[0]
    )
    send("")
    assert "Safari checklist" not in prompts[1]
    for args in [(failed,), ("missing",), (first, "other"), (first, "chief", "other")]:
        with pytest.raises(RoutineError, match="eligible"):
            send(*args)
    bot.created_at = store.get(first)["created_at"] + 1
    with pytest.raises(RoutineError, match="eligible"):
        send(first)
    assert len(prompts) == 2
    assert len(store.agent_history("auditor")) == 5


def test_upgrade_existing_ledger(tmp_path):
    import sqlite3

    store = BotExchangeStore(tmp_path)
    eid = store.enqueue(
        source_bot_id="chief", target_bot_id="auditor", text="existing"
    )["exchange_id"]
    store.settle(eid, status="completed", reply="unchanged")
    with sqlite3.connect(tmp_path / "bot_routines.sqlite3") as conn:
        conn.execute("ALTER TABLE bot_exchanges DROP COLUMN reply_to_exchange_id")
    row = BotExchangeStore(tmp_path).get(eid)
    assert row["reply_to_exchange_id"] == ""
    assert row["reply_text"] == "unchanged"


def test_keyed_worker_continuity(tmp_path, monkeypatch):
    bot = SimpleNamespace(bot_id="auditor", created_at=1, kind="agent")
    calls = []

    def spawn(prompt, **kw):
        calls.append((prompt, kw["on_complete"]))
        return f"worker-{len(calls)}"

    events = []
    rt = SimpleNamespace(
        bot_roster=SimpleNamespace(get=lambda _: bot),
        global_bus=SimpleNamespace(publish=lambda *e: events.append(e)),
        governor=SimpleNamespace(snapshot=lambda: {}),
        subagents=SimpleNamespace(spawn=spawn),
    )
    monkeypatch.setattr(service, "ensure_bot_dm_session", lambda *_: "dm")
    monkeypatch.setattr(service, "_bot_sandbox_profile", lambda *_: None)

    def send(key, **extra):
        rt.bot_exchanges = BotExchangeStore(tmp_path)
        return service.send_async_bot_message(
            rt,
            source_bot_id="chief",
            target_bot_id="auditor",
            text="review",
            assignment_key=key,
            **extra,
        )["exchange"]

    first = send("tb_1")
    with pytest.raises(RoutineError, match="active"):
        send("tb_1")
    report = "Safari" + "x" * 20000 + "end"
    calls[-1][1]({"content": report})
    assert events[-1][1]["status"] == "completed"
    send("tb_2")
    calls[-1][1]({"content": "unrelated"})
    assert send("tb_1")["reply_to_exchange_id"] == first["exchange_id"]
    assert rt.bot_exchanges.get(first["exchange_id"])["reply_text"] == report
    prompt = calls[-1][0]
    assert "Safari" in prompt and "excerpt" in prompt and "unrelated" not in prompt
    calls[-1][1]({"content": "updated"})
    bot.created_at = rt.bot_exchanges.get(first["exchange_id"])["created_at"] + 10
    assert not send("tb_1")["reply_to_exchange_id"]
    assert "updated" not in calls[-1][0]
    bot.created_at = 1
    rt.governor.snapshot = lambda: {"estop_active": True}
    assert send("tb_3")["status"] == "failed"
    rt.governor.snapshot = lambda: {}

    def fail(*args, **kwargs):
        raise RuntimeError("offline")

    rt.subagents.spawn = fail
    with pytest.raises(RuntimeError, match="offline"):
        send("tb_3")
    rt.subagents.spawn = spawn
    assert send("tb_3")["status"] == "queued"


def test_late_callback_does_not_revive_timed_out_assignment(tmp_path):
    store = BotExchangeStore(tmp_path)
    eid = store.enqueue(
        source_bot_id="chief",
        target_bot_id="auditor",
        text="review",
        assignment_key="job",
        agent_created_at=1,
    )["exchange_id"]
    store.settle(eid, status="failed", detail="timeout")
    events = []
    rt = SimpleNamespace(
        bot_exchanges=BotExchangeStore(tmp_path),
        global_bus=SimpleNamespace(publish=lambda *args: events.append(args)),
    )
    service._settle_bot_exchange(
        rt, eid=eid, src="chief", dst="auditor", result={"content": "late result"}
    )
    assert store.get(eid)["detail"] == "timeout"
    assert store.assignment_head("auditor", "job", 1) == ""
    assert not events


def test_completed_assignment_survives_late_timeout(tmp_path):
    store = BotExchangeStore(tmp_path)
    eid = store.enqueue(source_bot_id="chief", target_bot_id="auditor", text="review")[
        "exchange_id"
    ]
    first = store.settle(eid, status="completed", reply="accepted")
    row, changed = BotExchangeStore(tmp_path).settle_once(
        eid, status="failed", detail="timeout"
    )
    assert not changed and row == first
    with pytest.raises(RoutineError, match="not found"):
        store.settle("missing", status="failed")

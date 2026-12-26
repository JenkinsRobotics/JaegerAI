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

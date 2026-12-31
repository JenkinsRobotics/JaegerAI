"""Tests for urgent wake vs held FYI delivery and ask_id reply threading."""

from __future__ import annotations

from pathlib import Path

from jaeger_orchestration.bot_exchange import BotExchangeStore


def test_urgent_wakes_and_fyi_is_held_until_next_turn(tmp_path: Path) -> None:
    store = BotExchangeStore(tmp_path)
    urgent = store.enqueue(source_bot_id="jaeger", target_bot_id="ares", text="Urgent CI fix", priority="urgent")
    fyi = store.enqueue(source_bot_id="jaeger", target_bot_id="ares", text="FYI baseline logged", priority="fyi")

    assert urgent["wake_on_reply"] is True
    assert fyi["wake_on_reply"] is False

    pending = store.pending_held("ares")
    assert len(pending) == 1
    assert pending[0]["ask_id"] == fyi["ask_id"]

    drained = store.drain_held("ares")
    assert len(drained) == 1
    assert drained[0]["exchange_id"] == fyi["exchange_id"]
    assert store.pending_held("ares") == []

    reply = store.enqueue(
        source_bot_id="ares",
        target_bot_id="jaeger",
        text="Fixed CI",
        reply_to_exchange_id=urgent["ask_id"],
    )
    assert reply["replying_to"] == urgent["ask_id"]

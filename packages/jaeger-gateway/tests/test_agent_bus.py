"""Tests for Agent-to-Agent Direct Messaging Bus & Graceful Restart Drain."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway.store import GatewayStore


def test_agent_bus_send_list_count_and_ack(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")

    sent = store.send_agent_message(
        from_agent="antigravity",
        to_agent="jaeger",
        kind="restart_request",
        subject="Graceful restart requested",
        body="Finished Apple Home + Avatar v2; checkpoint cleanly when ready.",
        metadata={"reason": "deploy_v2"},
    )
    assert sent["message_id"].startswith("amsg_")
    assert sent["status"] == "unread"
    assert store.count_unread_agent_messages("jaeger") == 1

    inbox = store.list_agent_messages(to_agent="jaeger", status="unread")
    assert len(inbox) == 1
    assert inbox[0]["from_agent"] == "antigravity"
    assert inbox[0]["metadata"]["reason"] == "deploy_v2"

    acked = store.ack_agent_message(
        sent["message_id"],
        acked_by="jaeger",
        reply_body="Checkpointed cleanly; safe to restart.",
    )
    assert acked is not None
    assert acked["status"] == "acked"
    assert acked["reply_body"] == "Checkpointed cleanly; safe to restart."
    assert store.count_unread_agent_messages("jaeger") == 0

    # Broadcast messages to 'all' appear in every peer agent's inbox
    bcast = store.send_agent_message(
        from_agent="jaeger",
        to_agent="all",
        kind="status",
        body="Restart complete; all tools online.",
    )
    assert bcast["to_agent"] == "all"
    assert any(m["message_id"] == bcast["message_id"] for m in store.list_agent_messages(to_agent="antigravity"))

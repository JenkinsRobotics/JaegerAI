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


def test_agent_bus_and_bot_messaging_resolve_ares_primary_aliases(tmp_path: Path) -> None:
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.runtime_modules.grokbot_bot_messaging import send_async_bot_message

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        msg = rt.store.send_agent_message(
            from_agent="@alpha",
            to_agent="@ares",
            kind="handoff",
            subject="Reliability upgrade handoff",
            body="Build receipt-gated completion and strict model routing.",
        )
        assert msg["from_agent"] == "alpha"
        assert msg["to_agent"] == "ares"
        # Messages addressed to 'ares' or '@ares' appear in Jaeger's primary dispatcher inbox
        assert rt.store.count_unread_agent_messages("jaeger") >= 1
        assert any(m["message_id"] == msg["message_id"] for m in rt.store.list_agent_messages(to_agent="jaeger"))

        # message_bot('@ares') routes cleanly to 'chief' instead of 404 unknown_bot
        res = send_async_bot_message(
            rt,
            source_bot_id="@alpha",
            target_bot_id="@ares",
            text="Ready for review.",
            dispatch=False,
        )
        assert res["ok"] is True
        assert res["exchange"]["source_bot_id"] == "alpha"
        assert res["exchange"]["target_bot_id"] == "chief"
    finally:
        rt.close()


def test_worker_model_exact_cloud_override_disables_silent_local_fallback(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.runtime_modules.subagent_loop_builder import _worker_model
    from jaeger_models import PreflightGuardedModel, StickyFallbackModel

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        # Default model_routing.json has worker_policy="" so specialist model_override branch is exercised directly
        rt.routing.update(fallback="ollama:qwen2.5:7b")
        bot = SimpleNamespace(model_override="codex:gpt-6.3-astra")
        model = _worker_model(rt, "sub_alpha_1", bot, None, admitted=False, is_autonomous=True)
        inner = getattr(model, "_inner", model)
        if isinstance(inner, PreflightGuardedModel):
            assert inner._allow_local_fallback is False
            assert inner._allow_provider_failover is False
            assert not isinstance(inner._primary, StickyFallbackModel)
        else:
            assert not isinstance(inner, StickyFallbackModel)
    finally:
        rt.close()

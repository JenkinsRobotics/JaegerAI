"""Tests for autonomous Lead post-report continuation: SHA forwarding, gap fix, queue advance."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway.runtime_modules.lead_continuation import LeadContinuationCoordinator
from jaeger_orchestration.bot_exchange import BotExchangeStore
from jaeger_orchestration.task_board import TaskBoard


class _MiniRuntime:
    def __init__(self, state_dir: Path) -> None:
        self.bot_exchanges = BotExchangeStore(state_dir)
        self.task_board = TaskBoard(state_dir)
        self.bot_roster = None


def test_lead_forwards_sha_dispatches_gap_and_advances_queue(tmp_path: Path) -> None:
    rt = _MiniRuntime(tmp_path)
    coord = LeadContinuationCoordinator(rt)
    rt.bot_exchanges.add_settle_listener(coord.on_worker_report)

    item_1 = rt.task_board.add_item(title="Task 1", brief="Ship A", for_bot="worker_a")
    item_2 = rt.task_board.add_item(title="Task 2", brief="Ship B", for_bot="worker_b")
    ask = rt.bot_exchanges.enqueue(source_bot_id="jaeger", target_bot_id="worker_a", text=f"Run {item_1.item_id}")
    rt.bot_exchanges.settle(ask["exchange_id"], status="completed", reply="Done at commit abc1234; remaining gap: add edge test.")

    history = rt.bot_exchanges.agent_history("jaeger")
    verify_msgs = [m for m in history if "abc1234" in m["request_text"] and m["from_bot"] == "jaeger"]
    assert verify_msgs, "Expected Lead to forward SHA to independent peer verifier"
    assert verify_msgs[0]["to_bot"] != "worker_a"
    gap_msgs = [m for m in history if "gap remediation" in m["request_text"].lower()]
    assert gap_msgs, "Expected Lead to dispatch gap remediation"
    refreshed_2 = rt.task_board.get(item_2.item_id)
    assert refreshed_2 is not None and refreshed_2.state == "working"

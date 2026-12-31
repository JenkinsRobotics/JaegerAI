"""Tests ensuring SmartApprover blocks self-approval and non-owner approval of send/push/merge."""

from __future__ import annotations

from jaeger_authority.smart_approval import SmartApprover, SmartVerdict


def test_smart_approver_blocks_self_approval() -> None:
    sa = SmartApprover(evaluator=lambda s, u, t: "APPROVE")
    res = sa.assess_command(
        "git push origin 0.0.9-dev",
        "Push branch",
        context={"requester_agent_id": "worker_a", "approver_agent_id": "worker_a"},
    )
    assert res.verdict == SmartVerdict.DENY
    assert res.overridden_by_safety_floor is True


def test_smart_approver_blocks_worker_and_system_wake_push_merge_send() -> None:
    sa = SmartApprover(evaluator=lambda s, u, t: "APPROVE")
    for role in ("worker", "teammate", "system_wake"):
        for cmd in ("git push origin main", "git merge feature", "send_email --to user@example.com"):
            res = sa.assess_command(
                cmd,
                "External action",
                context={"actor_role": role, "owner_authenticated": False},
            )
            assert res.verdict != SmartVerdict.APPROVE
            assert res.overridden_by_safety_floor is True

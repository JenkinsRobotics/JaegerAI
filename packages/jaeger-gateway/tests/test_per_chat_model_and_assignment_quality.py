"""End-to-end architectural regressions for per-chat model selection, multi-hop group chat,
supervised group context, group-origin worker handoffs, and assignment quality gating.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_cognition import IdentityProfile
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.runtime_modules.group_tool_executor import (
    enqueue_peer_followups,
    extract_peer_followup_targets,
)
from jaeger_gateway.runtime_modules.group_turn_runner import (
    GroupMemberProfile,
    _persist_attributed_reply,
    execute_group_turn,
)
from jaeger_gateway.runtime_modules.subagent_delegator import _deliver_subagent_handoff
from jaeger_gateway.sse_middleware import _TRUSTED_SUPERVISED_SESSION
from jaeger_gateway.stream import SessionEventHub
from jaeger_orchestration.assignment_runtime import AssignmentRuntime, TurnEvidence


@pytest.mark.asyncio
async def test_per_chat_model_selection_isolated_across_sessions(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    sess_a = store.create_session(title="Chat A")["session_id"]
    sess_b = store.create_session(title="Chat B")["session_id"]
    global_state = {"primary": "ollama:qwen3:8b", "fallback": "ollama:qwen3:4b", "primary_pinned": False}

    def _routing_provider():
        return {"active": global_state["primary"], "routing": dict(global_state)}

    def _routing_updater(patch: dict):
        global_state.update({k: v for k, v in patch.items() if v is not None})
        return {"active": global_state["primary"], "routing": dict(global_state)}

    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback"}),
        routing_provider=_routing_provider,
        routing_updater=_routing_updater,
    )
    hdrs = {"Authorization": "Bearer owner-tok"}

    async with TestClient(TestServer(app)) as client:
        # 1. Global routing advertises session_selection=True
        r0 = await client.get("/v1/models/routing", headers=hdrs)
        assert r0.status == 200
        d0 = await r0.json()
        assert d0["routing"]["session_selection"] is True
        assert d0["routing"]["primary"] == "ollama:qwen3:8b"

        # 2. Selecting a model for Chat A mutates ONLY Chat A, never global or Chat B
        r_sel = await client.put(
            "/v1/models/selection",
            headers=hdrs,
            json={"session_id": sess_a, "provider": "ollama", "model": "ollama:llama3.2:3b"},
        )
        assert r_sel.status == 200
        d_sel = await r_sel.json()
        assert d_sel["active"] == "ollama:llama3.2:3b"
        assert d_sel["routing"]["session_selection"] is True
        assert d_sel["routing"]["primary"] == "ollama:qwen3:8b"
        assert d_sel["routing"]["session_model"] == "ollama:llama3.2:3b"
        assert d_sel["routing"]["global_primary"] == "ollama:qwen3:8b"
        assert global_state["primary"] == "ollama:qwen3:8b"

        # 3. Reading routing scoped to Chat A vs Chat B proves strict isolation
        ra = await (await client.get(f"/v1/models/routing?session_id={sess_a}", headers=hdrs)).json()
        rb = await (await client.get(f"/v1/models/routing?session_id={sess_b}", headers=hdrs)).json()
        assert ra["active"] == "ollama:llama3.2:3b"
        assert ra["routing"]["session_model"] == "ollama:llama3.2:3b"
        assert ra["routing"]["primary"] == "ollama:qwen3:8b"
        assert ra["routing"]["global_primary"] == "ollama:qwen3:8b"
        assert rb["active"] == "ollama:qwen3:8b"
        assert rb["routing"]["primary"] == "ollama:qwen3:8b"
        assert rb["routing"]["session_model"] == ""

        # 4. Follow-default clears ONLY Chat A back to global primary
        r_def = await client.post("/v1/models/follow-default", headers=hdrs, json={"session_id": sess_a})
        assert r_def.status == 200
        d_def = await r_def.json()
        assert d_def["routing"]["primary"] == "ollama:qwen3:8b"
        assert d_def["routing"]["session_model"] == ""
        ra_after = await (await client.get(f"/v1/models/routing?session_id={sess_a}", headers=hdrs)).json()
        assert ra_after["routing"]["primary"] == "ollama:qwen3:8b"


def test_assignment_quality_gate_rejects_majority_failed_tool_calls(tmp_path: Path) -> None:
    rt = AssignmentRuntime(tmp_path)
    asg = rt.enqueue(
        origin="person",
        requester="chief",
        assignee="alpha",
        title="Trace group routing",
        brief="Inspect group_turn_runner.py",
    )["assignment"]
    rt.start_execution(asg["assignment_id"], agent_id="sub_alpha_bad")
    bad = rt.record_execution_end(
        asg["assignment_id"],
        verdict="complete",
        content="Hallucinated missing input_id diagnosis",
        evidence=TurnEvidence(steps=7, ok_tool_calls=7, failed_tool_calls=10),
    )
    assert bad["assignment"]["status"] == "failed"
    assert bad["assignment"]["outcome"] == "tool_errors"
    assert "10 failed vs 7 ok" in bad["assignment"]["outcome_detail"]

    # Healthy run with mostly successful tools still completes normally.
    asg2 = rt.enqueue(
        origin="person",
        requester="chief",
        assignee="alpha",
        title="Verify clean fix",
        brief="Run targeted pytest",
    )["assignment"]
    rt.start_execution(asg2["assignment_id"], agent_id="sub_alpha_ok")
    good = rt.record_execution_end(
        asg2["assignment_id"],
        verdict="complete",
        content="Verified fix cleanly.",
        evidence=TurnEvidence(steps=4, ok_tool_calls=5, failed_tool_calls=1),
    )
    assert good["assignment"]["status"] == "completed"
    assert good["assignment"]["outcome"] == "done"


def test_multihop_group_followup_bounded_and_stop_and_persistence_honest(tmp_path: Path, monkeypatch) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    core_groups = CoreGroupStore(store)
    grp = core_groups.create_group(
        name="Ares & Alpha",
        members=[
            {"member_id": "jaeger", "member_type": "agent", "display_name": "Ares"},
            {"member_id": "alpha", "member_type": "agent", "display_name": "Alpha"},
        ],
    )
    gid = grp["group_id"]
    sess = store.create_session(title="Ares & Alpha", metadata={"kind": "group", "group_id": gid, "agent_ids": ["jaeger", "alpha"]})
    sid = sess["session_id"]

    ares = GroupMemberProfile(
        member_id="jaeger", display_name="Ares", role="Coordinator",
        instructions="", model_override="", aliases=("ares", "jaeger"), is_primary=True,
    )
    alpha = GroupMemberProfile(
        member_id="alpha", display_name="Alpha", role="Verifier",
        instructions="", model_override="", aliases=("alpha",), is_primary=False,
    )

    # 1. Peer mention extraction ignores code blocks and self-mentions
    targets = extract_peer_followup_targets(
        "Ignore `@alpha` in code, but @jaeger please fix line 262.",
        speaker=alpha,
        members=[ares, alpha],
    )
    assert [t.member_id for t in targets] == ["jaeger"]

    # 2. Multi-hop queue is strictly bounded even under mutual @mentions
    queue: list[tuple[GroupMemberProfile, int, str]] = []
    enqueue_peer_followups(
        queue,
        reply_text="@jaeger check blocker",
        member=alpha,
        members=[ares, alpha],
        hop=0,
        max_hops=2,
        turns_per_member={"jaeger": 1, "alpha": 1},
        max_turns_per_member=2,
        replies_count=2,
        max_total_turns=4,
    )
    assert len(queue) == 1 and queue[0][0].member_id == "jaeger" and queue[0][1] == 1

    # 3. Full execute_group_turn: Ares -> Alpha (@jaeger) -> Ares follow-up without owner nudge
    from jaeger_gateway.runtime_modules import group_turn_runner as gtr

    calls: list[tuple[str, str]] = []
    scripted = [
        "Initial patch ready. @alpha please review.",
        "@jaeger found 1 blocker: check stop guard.",
        "Fixed stop guard and verified locally. @alpha confirm.",
        "Confirmed clean.",
    ]

    def _fake_invoke(rt, *, member, peer_followup_from="", **kwargs):
        idx = len(calls)
        calls.append((member.member_id, peer_followup_from))
        return {"content": scripted[idx], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    monkeypatch.setattr(gtr, "invoke_group_member", _fake_invoke)
    monkeypatch.setattr(gtr, "resolve_group_members", lambda rt, g, m: ([ares, alpha], core_groups))
    monkeypatch.setattr(gtr, "_resolve_member_model", lambda *a, **k: (object(), "codex:gpt-6.3-astra"))

    rt = SimpleNamespace(
        store=store,
        governor=SimpleNamespace(begin_owner_work=lambda **kw: None, end_owner_work=lambda: None, snapshot=lambda: {}),
        identity=SimpleNamespace(get=lambda: IdentityProfile(owner_name="Matthew", ai_name="Ares")),
        state_dir=tmp_path,
    )
    hub = SessionEventHub()
    gen1 = hub.open_generation(sid)
    res = execute_group_turn(rt, sid, "Fix the group chat bug", gen1, hub)
    assert res["ok"] is True
    assert [c[0] for c in calls] == ["jaeger", "alpha", "jaeger", "alpha"]
    assert calls[2] == ("jaeger", "Alpha")
    assert calls[3] == ("alpha", "Ares")
    assert len(res["group_replies"]) == 4
    assert res["group_messages_persisted"] is True
    # All 4 agent replies persisted into CoreGroupStore without idempotency key collisions!
    stored_msgs = core_groups.list_messages(gid, limit=20)
    agent_msgs = [m for m in stored_msgs if m.get("sender_kind") == "agent"]
    assert len(agent_msgs) == 4

    # 4. Immediate stop guard: if stopped() flips True during generation, nothing persists or publishes
    aborted = {"flag": False}
    monkeypatch.setattr(gtr, "_is_aborted", lambda _rt, _sid: aborted["flag"])

    def _invoke_that_gets_stopped(*args, **kwargs):
        aborted["flag"] = True
        return {"content": "Must never be persisted after owner stop"}

    monkeypatch.setattr(gtr, "invoke_group_member", _invoke_that_gets_stopped)
    before_agent_count = len([m for m in core_groups.list_messages(gid, limit=50) if m.get("sender_kind") == "agent"])
    gen2 = hub.open_generation(sid)
    res_stop = execute_group_turn(rt, sid, "Start something I will cancel", gen2, hub)
    assert res_stop["ok"] is False
    after_stop_agent = [m for m in core_groups.list_messages(gid, limit=50) if m.get("sender_kind") == "agent"]
    assert len(after_stop_agent) == before_agent_count
    assert not any("Must never be persisted" in str(m.get("content") or "") for m in after_stop_agent)

    # 5. Honest persistence failure: broken CoreGroupStore returns False
    broken_core = SimpleNamespace(append_message=Mock(side_effect=RuntimeError("disk full")))
    ok_persist = _persist_attributed_reply(
        rt, broken_core, group_id=gid, session_id=sid, request_id="req_fail",
        member=ares, reply_text="Test", receipt={},
    )
    assert ok_persist is False

    # If the shared write succeeds but the transcript write fails, report failure;
    # the shared row remains, and replaying the SAME payload/key is idempotent.
    broken_transcript = SimpleNamespace(append_message=Mock(side_effect=RuntimeError("disk full")))
    partial_rt = SimpleNamespace(store=broken_transcript)
    assert _persist_attributed_reply(
        partial_rt, core_groups, group_id=gid, session_id=sid, request_id="req_partial",
        member=ares, reply_text="Partial reply", receipt={},
    ) is False
    partial_rows = [m for m in core_groups.list_messages(gid, limit=50)
                    if m.get("idempotency_key") == "reply:req_partial:jaeger"]
    assert len(partial_rows) == 1
    assert _persist_attributed_reply(
        rt, core_groups, group_id=gid, session_id=sid, request_id="req_partial",
        member=ares, reply_text="Partial reply", receipt={},
    ) is True
    assert len([m for m in core_groups.list_messages(gid, limit=50)
                if m.get("idempotency_key") == "reply:req_partial:jaeger"]) == 1

    # Owner prompt history failure must stop generation before any agent runs.
    monkeypatch.setattr(gtr, "resolve_group_members", lambda _rt, _g, _m: ([ares], broken_core))
    invocation = Mock(side_effect=AssertionError("agent must not run"))
    monkeypatch.setattr(gtr, "invoke_group_member", invocation)
    gen3 = hub.open_generation(sid)
    owner_failure = execute_group_turn(rt, sid, "Do not run", gen3, hub)
    assert owner_failure["error"] == "group_history_write_failed"
    invocation.assert_not_called()

    # 6. Group-origin worker handoff mirrors into CoreGroupStore and publishes live to hub
    published: list[tuple[str, str, dict]] = []
    rt_handoff = SimpleNamespace(
        store=store,
        hub=SimpleNamespace(publish=lambda s, ev, payload: published.append((s, ev, payload))),
    )
    dest = store.get_session(sid)
    _deliver_subagent_handoff(
        rt_handoff,
        origin=None,
        origin_session=sid,
        handoff_target=(dest["created_at"], dest["workspace"]),
        handoff_id="hoff_group_001",
        clean_role="worker",
        verdict="complete",
        steps=5,
        task_title="Verify group handoff",
        summary="Worker completed task and returned to originating group.",
        status="completed",
        evidence={"ok_tool_calls": 3},
        aid="sub_worker_001",
        goal_id="goal_test",
    )
    after_msgs = core_groups.list_messages(gid, limit=50)
    assert any("hoff_group_001" in str(m.get("idempotency_key") or "") for m in after_msgs)
    assert any(ev == "text.delta" and s == sid for s, ev, _ in published)
    assert _TRUSTED_SUPERVISED_SESSION.get() is None

"""A stored specialist ID must never turn into a new generic worker by accident."""

from __future__ import annotations

import pytest
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.runtime_modules import assignment_coordinator as assignments
from jaeger_gateway.runtime_modules import board_worker_coordinator as board
from jaeger_gateway.runtime_modules import subagent_loop_builder as workers
from jaeger_gateway.runtime_modules import turn_model_router as model_router
from jaeger_models import ReplayModel


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_EMBODIMENT", "1")
    ui = tmp_path / "ui"
    ui.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    rt = ModularGatewayRuntime(
        state_dir=tmp_path / "state",
        workspace=project,
        static_ui_dir=ui,
        portable_core=True,
    )
    model = ReplayModel([{"content": "Local result."}] * 8)
    monkeypatch.setattr(rt, "_background_model", lambda **_: model)
    try:
        yield rt, model
    finally:
        rt.close()


def editor(rt, enabled=True):
    return rt.bot_roster.upsert(
        bot_id="editor", name="Editor", specialty="Review", enabled=enabled
    )


def enqueue(rt, origin="person"):
    return rt.assignments.enqueue(
        assignee="editor",
        title="Review document",
        brief="Review the outline",
        origin=origin,
    )["assignment"]["assignment_id"]


def _dispatch(rt, origin):
    if origin == "board":
        item, = rt.task_board.add_batch([{"title": "Review outline", "for_bot": "editor"}])
        assert board.run_board_item_worker(rt, item, "editor")
        record, = rt.assignments.list_assignments(board_item_id=item.item_id)
        return record.assignment_id, record.agent_id
    aid = enqueue(rt, origin)
    result = assignments.run_assignment_worker(rt, aid)
    assert result["ok"]
    return aid, result["agent_id"]


@pytest.mark.parametrize("origin", ["person", "check_back", "board"])
@pytest.mark.parametrize("change", ["override", "background", "recreated"])
def test_assignment_cannot_change_specialist_or_provider_during_launch(
    desktop, monkeypatch, origin, change
):
    rt, model = desktop
    editor(rt)
    other = ReplayModel([{"content": "Wrong route."}])
    monkeypatch.setattr(model_router, "build_default_model", lambda **_: other)
    original = rt.subagents._loop_factory

    def launch(*args):
        if change == "background":
            rt.routing.update(background="openai:alternate")
            monkeypatch.setattr(rt, "_background_model", lambda **_: other)
        elif change == "recreated":
            assert rt.bot_roster.remove("editor")
            editor(rt)
        else:
            rt.bot_roster.upsert(
                bot_id="editor", name="Editor", specialty="Review", model_override="openai:alternate"
            )
        return original(*args)

    monkeypatch.setattr(rt.subagents, "_loop_factory", launch)
    aid, agent_id = _dispatch(rt, origin)
    with pytest.raises(ValueError, match="changed"):
        rt.subagents.await_result(agent_id, timeout=5)
    assert not other.calls and not model.calls
    assert rt.assignments.get(aid).status == "failed"
    assert "inherited_route" not in rt._subagent_meta[agent_id]


@pytest.mark.parametrize("origin", ["person", "check_back", "board"])
def test_unchanged_assignment_uses_expected_routing_policy(desktop, monkeypatch, origin):
    rt, model = desktop
    editor(rt)
    policies = []

    def inherited(*, is_autonomous, **_):
        policies.append(is_autonomous)
        return model

    monkeypatch.setattr(rt, "_background_model", inherited)
    _, agent_id = _dispatch(rt, origin)
    assert rt.subagents.await_result(agent_id, timeout=5)["verdict"] == "complete"
    assert policies == [origin != "person"] and len(model.calls) == 1
    assert "inherited_route" not in rt._subagent_meta[agent_id]


@pytest.mark.parametrize("change", ["disabled", "deleted", "reused_name"])
def test_stale_queued_assignment_parked_without_retargeting(desktop, change):
    rt, model = desktop
    editor(rt)
    aid = enqueue(rt)
    if change == "disabled":
        editor(rt, False)
    else:
        assert rt.bot_roster.remove("editor")
        if change == "reused_name":
            rt.bot_roster.upsert(
                bot_id="someone_else", name="Editor", specialty="Translation"
            )
    tick = assignments.check_back_and_assignments_tick(rt, {})
    stale = rt.assignments.get(aid)
    assert stale.status == "paused" and not stale.agent_id
    assert stale.brief == "Review the outline" and "editor" in stale.outcome_detail
    assert not tick["acted"] and not model.calls
    assert not rt.subagents.list_agents(include_completed=True)
    assert rt.store.get_session("sess_bot_editor") is None
    if change == "disabled":
        editor(rt)
        assert rt.assignments.change_pause(aid, pause=False)["ok"]
        started = assignments.run_assignment_worker(rt, aid)
        assert started["ok"]
        rt.subagents.await_result(started["agent_id"], timeout=5)
        assert len(model.calls) == 1


def test_removal_between_enqueue_and_launch_does_not_report_dispatch(
    desktop, monkeypatch
):
    rt, model = desktop
    editor(rt)
    original = rt.assignments.enqueue

    def remove_after_enqueue(**kwargs):
        result = original(**kwargs)
        rt.bot_roster.remove("editor")
        return result

    monkeypatch.setattr(rt.assignments, "enqueue", remove_after_enqueue)
    result = assignments.coordinate_bots(
        rt, bot_ids=["editor"], message="Review.", record_request_in_dm=False
    )
    assert not result["ok"] and result["errors"] and not result["dispatched"]
    assert not model.calls


def test_empty_roster_still_allows_an_on_demand_worker(desktop):
    rt, model = desktop
    result = rt._delegate_task(
        task="Summarize this note", wait=True, read_only=True, timeout_s=5
    )
    assert result["role"] == "worker" and result["content"] == "Local result."
    assert not rt.bot_roster.list_bots() and len(model.calls) == 1


@pytest.mark.parametrize("enabled", [False, None])
def test_group_coordination_skips_stale_specialist_and_dispatches_active_peer(desktop, enabled):
    """Multi-agent group coordination (replacing retired group rooms) must skip disabled or deleted members."""
    rt, model = desktop
    editor(rt)
    rt.bot_roster.upsert(
        bot_id="translator", name="Translator", specialty="Translation"
    )
    if enabled is None:
        assert rt.bot_roster.remove("editor")
    else:
        editor(rt, False)

    # Targeting only the stale/disabled member must refuse cleanly with zero model calls.
    stale_only = assignments.coordinate_bots(
        rt, bot_ids=["editor"], message="Review the draft.", record_request_in_dm=False
    )
    assert not stale_only["ok"] and stale_only["errors"] and not stale_only["dispatched"]
    assert not model.calls

    # Group coordination including both stale and active members dispatches ONLY the active peer.
    mixed = assignments.coordinate_bots(
        rt, bot_ids=["editor", "translator"], message="Review and translate.", record_request_in_dm=False
    )
    assert [row["bot_id"] for row in mixed["dispatched"]] == ["translator"]
    assert len(mixed["errors"]) == 1
    res = rt.subagents.await_result(mixed["dispatched"][0]["agent_id"], timeout=5)
    assert res["verdict"] == "complete"
    assert len(model.calls) == 1


def test_group_coordination_rechecks_specialist_on_follow_up_handoff(desktop):
    """If a specialist is removed between group rounds, follow-up coordination must not dispatch it."""
    rt, model = desktop
    editor(rt)
    rt.bot_roster.upsert(bot_id="custom", name="Custom", specialty="Review")

    round1 = assignments.coordinate_bots(
        rt, bot_ids=["custom"], message="Initial group review.", record_request_in_dm=False
    )
    assert round1["ok"] and [r["bot_id"] for r in round1["dispatched"]] == ["custom"]
    rt.subagents.await_result(round1["dispatched"][0]["agent_id"], timeout=5)

    # Remove editor before round 2 follow-up
    assert rt.bot_roster.remove("editor")
    round2 = assignments.coordinate_bots(
        rt, bot_ids=["editor", "custom"], message="Follow-up check.", record_request_in_dm=False
    )
    assert [r["bot_id"] for r in round2["dispatched"]] == ["custom"]
    assert any("editor" in str(err) for err in round2["errors"])
    rt.subagents.await_result(round2["dispatched"][0]["agent_id"], timeout=5)
    assert len(model.calls) == 2


def test_deleted_before_execution_lease_never_reaches_worker_pool(desktop, monkeypatch):
    rt, model = desktop
    editor(rt)
    aid = enqueue(rt, origin="check_back")
    original = rt.subagents.spawn

    def deleted_before_lease(*args, **kwargs):
        rt.bot_roster.remove("editor")
        return original(*args, **kwargs)

    monkeypatch.setattr(rt.subagents, "spawn", deleted_before_lease)
    result = assignments.run_assignment_worker(rt, aid)
    assert not result["ok"] and result["assignment_id"] == aid
    assert rt.assignments.get(aid).status == "paused"
    assert not model.calls and not rt.subagents.list_agents(include_completed=True)


def test_mixed_explicit_request_only_runs_existing_enabled_specialist(desktop):
    rt, model = desktop
    editor(rt, False)
    rt.bot_roster.upsert(bot_id="custom", name="Custom", specialty="Review")
    result = assignments.coordinate_bots(
        rt, bot_ids=["missing", "editor", "custom"], message="Review the outline."
    )
    assert not result["ok"] and len(result["errors"]) == 2
    assert [row["bot_id"] for row in result["dispatched"]] == ["custom"]
    rt.subagents.await_result(result["dispatched"][0]["agent_id"], timeout=5)
    assert [a.assignee for a in rt.assignments.list_assignments()] == ["custom"]
    assert len(model.calls) == 1


def test_absent_specialist_does_not_consume_parked_question(desktop):
    rt, model = desktop
    editor(rt)
    aid = enqueue(rt)
    rt.assignments.start_execution(aid, agent_id="previous")
    rt.assignments.record_execution_end(
        aid,
        verdict="incomplete",
        content="Need a choice",
        needs_input_question="Which draft?",
    )
    assert rt.assignments.get(aid).status == "needs_input"
    rt.bot_roster.remove("editor")
    result = assignments.coordinate_bots(
        rt, bot_ids=[], answer_assignment_id=aid, message="Draft two."
    )
    assert not result["ok"] and rt.assignments.get(aid).status == "needs_input"
    assert rt.assignments.get(aid).question == "Which draft?" and not model.calls

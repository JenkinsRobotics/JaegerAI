"""Background authority stays subordinate to durable owner controls."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from jaeger_gateway import GatewayStore


def _send(repo, action, **values):
    command = {
        "operation_id": str(uuid4()),
        "action": action,
        "revision": repo.snapshot()["revision"],
    }
    if values:
        command["settings"] = values
    return repo.apply(command)


@pytest.fixture
def owner(tmp_path):
    return SimpleNamespace(
        store=GatewayStore(tmp_path / "state"),
        governor=SimpleNamespace(
            snapshot=Mock(return_value={"idle_life_allowed_now": True})
        ),
        coordinator=SimpleNamespace(
            activity_counts=Mock(return_value={"running": 0, "queued": 0})
        ),
        initiative=SimpleNamespace(
            evaluate_tick=AsyncMock(return_value={"acted": True})
        ),
        authorized_grants=SimpleNamespace(
            get_settings=Mock(return_value=SimpleNamespace(owner_autonomy=True))
        ),
        _list_autonomous_work_items=Mock(
            return_value=[{"goal_id": "1", "title": "Private goal"}]
        ),
    )


@pytest.mark.parametrize(
    "signal",
    ["perception:text:note", "perception:time:review", "perception:web:source"],
)
def test_startup_sleep_and_default_do_not_dispatch(owner, signal):
    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    ctx = {"trigger": signal}
    repo = owner.store.awake
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "asleep"
    _send(repo, "wake")
    assert (
        asyncio.run(companion_tick(owner, {"trigger": "temporal_tick"}))["reason"]
        == "event_only"
    )
    assert not asyncio.run(companion_tick(owner, ctx))["acted"]
    _send(repo, "sleep")
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "asleep"
    owner.initiative.evaluate_tick.assert_not_awaited()
    assert not repo.journal()
    assert "Private goal" not in str(repo.snapshot())


@pytest.mark.parametrize(
    "reason", ["work", "approval", "emergency_stop", "resources", "manual", "disabled"]
)
def test_live_limits_override_configured_autonomy(owner, reason):
    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    repo = owner.store.awake
    _send(repo, "wake")
    _send(
        repo,
        "configure",
        intelligence="balanced",
        idle_activity="goals",
        background_paused=reason == "manual",
        checks_per_hour=0 if reason == "disabled" else 4,
    )
    if reason == "work":
        owner.coordinator.activity_counts.return_value["queued"] = 1
    if reason == "approval":
        owner.store.create_approval(
            session_id=owner.store.create_session(title="check")["session_id"],
            tool_name="test",
            prompt="test",
        )
    if reason == "emergency_stop":
        owner.governor.snapshot.return_value["estop_active"] = True
    if reason == "resources":
        owner.governor.snapshot.return_value["idle_life_allowed_now"] = False
    assert (
        asyncio.run(companion_tick(owner, {"trigger": "temporal_tick"}))["reason"]
        == reason
    )
    owner.initiative.evaluate_tick.assert_not_awaited()


def test_gate_is_durable_and_concurrent(owner, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    repo = owner.store.awake
    _send(repo, "wake")
    _send(
        repo,
        "configure",
        intelligence="continuous",
        idle_activity="goals",
        checks_per_hour=1,
    )
    ctx = {"trigger": "temporal_tick"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: asyncio.run(companion_tick(owner, ctx)), range(4))
        )
    assert sum(bool(r.get("acted")) for r in results) == 1
    owner.initiative.evaluate_tick.assert_awaited_once_with(ctx, goals_only=True)
    owner.store = GatewayStore(tmp_path / "state")
    assert not asyncio.run(companion_tick(owner, ctx))["acted"]
    _send(owner.store.awake, "sleep")
    _send(owner.store.awake, "wake")
    assert not asyncio.run(companion_tick(owner, ctx))["acted"]
    owner.initiative.evaluate_tick.assert_awaited_once()


def test_goals_need_active_owner_grant(owner):
    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    _send(owner.store.awake, "wake")
    _send(
        owner.store.awake,
        "configure",
        intelligence="balanced",
        idle_activity="adaptive",
    )
    owner.authorized_grants.get_settings.return_value.owner_autonomy = False
    assert not asyncio.run(companion_tick(owner, {"trigger": "temporal_tick"}))["acted"]
    owner.initiative.evaluate_tick.assert_not_awaited()


@pytest.mark.parametrize(
    "setting",
    [
        {"checks_per_hour": True},
        {"checks_per_hour": 100},
        {"intelligence": "cloud"},
        {"background_paused": 1},
        {"idle_activity": ["goals"]},
    ],
)
def test_invalid_preferences_do_not_change_the_revision(owner, setting):
    with pytest.raises(ValueError):
        _send(owner.store.awake, "configure", **setting)
    assert owner.store.awake.snapshot()["revision"] == 0


def test_goal_selection_does_not_grant_unrelated_initiative(tmp_path):
    from jaeger_cognition.initiative import InitiativeEngine

    maintenance = Mock(return_value={"acted": True})
    engine = InitiativeEngine(
        tmp_path,
        goal_provider=list,
        agenda_executor=maintenance,
        maintenance_executor=maintenance,
        minecraft_executor=maintenance,
    )
    result = asyncio.run(engine.evaluate_tick({}, force=True, goals_only=True))
    assert result == {"acted": False, "reason": "no_eligible_goal"}
    maintenance.assert_not_called()


def test_personal_checks_yield_to_explicit_jobs_and_stop_after_restart(owner, tmp_path):
    from jaeger_cognition.life_loop import CognitiveLifeLoop
    from jaeger_cognition.world_model import WorldModelStore
    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    async def exercise():
        jobs = Mock(return_value={"acted": True})
        loop = CognitiveLifeLoop(
            world=WorldModelStore(tmp_path), governor=owner.governor
        )
        loop.register_proactive_handler("owner", jobs)
        loop.register_proactive_handler(
            "companion", lambda ctx: companion_tick(owner, ctx)
        )
        loop.start()
        assert loop.running
        try:
            await loop.step_once()
            assert jobs.call_count == 1
            _send(owner.store.awake, "wake")
            _send(
                owner.store.awake,
                "configure",
                intelligence="balanced",
                idle_activity="goals",
            )
            await loop.step_once()
            owner.initiative.evaluate_tick.assert_not_called()
            jobs.return_value = {"acted": False}
            await loop.step_once()
            owner.initiative.evaluate_tick.assert_awaited_once()
            _send(owner.store.awake, "sleep")
            owner.store = GatewayStore(tmp_path / "state")
            assert owner.store.awake.snapshot()["state"] == "asleep"
            await loop.step_once()
            assert jobs.call_count == 4
            owner.initiative.evaluate_tick.assert_awaited_once()
        finally:
            await loop.stop()
        assert not loop.running

    asyncio.run(exercise())


@pytest.mark.parametrize("profile,seconds", [("continuous", 60), ("balanced", 900)])
def test_periodic_checks_and_pause_preserve_lifetime(
    owner, monkeypatch, profile, seconds
):
    import time

    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    repo = owner.store.awake
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    born = _send(repo, "wake")["first_wake"]
    _send(repo, "configure", intelligence=profile, checks_per_hour=4)
    ctx = {"trigger": "temporal_tick"}
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "review_available"
    now += seconds - 1
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "interval"
    now += 1
    _send(repo, "configure", background_paused=True)
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "manual"
    _send(repo, "configure", background_paused=False)
    owner._list_autonomous_work_items.return_value = []
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "nothing_to_review"
    assert len(repo.snapshot()["recent_checks"]) == 2
    assert repo.snapshot()["first_wake"] == born
    assert repo.journal() == []


def test_local_pattern_check_uses_no_inference_or_goal_worker(owner):
    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    repo = owner.store.awake
    _send(repo, "wake")
    _send(repo, "configure", idle_activity="explore")
    owner.cognition_graph = SimpleNamespace(
        synthesize_predictions=Mock(return_value=[])
    )
    ctx = {"trigger": "perception:text:signal"}
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "no_pattern"
    owner.cognition_graph.synthesize_predictions.assert_called_once()
    owner.initiative.evaluate_tick.assert_not_awaited()
    owner.cognition_graph.synthesize_predictions.side_effect = ValueError(
        "private input"
    )
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "error"
    assert "private input" not in str(repo.snapshot())


def test_review_trial_needs_independent_checks_and_rolls_back(
    owner, monkeypatch, tmp_path
):
    import time

    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    repo = owner.store.awake
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    _send(repo, "wake")
    _send(
        repo,
        "configure",
        intelligence="continuous",
        checks_per_hour=12,
        max_review_minutes=2,
    )
    owner._list_autonomous_work_items.return_value = []
    ctx = {"trigger": "temporal_tick"}
    for _ in range(3):
        now += 60
        assert asyncio.run(companion_tick(owner, ctx))["reason"] == "nothing_to_review"
        assert repo.snapshot()["review_timing"]["effective_s"] == 60
    for _ in range(5):
        assert repo.snapshot()["review_timing"]["effective_s"] == 60
    now += 60
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "nothing_to_review"
    current = GatewayStore(tmp_path / "state").awake.snapshot()
    assert current["settings"]["checks_per_hour"] == 12
    assert current["review_timing"]["effective_s"] == 120
    assert current["review_timing"]["saved_checks"] == 1
    now += 60
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "interval"
    now += 60
    owner._list_autonomous_work_items.return_value = [{"goal_id": "1"}]
    assert asyncio.run(companion_tick(owner, ctx))["reason"] == "review_available"
    assert repo.snapshot()["review_timing"]["effective_s"] == 60
    assert repo.snapshot()["review_timing"]["reason"] == "activity"
    _send(repo, "defaults")
    assert repo.snapshot()["review_timing"] is None
    assert not repo.journal()


@pytest.mark.parametrize("reason", ["error", "review_available", "preempted"])
def test_review_does_not_optimize_on_inconclusive_or_interrupted_checks(owner, reason):
    import time

    repo = owner.store.awake
    _send(repo, "wake")
    revision = _send(
        repo,
        "configure",
        intelligence="continuous",
        checks_per_hour=12,
        max_review_minutes=2,
    )["revision"]
    start = time.time() + 1
    for i, outcome in enumerate(["nothing_to_review"] * 3 + [reason]):
        when = start + i * 60
        assert repo.reserve_check(revision, "temporal_tick", when) is None
        repo.finish_check(when, outcome)
    assert repo.snapshot(now=when)["review_timing"]["effective_s"] == 60
    _send(repo, "configure", idle_activity="goals")
    assert repo.snapshot()["review_timing"] is None


@pytest.mark.parametrize("interrupt", ["pause", "job", "revoke", "sleep", "resources"])
def test_personal_dispatch_is_preempted_when_eligibility_changes_during_discovery(
    owner, monkeypatch, interrupt
):
    from jaeger_gateway.runtime_modules import companion_activity

    repo = owner.store.awake
    _send(repo, "wake")
    _send(repo, "configure", intelligence="continuous", idle_activity="configured")

    def interrupt_discovery(*_):
        if interrupt == "pause":
            _send(repo, "configure", background_paused=True)
        elif interrupt == "job":
            owner.coordinator.activity_counts.return_value["running"] = 1
        elif interrupt == "revoke":
            owner.authorized_grants.get_settings.return_value.owner_autonomy = False
        elif interrupt == "resources":
            owner.governor.snapshot.return_value["idle_life_allowed_now"] = False
        else:
            _send(repo, "sleep")

    synthesis = Mock()
    monkeypatch.setattr(companion_activity, "discover_work_plans", interrupt_discovery)
    monkeypatch.setattr(companion_activity, "predictive_synthesis_tick", synthesis)
    result = asyncio.run(
        companion_activity.companion_tick(owner, {"trigger": "temporal_tick"})
    )
    assert result == {"acted": False, "reason": "preempted"}
    assert repo.snapshot()["recent_checks"][0]["decision"] == "preempted"
    synthesis.assert_not_called()
    owner.initiative.evaluate_tick.assert_not_awaited()


def test_companion_recovers_from_busy_store_without_spinning_or_spending_an_extra_check(
    owner, tmp_path, monkeypatch
):
    import sqlite3

    from jaeger_cognition.life_loop import CognitiveLifeLoop
    from jaeger_cognition.world_model import WorldModelStore
    from jaeger_gateway.runtime_modules.companion_activity import companion_tick

    repo = owner.store.awake
    _send(repo, "wake")
    _send(repo, "configure", intelligence="continuous")
    get = repo.snapshot
    reads = 0

    def transient():
        nonlocal reads
        reads += 1
        if reads == 1:
            raise sqlite3.OperationalError("busy")
        return get()

    monkeypatch.setattr(repo, "snapshot", transient)

    async def exercise():
        completed = asyncio.Event()
        loop = CognitiveLifeLoop(
            world=WorldModelStore(tmp_path),
            governor=owner.governor,
            tick_interval_s=0.05,
        )

        async def check(ctx):
            result = await companion_tick(owner, ctx)
            if result["reason"] == "review_available":
                completed.set()
            return result

        loop.register_proactive_handler("companion", check)
        loop.start(only_handler="companion")
        try:
            await asyncio.wait_for(completed.wait(), timeout=2)
            assert loop.running
            assert len(get()["recent_checks"]) == 1
            assert reads < 10
        finally:
            await loop.stop()

    asyncio.run(exercise())

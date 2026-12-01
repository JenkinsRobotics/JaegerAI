"""Unit tests for jaeger-cognition: persistent world model, temporal awareness & 24/7 life loop."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_cognition import CognitiveLifeLoop, WorldModelStore
from jaeger_orchestration import ResourceGovernor


@pytest.mark.asyncio
async def test_cognitive_life_loop_runs_independently_of_chat_and_respects_priority(tmp_path: Path) -> None:
    world = WorldModelStore(tmp_path)
    gov = ResourceGovernor(memory_cap_gb=24.0, idle_cooldown_s=0.0)
    transitions: list[dict] = []
    mind = CognitiveLifeLoop(world=world, governor=gov, tick_interval_s=0.05, on_state_change=transitions.append)

    mc_steps: list[int] = []
    mind.register_idle_life_handler(
        "minecraft",
        lambda ctx: (mc_steps.append(ctx["tick"]), {"acted": True, "focus": "Mining iron in Minecraft", "emotion": "happy"})[1],
    )

    # 1. Perception ingestion updates evolving world model
    ev = mind.ingest_perception(modality="vision", kind="owner_present", payload={"room": "studio"}, salience=0.9)
    assert ev.modality == "vision"
    assert world.get("perception", "last_vision")["room"] == "studio"

    # 2. Idle tick runs Tier 3 Idle Life (Minecraft) without any chat prompt!
    st1 = await mind.step_once(trigger="temporal_tick")
    assert st1.mode == "idle_life"
    assert st1.emotion == "happy"
    assert len(mc_steps) == 1
    assert world.get("temporal", "clock")["tick"] == 1

    # 3. Owner Work arrives -> CognitiveLoop immediately yields to serving_owner and skips Minecraft!
    gov.begin_owner_work("youtube_script")
    st2 = await mind.step_once(trigger="owner_active")
    assert st2.mode == "serving_owner"
    assert st2.emotion == "focused"
    assert len(mc_steps) == 1  # Minecraft did NOT run while owner was active
    gov.end_owner_work()

    # 4. E-Stop latches -> CognitiveLoop halts immediately
    gov.trigger_estop("safety_test")
    st3 = await mind.step_once(trigger="estop")
    assert st3.mode == "estop"
    assert st3.emotion == "concerned"
    assert len(transitions) == 3

    # 5. World model persists cleanly across restart
    world2 = WorldModelStore(tmp_path)
    assert world2.get("system", "cognitive_state")["mode"] == "estop"
    assert len(world2.recent_perceptions(limit=10)) == 1


@pytest.mark.asyncio
async def test_cognitive_life_loop_fires_scheduled_cron_jobs_but_never_under_estop_or_owner(tmp_path: Path) -> None:
    world = WorldModelStore(tmp_path)
    gov = ResourceGovernor(memory_cap_gb=24.0, idle_cooldown_s=0.0)
    mind = CognitiveLifeLoop(world=world, governor=gov, tick_interval_s=0.05)

    runs: list[str] = []
    mind.schedule("heartbeat", 0.01, lambda: runs.append("beat"))

    # 1. Cron job fires on a normal tick without any chat prompt.
    st1 = await mind.step_once(trigger="temporal_tick")
    assert runs == ["beat"]
    assert st1.last_action == "cron:heartbeat"
    assert world.get("system", "cron_run:heartbeat")["tick"] == 1

    # 2. E-Stop latched -> cron does NOT fire.
    gov.trigger_estop("safety_test")
    st2 = await mind.step_once(trigger="estop")
    assert st2.mode == "estop"
    assert runs == ["beat"]

    # 3. Owner work active -> cron does NOT fire (owner-first priority).
    gov.release_estop()
    gov.begin_owner_work("owner_task")
    st3 = await mind.step_once(trigger="owner_active")
    assert st3.mode == "serving_owner"
    assert runs == ["beat"]
    gov.end_owner_work()

    # 4. After owner work ends and the 10ms interval elapses, cron fires again on the next tick.
    import asyncio
    await asyncio.sleep(0.015)
    st4 = await mind.step_once(trigger="temporal_tick")
    assert runs == ["beat", "beat"]
    assert st4.last_action == "cron:heartbeat"


@pytest.mark.asyncio
async def test_sync_proactive_and_initiative_handlers_do_not_block_event_loop(tmp_path: Path) -> None:
    import asyncio
    import time
    from jaeger_cognition import InitiativeEngine

    def slow_sync_executor(_payload: dict) -> dict:
        time.sleep(0.18)
        return {"acted": True, "summary": "done off-loop"}

    engine = InitiativeEngine(
        tmp_path / "init.sqlite3",
        goal_provider=lambda: [{"goal_id": "g1", "title": "Test", "priority": 1}],
        goal_executor=slow_sync_executor,
    )

    ticks = 0

    async def heartbeat() -> None:
        nonlocal ticks
        for _ in range(5):
            await asyncio.sleep(0.02)
            ticks += 1

    res, _ = await asyncio.gather(engine.evaluate_tick({}, force=True), heartbeat())
    assert res["acted"] is True
    assert ticks == 5


@pytest.mark.asyncio
async def test_goal_dossier_persistence_and_fair_share_rotation(tmp_path: Path) -> None:
    from jaeger_cognition import GoalDossierStore, InitiativeEngine

    # 1. Persistent Goal Dossier extracts FACT / FAILED / ARTIFACT / NEXT cleanly
    store = GoalDossierStore(tmp_path)
    d1 = store.record_run(
        "goal_video",
        title="Build Aether-Video",
        domain="youtube",
        summary=(
            "Completed workflow test.\n"
            "FACT: GTX 1080 Ti 11GB with ComfyUI 0.46.0 live\n"
            "FAILED: LoadWanVideoT5TextEncoder rejects scaled_fp8\n"
            "ARTIFACT: D:/aether-video/out/shot01.mp4\n"
            "NEXT: Switch node 2 to LoadWanVideoClipTextEncoder and submit render\n"
        ),
    )
    assert len(d1.verified_facts) == 1
    assert len(d1.failed_approaches) == 1
    assert "LoadWanVideoClipTextEncoder" in d1.next_action
    block = store.render_prompt_block("goal_video")
    assert "DO NOT re-check Verified Facts" in block
    assert "EXACT NEXT ACTION" in block

    # 2. Fair-share rotation: one P1 goal never starves other active goals past 2 consecutive ticks
    ran: list[str] = []
    goals = [
        {"goal_id": "g_p1", "title": "P1 Video Pipeline", "priority": 1, "checkpoint": {"last_auto_at": 100.0}},
        {"goal_id": "g_p2", "title": "P2 LTX-2.5 Mac Studio", "priority": 2, "checkpoint": {"last_auto_at": 50.0}},
    ]

    def exec_goal(payload: dict) -> dict:
        g = payload["goal"]
        ran.append(g["goal_id"])
        g["checkpoint"]["last_auto_at"] = 100.0 + len(ran)
        return {"acted": True, "summary": f"step {len(ran)}"}

    engine = InitiativeEngine(
        tmp_path / "init_fair.sqlite3",
        goal_provider=lambda: goals,
        goal_executor=exec_goal,
    )
    for _ in range(3):
        r = await engine.evaluate_tick({}, force=True)
        assert r["acted"] is True
    assert ran == ["g_p1", "g_p1", "g_p2"]

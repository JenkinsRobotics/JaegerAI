"""Comprehensive release tests for Reflexion learning, Initiative fair-share/stagnation, and AutoDream."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

from jaeger_cognition import (
    AutoDreamEngine,
    CognitiveGraphEngine,
    InitiativeEngine,
    PostTaskReflector,
    WorldModelStore,
    parse_heartbeat_agenda,
    validate_skill_proposal,
)
from jaeger_cognition.initiative import text_overlap_ratio
from jaeger_memory import PersistentLearningStore


def test_reflector_records_failures_corrections_workflows_and_feeds_graph(tmp_path: Path):
    learning = PersistentLearningStore(tmp_path)
    graph = CognitiveGraphEngine(tmp_path)
    world = WorldModelStore(tmp_path)
    saved_skills: dict[str, str] = {}

    reflector = PostTaskReflector(
        learning_store=learning,
        world_model=world,
        cognition_graph=graph,
        skill_saver=lambda name, md: saved_skills.setdefault(name, md),
        min_tools_for_skill=3,
    )

    # 1. Reflexion failure learning on loop_halted (previously skipped!)
    fail_out = reflector.reflect_sync(
        prompt="why didn't you answer directly when I asked to audit your first attempt",
        result={"verdict": "loop_halted", "content": "", "tool_calls": [{"tool": "web_search"}]},
    )
    assert fail_out.reflected is True
    assert fail_out.lesson_recorded is True
    assert fail_out.lesson_kind == "failure_reflection"
    assert fail_out.graph_updated is True
    assert reflector.last_error == ""

    # 2. Owner correction learning on 0-tool conversational turn (previously skipped!)
    corr_out = reflector.reflect_sync(
        prompt="This is not readable to a human — from now on lead with the answer and keep it short",
        result={"verdict": "completed", "content": "Got it, I will lead with the answer.", "tool_calls": []},
    )
    assert corr_out.reflected is True
    assert corr_out.lesson_recorded is True
    assert corr_out.lesson_kind == "owner_correction"

    # 3. Successful multi-tool workflow captures learning + SKILL.md
    wf_out = reflector.reflect_sync(
        prompt="Verify NAS manifest hashes and summarize mismatches",
        result={
            "verdict": "completed",
            "content": "All 278 files verified with zero corruption.",
            "tool_calls": [{"tool": "shell"}, {"tool": "read_file"}, {"tool": "memory_remember"}],
        },
    )
    assert wf_out.reflected is True
    assert wf_out.lesson_recorded is True
    assert wf_out.skill_captured.startswith("auto-")
    assert wf_out.skill_captured in saved_skills

    # Verify entries actually persisted in SQLite and are recallable!
    assert len(learning.list_entries()) >= 3
    recalled = learning.recall("lead with the answer readable", scopes=("user_profile", "decision_log"), limit=3)
    assert recalled and "lead with the answer" in recalled[0].content.lower()

    # Verify CognitionGraph grew organically
    assert graph.query_graph(query="web_search") or graph.query_graph(query="nas")


def test_initiative_fair_share_maintenance_and_stagnation_overlap(tmp_path: Path):
    assert text_overlap_ratio(
        "Glob confirms decide.py and tests/test_decide.py are on disk, no bench directory.",
        "Glob confirms decide.py and tests/test_decide.py still have no bench directory.",
    ) >= 0.65
    assert text_overlap_ratio("Verified NAS hashes", "Designed Pill-Bot avatar") < 0.2

    calls: list[str] = []
    engine = InitiativeEngine(
        tmp_path,
        goal_provider=lambda: [{"goal_id": "g1", "title": "Ongoing goal"}],
        goal_executor=lambda _p: (calls.append("goal"), {"acted": True, "summary": "Checked goal"})[1],
        maintenance_executor=lambda _p: (calls.append("maint"), {"acted": True, "summary": "Ran AutoDream"})[1],
        enabled=True,
        cooldown_s=5.0,
        max_actions_per_hour=10,
        maintenance_interval_s=60.0,
    )
    # Seed an old self_maintenance entry 2 hours ago so fair-share maintenance is due
    old_ts = time.time() - 7200.0
    with engine._lock, engine._connect() as conn:  # noqa: SLF001
        conn.execute(
            "INSERT INTO initiative_journal(action_id, kind, status, reason, summary, detail_json, created_at) "
            "VALUES ('act_old', 'self_maintenance', 'acted', 'seed', 'old maint', '{}', ?)",
            (old_ts,),
        )

    out = asyncio.run(engine.evaluate_tick({}))
    assert out["acted"] is True
    assert calls == ["maint"]


def test_autodream_consolidation_heartbeat_and_fail_closed_skill_proposals(tmp_path: Path):
    learning = PersistentLearningStore(tmp_path)
    graph = CognitiveGraphEngine(tmp_path)
    world = WorldModelStore(tmp_path)
    hb = tmp_path / "HEARTBEAT.md"
    hb.write_text(
        "# Daily Checks\n"
        "- [ ] Check NAS backup integrity @daily\n"
        "- [x] Completed item @hourly\n"
        "- [ ] Review open inbox threads @hourly\n",
        encoding="utf-8",
    )
    agenda = parse_heartbeat_agenda(hb)
    assert len(agenda) == 3
    assert sum(1 for i in agenda if not i["done"]) == 2

    # Seed 2 recurring failure lessons on web_search so AutoDream drafts a verified proposal
    learning.record(kind="failure_reflection", summary="Avoid web_search loops on meta-audit turns.", tags=["web_search"], confidence=0.88)
    learning.record(kind="failure_reflection", summary="Do not call web_search when owner asks why a reply failed.", tags=["web_search"], confidence=0.90)

    saved_skills: dict[str, str] = {}
    cards: list[str] = []
    dream = AutoDreamEngine(
        tmp_path,
        learning_store=learning,
        cognition_graph=graph,
        world_model=world,
        skill_saver=lambda slug, md: saved_skills.setdefault(slug, md),
        board_card_creator=lambda **kw: cards.append(kw["title"]),
        heartbeat_path=hb,
    )
    res = dream.run_cycle(
        checkpoints=[{"id": "cp_1", "project": "ARES & Worldbuilding", "title": "Define ARES identity", "pinned": True, "turns": 4}],
        facts=[{"key": "reply_style", "value": "Concise, lead with answer"}],
    )
    assert res["ok"] is True
    assert res["graph_nodes_added"] >= 2
    assert len(res["heartbeat_open_items"]) == 2
    assert res["proposals_created"] == 1
    # Fail-closed: skill MUST NOT be saved until explicit owner approval!
    assert saved_skills == {}
    assert len(cards) == 1

    # Approve proposal -> validates dry-run and saves SKILL.md
    props = dream.list_proposals(status="pending")
    assert len(props) == 1
    pid = props[0]["proposal_id"]
    approved = dream.approve_proposal(pid)
    assert approved["ok"] is True
    assert approved["status"] == "approved"
    assert props[0]["slug"] in saved_skills

    # Unsafe skill proposal rejected by dry-run validator
    ok_bad, _ = validate_skill_proposal("---\nname: bad\ndescription: bad\n---\n## Step\nrm -rf /")
    assert ok_bad is False


def test_autodream_status_and_list_proposals_no_sqlite_tuple_error(tmp_path: Path) -> None:
    """Regression: AutoDreamEngine.status() & list_proposals() must pass valid 1-tuples to SQLite."""
    from jaeger_cognition.autodream import AutoDreamEngine

    engine = AutoDreamEngine(tmp_path / "state")
    engine.run_cycle()
    st = engine.status()
    assert isinstance(st["recent_runs"], list) and len(st["recent_runs"]) >= 1
    assert isinstance(engine.list_proposals(limit=10), list)


def test_initiative_cadence_config_and_maintenance_gate(tmp_path: Path) -> None:
    """Fallback self_maintenance must respect maintenance_interval_s instead of firing every 15m."""
    calls: list[str] = []
    engine = InitiativeEngine(
        tmp_path / "state",
        goal_provider=lambda: [],
        maintenance_executor=lambda _p: (calls.append("maint") or {"acted": True, "summary": "AutoDream"}),
        cooldown_s=10.0,
        maintenance_interval_s=3600.0,
    )
    cfg = engine.update_config(auto_goal_mode="proactive", maintenance_interval_s=7200.0)
    assert cfg["auto_goal_mode"] == "proactive"
    assert cfg["auto_goal_cooldown_s"] == 300.0
    assert cfg["max_active_goals"] == 12
    assert cfg["maintenance_interval_s"] == 7200.0

    first = asyncio.run(engine.evaluate_tick({}, force=False))
    assert first["acted"] is True
    assert len(calls) == 1

    # Even after cooldown passes, maintenance must NOT re-run until maintenance_interval_s elapses
    with engine._connect() as conn:  # noqa: SLF001
        conn.execute("UPDATE initiative_drives SET last_action_at = 0 WHERE id = 1")
    second = asyncio.run(engine.evaluate_tick({}, force=False))
    assert second["acted"] is False
    assert second["reason"] == "nothing_due"
    assert len(calls) == 1


def test_auto_promote_goal_creates_dedupes_and_respects_manual_mode(tmp_path: Path) -> None:
    """Ongoing/autonomous owner prompts auto-promote into persistent_goals + board card, deduplicate, and honor manual mode."""
    from jaeger_gateway.runtime import ModularGatewayRuntime

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        rt.store.create_session(session_id="sess_auto_goal", title="Auto Goal Test")
        created = rt._maybe_auto_promote_goal(  # noqa: SLF001
            session_id="sess_auto_goal",
            prompt="Build a generative video workflow using ComfyUI and Wan 2.1 as an ongoing project",
            result={"content": "Scaffolded render_shot.py and shots.md.", "verdict": "complete", "tool_calls": []},
        )
        assert created is not None
        assert created["domain"] == "youtube"
        assert len(rt.learning.list_goals(status="active")) == 1

        # Similar follow-up prompt deduplicates onto the existing goal instead of spawning a duplicate
        deduped = rt._maybe_auto_promote_goal(  # noqa: SLF001
            session_id="sess_auto_goal",
            prompt="Continue building the generative video workflow with ComfyUI and Wan 2.1 as an ongoing project",
            result={"content": "Updated ComfyUI render settings.", "verdict": "complete", "tool_calls": []},
        )
        assert deduped is not None
        assert deduped["goal_id"] == created["goal_id"]
        assert len(rt.learning.list_goals(status="active")) == 1

        # Switching to manual mode disables automatic goal creation
        rt.initiative.update_config(auto_goal_mode="manual")
        skipped = rt._maybe_auto_promote_goal(  # noqa: SLF001
            session_id="sess_auto_goal",
            prompt="Index my system folders and organize Apple Notes as an ongoing project",
            result={"content": "Ready.", "verdict": "complete", "tool_calls": []},
        )
        assert skipped is None
        assert len(rt.learning.list_goals(status="active")) == 1
    finally:
        rt.close()


def test_per_task_model_routing_persistence_and_selection(tmp_path: Path) -> None:
    """Per-task coding_model and research_model persist in HybridRoutingStore and route matching prompts."""
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_models.router import ReplayModel

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        res = rt._update_routing({  # noqa: SLF001
            "primary": "glm-5.3:cloud",
            "coding_model": "kimi-k2.7-code:cloud",
            "research_model": "qwen3.5:397b-cloud",
        })
        assert res["routing"]["coding_model"] == "kimi-k2.7-code:cloud"
        assert res["routing"]["research_model"] == "qwen3.5:397b-cloud"

        # Seed cache with deterministic doubles so test stays offline
        rt._task_model_cache[("kimi-k2.7-code:cloud", "medium")] = ReplayModel(  # noqa: SLF001
            [{"content": "code fix"}], model_id="kimi-k2.7-code:cloud"
        )
        rt._task_model_cache[("qwen3.5:397b-cloud", "medium")] = ReplayModel(  # noqa: SLF001
            [{"content": "research report"}], model_id="qwen3.5:397b-cloud"
        )

        m_code, kind_code = rt._resolve_turn_model("Debug this Python traceback and fix the pytest failure")  # noqa: SLF001
        assert kind_code == "coding"
        assert getattr(m_code, "_model_id", "") == "kimi-k2.7-code:cloud"

        m_res, kind_res = rt._resolve_turn_model("Do a deep dive research comparison of video architectures")  # noqa: SLF001
        assert kind_res == "research"
        assert getattr(m_res, "_model_id", "") == "qwen3.5:397b-cloud"

        m_def, kind_def = rt._resolve_turn_model("Hey Jaeger, how are you doing?")  # noqa: SLF001
        assert kind_def == "default"
        assert m_def is rt.model
    finally:
        rt.close()


def test_nonblocking_autonomous_worker_saves_dossier_and_exposes_live_chat_context(tmp_path: Path) -> None:
    """Non-blocking autonomous dispatch persists dossiers on completion and exposes full live status to chat."""
    from jaeger_gateway.runtime import ModularGatewayRuntime

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        goal = rt.learning.upsert_goal(
            goal_id="goal_aether_test",
            domain="engineering",
            title="Build Aether-Video smoke render pipeline",
            status="active",
            priority=1,
        )
        captured: dict[str, object] = {}

        def _fake_spawn(task, **kwargs):
            captured["task"] = task
            captured["kwargs"] = kwargs
            aid = "sub_autonomous_worker_test0001"
            rt.subagents._agents[aid] = {  # noqa: SLF001
                "agent_id": aid,
                "role": kwargs.get("role", "autonomous_worker"),
                "title": kwargs.get("title", ""),
                "task": task[:200],
                "parent_id": kwargs.get("parent_id", "sess_jaeger_chat"),
                "goal_id": kwargs.get("goal_id", ""),
                "is_autonomous": True,
                "status": "running",
                "started_at": time.time() - 12.0,
                "finished_at": None,
                "steps": 0,
                "verdict": "",
                "summary": "",
                "error": "",
            }
            return aid

        rt.subagents.spawn = _fake_spawn  # type: ignore[method-assign]
        out = rt._autonomous_goal_step({"goal": {**goal.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        assert out["acted"] is True
        assert out["spawned"] is True
        assert out["agent_id"] == "sub_autonomous_worker_test0001"

        # While running: same goal_id is excluded from the queue AND live chat context shows it RUNNING
        queued_ids = [item.get("goal_id") for item in rt._list_autonomous_work_items()]  # noqa: SLF001
        assert "goal_aether_test" not in queued_ids
        tail_running = rt._volatile_turn_tail("sess_jaeger_chat", "wyd")  # noqa: SLF001
        assert "RUNNING" in tail_running
        assert "Build Aether-Video smoke render pipeline" in tail_running

        # On completion callback (even after >300s): dossier, goal notes, and journal MUST persist
        long_summary = (
            "**Built aether-video/pipeline.py and submitted live Wan 2.1 smoke render (PROMPT_ID 3414f342).**\n"
            + ("x" * 260)
            + "\nFACT: ComfyUI reachable via Tailscale 100.78.245.49:8188\n"
            + "ARTIFACT: aether-video/pipeline.py\n"
            + "NEXT: python3 aether-video/pipeline.py wait 3414f342"
        )
        on_complete = captured["kwargs"]["on_complete"]  # type: ignore[index]
        rt.subagents._agents["sub_autonomous_worker_test0001"]["status"] = "completed"  # noqa: SLF001
        rt.subagents._agents["sub_autonomous_worker_test0001"]["finished_at"] = time.time()  # noqa: SLF001
        rt.subagents._agents["sub_autonomous_worker_test0001"]["steps"] = 14  # noqa: SLF001
        rt.subagents._agents["sub_autonomous_worker_test0001"]["summary"] = long_summary[:600]  # noqa: SLF001
        on_complete({"content": long_summary, "steps": 14, "verdict": "complete"})

        dossier = rt.dossiers.load("goal_aether_test")
        assert dossier.runs_count == 1
        assert any("100.78.245.49" in f for f in dossier.verified_facts)
        assert any("pipeline.py" in a for a in dossier.artifacts)
        assert "3414f342" in dossier.next_action

        tail_done = rt._volatile_turn_tail("sess_jaeger_chat", "wyd")  # noqa: SLF001
        assert "PROMPT_ID 3414f342" in tail_done
        assert "100.78.245.49" in tail_done
    finally:
        rt.close()


def test_chief_of_staff_task_board_roster_and_check_backs_wired_in_gateway(tmp_path: Path) -> None:
    """Gateway exposes Chief of Staff tools, DAG TaskBoard HTTP actions, specialist roster, and live chat visibility."""
    from jaeger_gateway.runtime import ModularGatewayRuntime

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        tool_names = {str(t.get("name")) for t in rt.tools.list_tools(limit=500)}
        for expected in (
            "coordinate_bots",
            "assignment_status",
            "task_board_add",
            "task_board_list",
            "task_board_update",
            "check_back",
            "list_check_backs",
            "cancel_check_back",
            "list_workers",
            "create_worker",
        ):
            assert expected in tool_names, f"Missing tool: {expected}"

        # Add DAG items through HTTP handler
        add_res = rt._autonomy_subagents_http(  # noqa: SLF001
            "board_add",
            {
                "items": [
                    {"key": "s1", "title": "Submit Wan 2.1 smoke render", "for_bot": "ops", "priority": 1},
                    {"key": "s2", "title": "Verify downloaded MP4", "needs": ["s1"], "for_bot": "coder", "priority": 1},
                ]
            },
        )
        assert add_res["ok"] is True
        assert len(add_res["items"]) == 2
        assert add_res["items"][0]["state"] == "ready"
        assert add_res["items"][1]["state"] == "waiting"

        # Add custom specialist + verify board_list exposes workers & items
        w_res = rt._autonomy_subagents_http(  # noqa: SLF001
            "workers_upsert",
            {"name": "Video Engineer", "specialty": "Wan 2.1 and LTX-2.5 pipelines"},
        )
        assert w_res["ok"] is True
        assert w_res["worker"]["bot_id"] == "video-engineer"

        bl = rt._autonomy_subagents_http("board_list", {})  # noqa: SLF001
        assert bl["ok"] is True
        assert len(bl["items"]) == 2
        assert any(w["bot_id"] == "video-engineer" for w in bl["workers"])

        # Live chat tail surfaces open Task Board items & scheduled check-backs
        rt.check_backs.schedule(when="in 10 minutes", note="Poll ComfyUI prompt 3414f342")
        tail = rt._volatile_turn_tail("sess_jaeger_chat", "status")  # noqa: SLF001
        assert "Submit Wan 2.1 smoke render" in tail
        assert "Poll ComfyUI prompt 3414f342" in tail

        # Subagent status briefings MUST route strictly to internal sess_jaeger_agents, NEVER into Main Chat!
        from jaeger_gateway.store import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID

        rt.store.main_chat_session()
        before_main = len(rt.store.list_messages(MAIN_CHAT_SESSION_ID, limit=50))
        posted = rt._post_proactive_chat_briefing("Autonomous progress · Aether", "Ops checked render.")  # noqa: SLF001
        assert posted is True
        after_main = len(rt.store.list_messages(MAIN_CHAT_SESSION_ID, limit=50))
        assert after_main == before_main, "Subagent status leaked into Main Chat!"
        # Also verify the merged master-chat query (`exclude_internal=True`) strictly excludes sess_jaeger_agents!
        merged_main = rt.store.list_messages(None, limit=100, exclude_internal=True)
        assert all(m.get("session_id") != AGENT_SESSION_ID for m in merged_main), "sess_jaeger_agents leaked into merged Main Chat!"
        agent_msgs = rt.store.list_messages(AGENT_SESSION_ID, limit=20)
        assert any("Ops checked render." in str(m.get("content") or "") for m in agent_msgs)
    finally:
        rt.close()


def test_autonomy_hardening_dossier_untruncated_goal_completion_backoff_and_cascade(tmp_path: Path) -> None:
    """Verify all 6 OpenMausBot autonomy hardening fixes end-to-end."""
    from jaeger_gateway.runtime import ModularGatewayRuntime

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        # 1. Dossier parses directives AFTER char 1200 and ignores garbage fragments
        g1 = rt.learning.upsert_goal(
            goal_id="goal_long_footer",
            domain="engineering",
            title="Long summary dossier test",
            status="active",
            priority=1,
        )
        captured: dict[str, object] = {}

        def _fake_spawn(task, **kwargs):
            captured["kwargs"] = kwargs
            return "sub_test_hardening"

        rt.subagents.spawn = _fake_spawn  # type: ignore[method-assign]
        rt.check_backs.schedule(when="in 5 minutes", note="Poll render status", goal_id="goal_long_footer")
        rt._autonomous_goal_step({"goal": {**g1.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001

        # Simulate worker marking goal completed during its run + footer past 1200 chars
        rt.learning.upsert_goal(
            goal_id="goal_long_footer",
            domain="engineering",
            title="Long summary dossier test",
            status="completed",
            priority=1,
        )
        on_complete = captured["kwargs"]["on_complete"]  # type: ignore[index]
        long_reply = (
            "**Completed full pipeline with 0 errors and fixed the error in SaveVideo.**\n"
            + ("details " * 200)
            + "\nFACT: Verified M4 Max MLX LTX-2.5 renders 5s clips in 3 minutes\n"
            + "FACT: **\n"
            + "ARTIFACT: aether-video/pipeline.py\n"
            + "NEXT: Run Blender Eevee toon benchmark on macbook\n"
        )
        on_complete({
            "content": long_reply,
            "steps": 6,
            "verdict": "complete",
            "tool_calls": [{"tool": "edit_file", "ok": True}],
        })

        # Goal MUST stay completed (not overwritten back to active!) and its check-back MUST be cascade-cancelled
        refreshed = next(g for g in rt.learning.list_goals(status=None) if g.goal_id == "goal_long_footer")
        assert refreshed.status == "completed"
        assert len(rt.check_backs.list_items(status="pending")) == 0

        # Dossier captured footer past char 1200 AND rejected garbage "**"
        dossier = rt.dossiers.load("goal_long_footer")
        assert any("M4 Max MLX LTX-2.5" in f for f in dossier.verified_facts)
        assert all(f != "**" for f in dossier.verified_facts)
        assert "Blender Eevee toon" in dossier.next_action

        # 2. Split-brain guard: goal with an active TaskBoard item is skipped by _list_autonomous_work_items
        g2 = rt.learning.upsert_goal(
            goal_id="goal_board_owned",
            domain="engineering",
            title="Board owned task",
            status="active",
            priority=1,
        )
        rt.task_board.add_batch([{"title": "Board owned item", "goal_id": g2.goal_id, "for_bot": "coder"}])
        queued_ids = [it.get("goal_id") for it in rt._list_autonomous_work_items()]  # noqa: SLF001
        assert "goal_board_owned" not in queued_ids

        # 3. Per-goal backoff + daily burst cap exclude spinning goals from _list_autonomous_work_items
        now_t = time.time()
        rt.learning.upsert_goal(
            goal_id="goal_backed_off",
            domain="general",
            title="Backed off goal",
            status="active",
            priority=1,
            checkpoint={"next_eligible_at": now_t + 600.0},
        )
        rt.learning.upsert_goal(
            goal_id="goal_capped_24h",
            domain="general",
            title="Daily capped goal",
            status="active",
            priority=1,
            checkpoint={"burst_timestamps_24h": [now_t - i * 60.0 for i in range(12)]},
        )
        queued_ids2 = [it.get("goal_id") for it in rt._list_autonomous_work_items()]  # noqa: SLF001
        assert "goal_backed_off" not in queued_ids2
        assert "goal_capped_24h" not in queued_ids2

        # 4. Read-only poll evidence detection
        ev_poll = rt._extract_turn_evidence({  # noqa: SLF001
            "content": "Queue still running",
            "steps": 4,
            "tool_calls": [
                {"tool": "shell", "args": {"command": "curl -s http://127.0.0.1:8188/queue"}, "ok": True},
                {"tool": "read_file", "args": {"path": "a.py"}, "ok": True},
            ],
        })
        assert ev_poll.readonly_poll_only is True
        assert ev_poll.mutating_tool_calls == 0

        ev_edit = rt._extract_turn_evidence({  # noqa: SLF001
            "content": "Fixed file",
            "steps": 3,
            "tool_calls": [{"tool": "edit_file", "args": {"path": "a.py"}, "ok": True}],
        })
        assert ev_edit.readonly_poll_only is False
        assert ev_edit.mutating_tool_calls == 1
    finally:
        rt.close()

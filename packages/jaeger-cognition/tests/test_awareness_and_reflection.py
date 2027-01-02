"""Tests for Live Self-Awareness Snapshot & Automatic Post-Task Reflection."""

from __future__ import annotations

from pathlib import Path

from jaeger_cognition import PostTaskReflector, WorldModelStore


def test_world_model_build_awareness_brief(tmp_path: Path) -> None:
    wm = WorldModelStore(tmp_path)
    wm.record_perception(
        modality="minecraft",
        kind="chat",
        payload={"summary": "[MC Chat] DemoOwner: Follow me to the cave!"},
        salience=0.9,
    )
    brief = wm.build_awareness_brief(
        governor={"host_available_gb": 18.4, "estop_active": False, "idle_life_status": "active"},
        droid={"awake": True, "pose": {"tracking": True}, "reflex": {"auto_park_enabled": True, "idle_park_s": 600}},
        minecraft={
            "state": {
                "connected": True,
                "position": {"x": 12, "y": 64, "z": -5},
                "biome": "plains",
                "health": 20.0,
                "food": 18.0,
                "nearby_players": [{"username": "DemoOwner"}],
                "modes": {"follow_player": {"enabled": True, "target": "DemoOwner"}},
            }
        },
        goals=[{"domain": "youtube", "title": "Film Episode 02 Co-Op"}],
        recent_actions=[{"kind": "minecraft", "summary": "Explored plains"}],
        pending_approvals=1,
        active_subagents=2,
    )
    assert "[Live Self-Awareness Snapshot]" in brief
    assert "18.4GB free" in brief
    assert "Droid Body: awake (tracking" in brief
    assert "Minecraft Body: LIVE @ (12,64,-5) plains" in brief
    assert "following=DemoOwner" in brief
    assert "Film Episode 02 Co-Op" in brief
    assert "Follow me to the cave!" in brief
    assert len(brief) <= 950


def test_post_task_reflector_captures_skill_and_deduplicates(tmp_path: Path) -> None:
    wm = WorldModelStore(tmp_path)
    recorded_lessons: list[dict] = []
    saved_skills: list[tuple[str, str]] = []
    published_events: list[tuple[str, dict]] = []

    class _FakeLearning:
        def record(self, **kwargs):
            recorded_lessons.append(kwargs)

    reflector = PostTaskReflector(
        learning_store=_FakeLearning(),
        world_model=wm,
        skill_saver=lambda name, md: saved_skills.append((name, md)),
        event_publisher=lambda ev, payload: published_events.append((ev, dict(payload))),
        min_tools_for_skill=3,
    )

    # 1. Trivial turn (<2 tools) is skipped cleanly
    trivial = reflector.reflect_sync(prompt="hi", result={"verdict": "completed", "tool_calls": [{"tool": "web_search"}]})
    assert trivial.reflected is False and trivial.reason == "trivial_turn"

    # 2. Multi-tool completed workflow records learning + captures reusable SKILL.md + publishes event
    rich_result = {
        "verdict": "completed",
        "content": "Fixed test suite and built bundle.",
        "tool_calls": [
            {"tool": "read_file"},
            {"tool": "edit_file"},
            {"tool": "shell"},
        ],
    }
    out = reflector.reflect_sync(prompt="Fix gateway test and verify build", result=rich_result, session_id="sess_1")
    assert out.reflected is True
    assert out.lesson_recorded is True
    assert out.skill_captured.startswith("auto-")
    assert len(saved_skills) == 1
    assert "name: auto-" in saved_skills[0][1]
    assert any(ev == "cognition.reflection" for ev, _ in published_events)

    # 3. Duplicate workflow signature does not create duplicate skills
    out2 = reflector.reflect_sync(prompt="Fix gateway test and verify build", result=rich_result, session_id="sess_1")
    assert out2.reflected is True
    assert out2.skill_captured == ""
    assert len(saved_skills) == 1

    # 4. E-Stop blocks reflection cleanly
    estop_ref = PostTaskReflector(is_estop=lambda: True)
    blocked = estop_ref.reflect_sync(prompt="anything", result=rich_result)
    assert blocked.reflected is False and blocked.reason == "estop_active"


def test_reflector_crystallizes_recovered_workflow_and_self_patches_auto_skill(tmp_path: Path) -> None:
    from jaeger_cognition import AutoDreamEngine, PostTaskReflector
    from jaeger_memory import PersistentLearningStore

    learning = PersistentLearningStore(tmp_path / "learning.sqlite3")
    stored_skills: dict[str, str] = {}
    evolved: list[str] = []

    ref = PostTaskReflector(
        learning_store=learning,
        skill_saver=lambda name, md: stored_skills.__setitem__(name, md),
        skill_evolver=lambda name, md: (stored_skills.__setitem__(name, md), evolved.append(name)),
        skill_reader=lambda name: stored_skills.get(name),
        min_tools_for_skill=3,
    )

    # 1. Completed run that recovered from an earlier tool error crystallizes a skill with Edge Cases & Recovery
    out1 = ref.reflect_sync(
        prompt="Deploy ComfyUI Wan pipeline on remote GPU node",
        result={
            "verdict": "complete",
            "content": "Verified torch 2.6.0+cu124 and ComfyUI boot.",
            "tool_calls": [
                {"tool": "remote_exec", "status": "failed", "error": "timeout"},
                {"tool": "remote_exec", "status": "completed"},
                {"tool": "shell", "status": "completed"},
                {"tool": "send_chat_media", "status": "completed"},
            ],
        },
    )
    assert out1.reflected is True
    assert out1.lesson_kind == "workflow_reflection"
    assert out1.skill_captured.startswith("auto-")
    assert "## Edge Cases & Recovery" in stored_skills[out1.skill_captured]

    # 2. Second run on the same workflow refines/patches the auto-captured skill in place (Hermes pattern)
    out2 = ref.reflect_sync(
        prompt="Deploy ComfyUI Wan pipeline on remote GPU node",
        result={
            "verdict": "complete",
            "content": "Rendered test clip in 45s.",
            "tool_calls": [
                {"tool": "remote_exec", "status": "completed"},
                {"tool": "shell", "status": "completed"},
                {"tool": "send_chat_media", "status": "completed"},
            ],
        },
    )
    assert out2.skill_captured == out1.skill_captured
    assert out1.skill_captured in evolved
    assert "Refined Run" in stored_skills[out1.skill_captured]

    # 3. Hand-authored user skill (without auto-captured/autodream tag) is NEVER overwritten
    stored_skills["auto-read-file-edit-file-shell"] = "---\nname: auto-read-file-edit-file-shell\ndescription: Hand written\n---\n# Manual\n"
    out3 = ref.reflect_sync(
        prompt="Manual workflow",
        result={
            "verdict": "complete",
            "content": "Done.",
            "tool_calls": [
                {"tool": "read_file", "status": "completed"},
                {"tool": "edit_file", "status": "completed"},
                {"tool": "shell", "status": "completed"},
            ],
        },
    )
    assert out3.skill_captured == ""
    assert "# Manual" in stored_skills["auto-read-file-edit-file-shell"]

    # 4. AutoDream drafts procedural workflow skill proposals from repeated learned_knowledge wins
    dream = AutoDreamEngine(tmp_path, learning_store=learning, skill_saver=lambda n, m: stored_skills.__setitem__(n, m))
    cycle = dream.run_cycle()
    assert cycle["proposals_created"] >= 1
    proposals = dream.list_proposals()
    assert any(p["kind"] == "workflow_skill" for p in proposals)



def test_complete_does_not_clear_unresolved_tool_failure(tmp_path: Path) -> None:
    from jaeger_cognition import PostTaskReflector
    from jaeger_memory import PersistentLearningStore

    saved = []
    ref = PostTaskReflector(
        learning_store=PersistentLearningStore(tmp_path / 'learning.sqlite3'),
        skill_saver=lambda name, md: saved.append(name),
    )
    for last in ({'tool': 'read_file', 'ok': True}, {'tool': 'shell'}, {'tool': 'shell', 'ok': False}):
        out = ref.reflect_sync(prompt='Check the build', result={
            'verdict': 'complete', 'tool_calls': [
                {'tool': 'shell', 'status': 'completed'},
                {'tool': 'shell', 'status': 'failed'}, last,
            ],
        })
        assert out.lesson_kind == 'failure_reflection'
    assert not saved

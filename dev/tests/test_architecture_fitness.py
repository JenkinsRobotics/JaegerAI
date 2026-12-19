"""Architectural fitness & locked engineering-standard CI tripwires for JaegerAI.

Enforces the quantitative budgets from `.agents/skills/jaeger-product-engineering/SKILL.md`:
1. `.agents/rules/` must stay truthful (zero references to deleted legacy files/modules).
2. All newly modularized/extracted Python files stay strictly under the 800 LOC ceiling.
3. `_resolve_droid_ptz()` always falls back to `~/.jaeger/droid/bin/droid-ptz` even when
   `JAEGER_STATE_DIR` points elsewhere (prevents temp-dir split-brain failures).
4. Behavioral Consistency Eval Suite (60 cases across 20 intents x 3 phrasings) passes >= 98%,
   active tool schemas per turn <= 24, core static prompt < 1,800 tokens, and ZERO hidden tools
   referenced in active domain prompts.
"""

from __future__ import annotations

import os
from pathlib import Path

from jaeger_evals import (
    default_consistency_cases,
    estimate_prompt_tokens,
    evaluate_routing_consistency,
    find_hidden_prompt_tools,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

MODULAR_FILE_LOC_CEILING = 800
PREEXISTING_OVERSIZED_MODULAR_FILES = {
    "packages/jaeger-gateway/src/jaeger_gateway/routes_autonomy_board.py": 882,
    "packages/jaeger-orchestration/src/jaeger_orchestration/routines.py": 1300,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/grokbot_team_service.py": 844,
}
ENFORCED_MODULAR_FILES = (
    "packages/jaeger-wake/src/jaeger_wake/engine.py",
    "packages/jaeger-choreography/src/jaeger_choreography/timeline.py",
    "packages/jaeger-satellite/src/jaeger_satellite/protocol.py",
    "packages/jaeger-droid/src/jaeger_droid/supervisor.py",
    "packages/jaeger-vision/src/jaeger_vision/sentry.py",
    "packages/jaeger-hardware/src/jaeger_hardware/servo_bus.py",
    "packages/jaeger-evals/src/jaeger_evals/consistency.py",
    "packages/jaeger-loop/src/jaeger_loop/toolsets.py",
    "packages/jaeger-gateway/src/jaeger_gateway/prompt_composer.py",
    "packages/jaeger-gateway/src/jaeger_gateway/diagnostics_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/multimodal_turn.py",
    "packages/jaeger-macos/src/jaeger_macos/media_pim.py",
    # M4 Strangler-Fig compositions & retired Nexus server shim
    "packages/jaeger-gateway/src/jaeger_gateway/runtime.py",
    "packages/jaeger-gateway/src/jaeger_gateway/server.py",
    "packages/jaeger-gateway/src/jaeger_gateway/store.py",
    "packages/jaeger-gateway/src/jaeger_gateway/platform_tools.py",
    # M4.1 Store & Tool modules
    "packages/jaeger-gateway/src/jaeger_gateway/store_db.py",
    "packages/jaeger-gateway/src/jaeger_gateway/session_repo.py",
    "packages/jaeger-gateway/src/jaeger_gateway/event_journal_repo.py",
    "packages/jaeger-gateway/src/jaeger_gateway/checkpoint_repo.py",
    "packages/jaeger-gateway/src/jaeger_gateway/schedule_office_repo.py",
    "packages/jaeger-gateway/src/jaeger_gateway/schedule_repo.py",
    "packages/jaeger-gateway/src/jaeger_gateway/channel_agent_repo.py",
    "packages/jaeger-gateway/src/jaeger_gateway/workspace_index_repo.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/__init__.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_apple_pim.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_coding_workspace.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_core_chat.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_droid_vision.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_home_control.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_media_browser.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_memory_goals.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_orchestration_schedule.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_remote_nodes.py",
    # M4.2 Runtime modules
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/__init__.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/approval_coordinator.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/artifacts_research_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/assignment_coordinator.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/autodream_coordinator.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/autonomy_http_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/avatar_expression_bridge.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/awareness_onboarding_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/board_worker_coordinator.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/bot_dm_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/channel_bridge_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/character_catalog_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/droid_embodiment_bridge.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/execution_mode_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/health_restart_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/mcp_registry_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/memory_wiki_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/model_catalog_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/people_watch_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/predictive_synthesis.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/runtime_bootstrap.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/runtime_config_helpers.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/runtime_embodiment_bootstrap.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/scheduler_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/serve_launcher.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/session_lifecycle.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/subagent_delegator.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/subagent_loop_builder.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/system_soak_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/tool_apple_integration.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/tool_browser_remote.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/tool_dispatcher.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_context_builder.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_model_router.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_runner.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/vision_camera_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/vision_inference_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/youtube_media_service.py",
    # M4.3 Server Route & Nexus Compat modules
    "packages/jaeger-gateway/src/jaeger_gateway/routes_helpers.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_sessions.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_sessions_ext.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_runs_ws.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_jobs_routines.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_mcp_and_bots.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_droid_os.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_tools_skills.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_channels_remote.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_models.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_memory_research.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_feed_youtube.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_system_admin.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_identity.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_office_avatar.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_autonomy_board.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_embodiment.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_nexus_compat.py",
    "packages/jaeger-gateway/src/jaeger_gateway/nexus_deck_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/nexus_deck_actions.py",
    "packages/jaeger-gateway/src/jaeger_gateway/nexus_http_compat.py",
    "packages/jaeger-gateway/src/jaeger_gateway/nexus_media_compat.py",
    "packages/jaeger-gateway/src/jaeger_gateway/nexus_screen_helpers.py",
    # Grok Bot Waves 1-3 modular additions
    "packages/jaeger-orchestration/src/jaeger_orchestration/routines.py",
    "packages/jaeger-models/src/jaeger_models/fallback_chain.py",
    "packages/jaeger-gateway/src/jaeger_gateway/live_pages.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_grokbot.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_rooms_acp.py",
    "packages/jaeger-gateway/src/jaeger_gateway/tools/tools_grokbot_team.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/grokbot_team_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/grokbot_rooms_service.py",
    # jaeger-rooms was retired in 74cb1ddd1; team_pack moved into jaeger-gateway.
    "packages/jaeger-gateway/src/jaeger_gateway/team_pack.py",
    "packages/jaeger-acp/src/jaeger_acp/registry.py",
    "packages/jaeger-acp/src/jaeger_acp/client.py",
    "packages/jaeger-acp/src/jaeger_acp/worktree.py",
    "packages/jaeger-acp/src/jaeger_acp/bridge.py",
)


def test_agent_rules_contain_zero_deleted_legacy_references() -> None:
    rules_dir = REPO_ROOT / ".agents" / "rules"
    assert rules_dir.is_dir()
    stale_tokens = (
        "jaeger_ai.core.instance",
        "dev/tests/jaeger_ai/core/test_ci_hygiene.py",
        "dev/scripts/run_tests.sh",
        "jaeger_ai/core/gateway/webapp",
    )
    violations: list[str] = []
    for md in sorted(rules_dir.glob("*.md")):
        txt = md.read_text(encoding="utf-8")
        for tok in stale_tokens:
            if tok in txt:
                violations.append(f"{md.name} references deleted path '{tok}'")
    assert not violations, "Stale .agents/rules/ references:\n" + "\n".join(violations)


def test_enforced_modular_files_stay_under_loc_ceiling() -> None:
    missing: list[str] = []
    oversized: list[str] = []
    for rel in ENFORCED_MODULAR_FILES:
        path = REPO_ROOT / rel
        if not path.is_file():
            missing.append(rel)
            continue
        loc = len(path.read_text(encoding="utf-8").splitlines())
        # Files already over the ceiling on origin/master (10bd860cc) are ratcheted at
        # their current size instead of failing on inherited growth; they may not grow.
        limit = max(MODULAR_FILE_LOC_CEILING, PREEXISTING_OVERSIZED_MODULAR_FILES.get(rel, 0))
        if loc > limit:
            oversized.append(f"{rel}: {loc} LOC > {limit}")
    assert not missing, f"Expected refactored modular files missing: {missing}"
    assert not oversized, "Files exceeded modular LOC ceiling:\n" + "\n".join(oversized)


def test_droid_ptz_resolution_falls_back_to_canonical_home_jaeger(tmp_path: Path, monkeypatch) -> None:
    from jaeger_droid.host_droid import _resolve_droid_ptz

    fake_home = tmp_path / "home"
    ptz_bin = fake_home / ".jaeger" / "droid" / "bin" / "droid-ptz"
    ptz_bin.parent.mkdir(parents=True)
    ptz_bin.write_text("#!/bin/sh\necho '{\"ok\":true}'\n", encoding="utf-8")
    os.chmod(ptz_bin, 0o755)

    # Simulate Gateway launched with a temporary JAEGER_STATE_DIR while droid-ptz lives in ~/.jaeger
    temp_state = tmp_path / "var_folders_temp_state"
    temp_state.mkdir()
    monkeypatch.delenv("JAEGER_DROID_PTZ_BIN", raising=False)
    monkeypatch.setenv("JAEGER_STATE_DIR", str(temp_state))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    resolved = _resolve_droid_ptz()
    assert resolved == str(ptz_bin)


def test_sixty_case_behavioral_routing_consistency_and_prompt_budgets() -> None:
    from jaeger_gateway.prompt_composer import compose_core_prompt, compose_domain_prompt
    from jaeger_loop.toolsets import DomainToolsetRouter

    # Simulate realistic 145-tool full Gateway catalog across all 8 domains
    synthetic_catalog = [
        # core_chat
        "memory_remember", "memory_recall", "memory_list", "memory_forget",
        "web_search", "web_fetch", "self_health", "tool_search", "tool_describe", "tool_call",
        # coding_workspace
        "shell", "read_file", "write_file", "edit_file", "apply_patch", "search_files",
        "glob", "execute_code", "index_workspace", "search_workspace", "code_diagnostics", "git_worktree",
        # droid_vision
        "droid_look", "droid_act", "identify_room_people", "remember_person",
        "live_vision_start", "live_vision_stop", "live_vision_status", "avatar_perform", "switch_character",
        # home_control
        "desk_light", "home_control", "homekit_set", "homekit_list", "homekit_rooms",
        # apple_pim
        "apple_mail", "apple_calendar", "apple_reminders", "apple_notes", "apple_messages",
        "apple_contacts", "apple_photos", "apple_music", "apple_shortcuts",
        # media_browser
        "open_in_browser", "send_chat_media", "audio_output", "watch_along_recall",
        "youtube_latest_playlist_video", "youtube_watch_video",
        # remote_nodes
        "remote_discover", "remote_connect", "remote_exec", "tailscale_peers", "tailscale_connect",
        # memory_goals_schedule
        "persistent_goals", "propose_work_plan", "propose_scheduled_job",
        "list_scheduled_jobs", "manage_scheduled_job", "delegate_task",
        "session_search", "session_list", "session_delete", "session_reset", "gateway_restart",
        # + 78 extra obscure MCP/business/minecraft/plugin tools
        *[f"mcp_extra_tool_{i}" for i in range(78)],
    ]
    assert len(synthetic_catalog) >= 145

    core_prompt = compose_core_prompt()
    assert estimate_prompt_tokens(core_prompt) < 1800, f"Core prompt too bloated: {estimate_prompt_tokens(core_prompt)} tokens"
    assert find_hidden_prompt_tools(core_prompt, synthetic_catalog[:10], synthetic_catalog) == []

    router = DomainToolsetRouter()
    assert len(default_consistency_cases()) == 60

    def _route(prompt: str) -> dict:
        plan = router.select(prompt, available_tools=synthetic_catalog, max_active=24)
        domain_prompt = compose_domain_prompt(plan.domains, active_tools=plan.active_tools)
        return {
            "domains": plan.domains,
            "active_tools": plan.active_tools,
            "prompt_block": core_prompt + "\n" + domain_prompt,
        }

    report = evaluate_routing_consistency(
        _route,
        all_registered_tools=synthetic_catalog,
        max_active_tools_budget=24,
    )
    assert report.total == 60
    assert report.pass_rate >= 0.98, f"Consistency eval failed ({report.passed}/{report.total}): {report.failures[:5]}"
    assert report.group_consistency_rate >= 0.95
    assert report.max_active_tools <= 24

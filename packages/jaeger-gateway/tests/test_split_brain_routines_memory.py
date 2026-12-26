"""Regression tests for Split-Brain fixes #5a (Dispatch target), #6 (Project Memory Scope), and #7 (Auto-Archive default)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.dispatch import promote
from jaeger_gateway.projects_repo import ProjectsRepository
from jaeger_gateway.routes_settings import OPTIONS, _preferences
from jaeger_gateway.runtime_modules.grokbot_team_service import dispatch_routine_run
from jaeger_gateway.runtime_modules.memory_wiki_service import (
    effective_project_memory_scope,
)
from jaeger_gateway.session_listing_policy import default_auto_archive_days
from jaeger_gateway.store import MAIN_CHAT_SESSION_ID, GatewayStore
from jaeger_orchestration import BotRoutine


def test_routine_main_chat_delivers_to_promoted_dispatch_session(tmp_path: Path) -> None:
    """#5a: BotRoutine deliver_to='main_chat' must deliver to rt.store.dispatch_id when promoted."""
    store = GatewayStore(tmp_path / "gateway.db")
    old_dispatch = store.main_chat_session()["session_id"]
    assert old_dispatch == MAIN_CHAT_SESSION_ID
    promoted = store.create_session(title="Promoted Dispatch")["session_id"]
    promote(store, promoted, expected=old_dispatch)
    assert store.dispatch_id == promoted

    captured_on_complete = {}

    def fake_spawn(prompt, **kwargs):
        captured_on_complete["cb"] = kwargs["on_complete"]
        return "agent_routine_1"

    routines = MagicMock()
    routines.render_run_prompt.return_value = "Run status check"
    governor = MagicMock()
    governor.snapshot.return_value = {"estop_active": False}
    hub = MagicMock()
    global_bus = MagicMock()
    subagents = MagicMock()
    subagents.spawn.side_effect = fake_spawn

    rt = SimpleNamespace(
        workspace=tmp_path,
        store=store,
        routines=routines,
        governor=governor,
        hub=hub,
        global_bus=global_bus,
        subagents=subagents,
        _subagent_meta={},
    )
    routine = BotRoutine(
        routine_id="rt_dispatch_test",
        bot_id="chief",
        name="Morning Digest",
        instruction="Summarize system status.",
        deliver_to="main_chat",
    )

    out = dispatch_routine_run(rt, routine)
    assert out["ok"] is True
    assert "cb" in captured_on_complete

    # Trigger routine completion callback
    captured_on_complete["cb"]({"ok": True, "agent_id": "agent_routine_1", "content": "All systems nominal."})

    # Delivered to promoted dispatch session, NOT legacy sess_jaeger_chat
    promoted_msgs = store.list_messages(promoted)
    legacy_msgs = store.list_messages(MAIN_CHAT_SESSION_ID)
    assert any("All systems nominal." in m["content"] for m in promoted_msgs)
    assert not any("All systems nominal." in m["content"] for m in legacy_msgs)

    hub.publish_scheduled_result.assert_called_once()
    assert hub.publish_scheduled_result.call_args.kwargs["session_id"] == promoted

    global_bus.publish.assert_called_once()
    event_name, payload = global_bus.publish.call_args.args
    assert event_name == "scheduled.result"
    assert payload["session_id"] == promoted


def test_effective_project_memory_scope_honors_projects_repo_over_config(tmp_path: Path) -> None:
    """#6: effective_project_memory_scope consults ProjectsRepository before memory_transparency_config.json."""
    store = GatewayStore(tmp_path / "gateway.db")
    repo = ProjectsRepository(store)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    ws_off = tmp_path / "ws_off"
    ws_off.mkdir()
    ws_proj = tmp_path / "ws_proj"
    ws_proj.mkdir()
    ws_shared = tmp_path / "ws_shared"
    ws_shared.mkdir()
    ws_unmatched = tmp_path / "ws_unmatched"
    ws_unmatched.mkdir()

    # Global fallback config says 'off' (or 'project_only')
    (state_dir / "memory_transparency_config.json").write_text(
        json.dumps({"project_memory_scope": "project_only"}),
        encoding="utf-8",
    )

    p_off = repo.create_project(name="Private Repo", root_path=str(ws_off), memory_scope="off")
    p_only = repo.create_project(name="Scoped Repo", root_path=str(ws_proj), memory_scope="project_only")
    p_shared = repo.create_project(name="Shared Repo", root_path=str(ws_shared), memory_scope="shared")
    repo.link_session(p_off["project_id"], "sess_linked_off")
    repo.link_session(p_only["project_id"], "sess_linked_only")

    # 1. Explicit projects_repo on rt, matched by ACTIVE_RUN_CONTEXT session_id -> 'off' overrides config
    rt_with_repo = SimpleNamespace(
        workspace=ws_unmatched,
        state_dir=state_dir,
        store=store,
        projects_repo=repo,
    )
    tok = ACTIVE_RUN_CONTEXT.set({"session_id": "sess_linked_off"})
    try:
        assert effective_project_memory_scope(rt_with_repo) == ("off", p_off["project_id"])
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok)

    # 2. Auto-discovered ProjectsRepository(rt.store) (no rt.projects_repo attr), matched by session_id kwarg
    rt_store_only = SimpleNamespace(
        workspace=ws_unmatched,
        state_dir=state_dir,
        store=store,
    )
    assert effective_project_memory_scope(rt_store_only, session_id="sess_linked_only") == (
        "project_only",
        p_only["project_id"],
    )

    # 3. Matched by workspace root_path -> 'off', 'project_only', and 'shared' -> 'default'
    assert effective_project_memory_scope(rt_store_only, workspace=ws_off) == ("off", p_off["project_id"])
    assert effective_project_memory_scope(rt_store_only, workspace=ws_proj) == ("project_only", p_only["project_id"])
    assert effective_project_memory_scope(rt_store_only, workspace=ws_shared) == ("default", p_shared["project_id"])

    # 4. Unmatched workspace falls back to memory_transparency_config.json
    assert effective_project_memory_scope(rt_store_only, workspace=ws_unmatched) == ("project_only", str(ws_unmatched))


def test_settings_default_archive_days_matches_listing_policy(tmp_path: Path, monkeypatch) -> None:
    """#7: routes_settings default archive_days is 3, aligned with default_auto_archive_days()."""
    monkeypatch.delenv("JAEGER_SESSION_AUTO_ARCHIVE_DAYS", raising=False)
    store = GatewayStore(tmp_path / "gateway.db")

    assert OPTIONS["sessions"]["archive_days"][0] == 3
    assert default_auto_archive_days(store) == 3.0

    # Toggling an unrelated preference (appearance.theme) must not silently disable auto-archiving
    prefs = _preferences(store, {"appearance": {"theme": "light"}})
    assert prefs["sessions"]["archive_days"] == 3
    assert default_auto_archive_days(store) == 3.0

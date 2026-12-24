"""Shared isolated runtime & scripted AgentLoop harness for Core Agent Parity E2E tests."""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_cognition import IdentityStore, InitiativeEngine
from jaeger_contracts import AutonomyMode, ToolResult
from jaeger_gateway.authorized_tasks import AuthorizedGrantStore
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.modules import ModuleToggleRegistry
from jaeger_gateway.permissions import OwnerPermissionAllowlist
from jaeger_gateway.runtime_modules.health_restart_service import self_health
from jaeger_gateway.runtime_modules.memory_wiki_service import (
    forget_memory_fact,
    list_memory_facts,
    memory_snapshot_block,
)
from jaeger_gateway.runtime_modules.settings_control_service import (
    apply_settings_change,
    inspect_settings,
    rollback_settings,
)
from jaeger_gateway.runtime_modules.turn_context_builder import (
    live_runtime_truth_block,
    volatile_turn_tail,
)
from jaeger_gateway.store import MAIN_CHAT_SESSION_ID, GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools.tools_core_chat import register_core_chat_tools
from jaeger_gateway.tools.tools_memory_goals import register_memory_goals_tools
from jaeger_loop import AgentLoop, AgentMode, DomainToolsetRouter, TurnMailbox
from jaeger_memory import PersistentLearningStore, SqliteStateMemory
from jaeger_models import HybridRoutingStore
from jaeger_orchestration import ResourceGovernor
from jaeger_tools import ToolRegistry, ToolSpec


class ScriptedToolModel:
    """Deterministic `ModelPort` executing scripted tool calls against real `AgentLoop`."""

    def __init__(
        self,
        model_id: str,
        steps: list[dict[str, Any]],
        *,
        served_model: str = "gpt-5.4-2026-12-01",
    ) -> None:
        self.name = model_id
        self.model_id = model_id
        self.context_window = 128000
        self._steps = list(steps)
        self._served_model = served_model
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] = (),
        **kwargs: Any,
    ) -> Mapping[str, Any]:
        _ = kwargs
        tool_names = [str(t.get("name") or "") for t in tools]
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tool_names})
        if not self._steps:
            last_tool = next((m for m in reversed(messages) if m.get("role") == "tool"), None)
            summary = str(last_tool.get("content") or "ok")[:600] if last_tool else "ok"
            return {
                "content": f"Verified from runtime tool output: {summary}",
                "tool_calls": [],
                "served_model": self._served_model,
                "usage": {"prompt_tokens": 120, "completion_tokens": 30},
            }
        nxt = dict(self._steps.pop(0))
        if callable(nxt.get("synthesize")):
            fn = nxt.pop("synthesize")
            nxt["content"] = fn(messages, tool_names)
        nxt.setdefault("tool_calls", [])
        nxt.setdefault("served_model", self._served_model)
        nxt.setdefault("usage", {"prompt_tokens": 120, "completion_tokens": 30})
        return nxt


def register_test_tool(
    registry: ToolRegistry,
    *,
    name: str,
    description: str,
    handler: Any,
    read_only: bool = True,
    check_fn: Any = None,
    source: str = "test",
) -> None:
    registry.register(
        ToolSpec(
            name=name,
            description=description,
            schema={"type": "object", "properties": {}},
            handler=lambda args: ToolResult(tool_name=name, ok=True, output=str(handler(args))),
            read_only=read_only,
            check_fn=check_fn,
            source=source,
        )
    )


def build_full_isolated_runtime(tmp_path: Path) -> tuple[SimpleNamespace, ToolRegistry]:
    state_dir = tmp_path / "state"
    workspace = tmp_path / "workspace"
    state_dir.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)

    store = GatewayStore(state_dir / "gateway.sqlite3")
    store.main_chat_session()
    store.create_session(session_id="sess_secondary", title="Secondary Session")

    routing = HybridRoutingStore(state_dir)
    routing.update(
        primary="chatgpt:gpt-5.4",
        primary_pinned=True,
        fallback="omlx:qwen3-8b",
        coding_model="chatgpt:gpt-5.4",
        reasoning_effort="medium",
        routing_mode="primary_fallback",
    )
    memory = SqliteStateMemory(state_dir)
    learning = PersistentLearningStore(state_dir)
    hub = SessionEventHub()
    identity = IdentityStore(state_dir)
    identity.update(
        owner_name="Local Owner",
        ai_name="Jaeger",
        personality="calm-precision",
        mission="Reliable autonomous engineering",
    )
    modules = ModuleToggleRegistry(state_dir)
    initiative = InitiativeEngine(state_dir)
    authorized_grants = AuthorizedGrantStore(state_dir, default_workspace=workspace)
    permission_rules = OwnerPermissionAllowlist(state_dir)
    governor = ResourceGovernor(memory_cap_gb=32.0)

    registry = ToolRegistry(workspace=workspace)
    rt = SimpleNamespace(
        state_dir=state_dir,
        workspace=workspace,
        portable_core=False,
        store=store,
        routing=routing,
        memory=memory,
        learning=learning,
        wiki=None,
        hub=hub,
        global_bus=SimpleNamespace(events=[], publish=lambda n, p: rt.global_bus.events.append((n, p))),
        identity=identity,
        modules=modules,
        initiative=initiative,
        authorized_grants=authorized_grants,
        permission_rules=permission_rules,
        characters=SimpleNamespace(get=lambda cid: SimpleNamespace(name="Tactical Architect", character_id=cid)),
        governor=governor,
        tools=registry,
        pty=None,
        model=SimpleNamespace(name="chatgpt:gpt-5.4", model_id="chatgpt:gpt-5.4", context_window=128000),
        _autonomy_mode=AutonomyMode.WORKSPACE_SANDBOX,
        _elevated_mode=False,
        _agent_mode=AgentMode.AGENT,
        _session_modes={},
        _session_tool_registries={},
        _session_tool_registries_lock=threading.Lock(),
        _approval_waiters_lock=threading.Lock(),
        _approval_waiters={},
        _approval_proposals={},
        _last_ui_approval_poll_at=0.0,
        _session_pty_managers={},
        sandbox=SimpleNamespace(name="workspace_write"),
        _boot_app_version="0.0.9",
        _boot_git_commit="febc30c64abc",
        _runtime_source_root=None,
        _started_at=time.time() - 120.0,
        nudges=SimpleNamespace(consume_hint=lambda _sid: ""),
        subagents=SimpleNamespace(list_agents=lambda **_kw: []),
        task_board=SimpleNamespace(list_items=lambda **_kw: []),
        check_backs=SimpleNamespace(list_items=lambda **_kw: []),
        mailbox=SimpleNamespace(drain=lambda _sid: []),
        remote_hosts=SimpleNamespace(list_public=lambda: []),
        bot_roster=SimpleNamespace(list_bots=lambda: [], get=lambda _k: None, render_prompt_roster=lambda: ""),
        dossiers=SimpleNamespace(render_prompt_block=lambda _g: "", record_run=lambda *_a, **_kw: None),
        agent_bus=None,
        mcp=SimpleNamespace(
            list_servers_health=lambda: [
                {"name": "context7", "enabled": True, "healthy": True, "transport": "stdio", "tool_count": 2},
                {
                    "name": "offline_docs",
                    "enabled": True,
                    "healthy": False,
                    "transport": "sse",
                    "tool_count": 0,
                    "last_error": "connection refused",
                },
            ]
        ),
        channels=SimpleNamespace(status=lambda: {"configured_adapters": ["imessage"]}),
        jp01=SimpleNamespace(dry_run=True),
        browser_manager=SimpleNamespace(status=lambda: {"ok": True}),
        cognition=SimpleNamespace(state=SimpleNamespace(to_dict=lambda: {})),
        static_ui_dir=None,
        _drain_state={},
        world=object(),
        autodream=object(),
        subsystem_supervisor=SimpleNamespace(
            detailed_status=lambda: {
                "scheduler": {"state": "running", "restarts": 0},
                "watch_along": {"state": "degraded", "last_error": "yt-dlp idle timeout"},
            }
        ),
        provider_rests={"grok": {"until": time.time() + 45.0}},
        _subagent_meta={},
        _last_turn_execution={},
    )
    rt._build_active_model = lambda explicit_model_id=None, **_kw: SimpleNamespace(
        name=explicit_model_id or routing.load().primary,
        model_id=explicit_model_id or routing.load().primary,
        context_window=128000,
    )
    rt._inspect_settings = lambda **kw: inspect_settings(rt, **kw)
    rt._apply_settings_change = lambda changes, **kw: apply_settings_change(rt, changes, **kw)
    rt._rollback_settings = lambda **kw: rollback_settings(rt, **kw)
    rt._self_health = lambda **kw: self_health(rt, **kw)
    rt._list_memory_facts = lambda **kw: list_memory_facts(rt, **kw)
    rt._forget_memory_fact = lambda **kw: forget_memory_fact(rt, **kw)
    rt._sync_memory_md = lambda: {"ok": True}
    rt._list_sessions_audit = lambda **_kw: {"sessions": []}
    rt._delete_sessions_safe = lambda **_kw: {"deleted": []}
    rt._reset_session_context = lambda **_kw: {"ok": True}
    rt._owner_timeline_tool = lambda _args: {"ok": True}
    rt._cognition_graph_tool = lambda _args: {"ok": True}
    rt._task_board_tool = lambda _args: {"ok": True}
    rt._quick_reminder_tool = lambda _args: {"ok": True}
    rt._on_goal_status_changed = lambda _gid, _st: {"cancelled_check_backs": 0, "cancelled_assignments": 0}
    rt._ask_user_clarify = lambda **_kw: {"ok": True}
    rt._verify_workspace_completion = lambda _spec: {"status": "verified"}

    reg = make_tool_registrar(rt)
    register_core_chat_tools(rt, reg)
    register_memory_goals_tools(rt, reg)
    for bridge_name in ("tool_search", "tool_describe", "tool_call"):
        register_test_tool(
            registry,
            name=bridge_name,
            description=f"Progressive tool discovery bridge ({bridge_name})",
            handler=lambda _a: "{}",
            read_only=(bridge_name != "tool_call"),
        )
    for idx in range(18):
        register_test_tool(
            registry,
            name=f"mcp_aux_tool_{idx}",
            description=f"Auxiliary deferred plugin tool #{idx}",
            handler=lambda _a: "ok",
            read_only=True,
        )
    return rt, registry


def run_agent_turn(
    rt: SimpleNamespace,
    registry: ToolRegistry,
    prompt: str,
    steps: list[dict[str, Any]],
    *,
    session_id: str = MAIN_CHAT_SESSION_ID,
    served_model: str = "gpt-5.4-2026-12-01",
    mailbox: TurnMailbox | None = None,
    progressive_tools: bool = True,
) -> tuple[dict[str, Any], ScriptedToolModel]:
    cfg = rt.routing.load()
    sess_model = str(((rt.store.get_session(session_id) or {}).get("metadata") or {}).get("model") or "").strip()
    resolved_id = sess_model or cfg.primary
    model = ScriptedToolModel(resolved_id, steps, served_model=served_model)
    sys_prompt = live_runtime_truth_block(rt, workspace=rt.workspace) + memory_snapshot_block(rt)
    tail = volatile_turn_tail(
        rt,
        session_id,
        prompt,
        share_owner_context=True,
        recall_lessons=True,
        active_model_info={
            "model_id": resolved_id,
            "requested_model": resolved_id,
            "provider": resolved_id.split(":", 1)[0],
            "route": "session_override" if sess_model else "default",
            "saved_primary": cfg.primary,
            "reasoning_effort": cfg.reasoning_effort,
        },
    )
    loop = AgentLoop(
        model=model,
        tools=registry,
        workspace=rt.workspace,
        progressive_tools=progressive_tools,
        toolset_router=DomainToolsetRouter() if progressive_tools else None,
        max_active_tools=24,
        system_prompt=sys_prompt,
        session_id=session_id,
    )
    tok = ACTIVE_RUN_CONTEXT.set(
        {
            "session_id": session_id,
            "owner_local": True,
            "active_model_info": {
                "model_id": resolved_id,
                "requested_model": resolved_id,
                "provider": resolved_id.split(":", 1)[0],
                "route": "session_override" if sess_model else "default",
            },
        }
    )
    try:
        res = loop.run_turn(f"{prompt}\n<system-reminder>{tail}</system-reminder>", mailbox=mailbox, max_steps=6)
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok)

    exec_rec = {
        "session_id": session_id,
        "requested_model": resolved_id,
        "resolved_model": resolved_id,
        "actual_model": resolved_id,
        "served_model": res.get("served_model"),
        "provider_confirmed": bool(res.get("provider_confirmed")),
        "fallback_occurred": False,
        "failed_attempts": [],
        "ts": time.time(),
    }
    rt._last_turn_execution[session_id] = exec_rec
    rt.store.patch_session_metadata(session_id, {"last_turn_execution": exec_rec})
    return dict(res), model

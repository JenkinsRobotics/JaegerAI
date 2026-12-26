"""Parity tests for expanded runtime slash commands and honest Phone WS slash.exec."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import time

from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_ws_rpc_dispatch import dispatch_extended_phone_ws_rpc
from jaeger_gateway.runtime_modules.turn_context_builder import try_slash_command
from jaeger_gateway.store import GatewayStore, MAIN_CHAT_SESSION_ID


class _RecordingHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    def publish(self, session_id: str, event: str, payload: dict, *, generation: int = 0) -> None:
        self.events.append((session_id, event, dict(payload)))


class _FakeRouting:
    def __init__(self, primary: str = "codex:gpt-5.4", effort: str = "medium") -> None:
        self.primary = primary
        self.fallback = "omlx:qwen3"
        self.reasoning_effort = effort

    def load(self):
        return SimpleNamespace(
            primary=self.primary,
            fallback=self.fallback,
            reasoning_effort=self.reasoning_effort,
        )

    def update(self, **kwargs):
        if kwargs.get("reasoning_effort"):
            self.reasoning_effort = str(kwargs["reasoning_effort"])
        if kwargs.get("primary"):
            self.primary = str(kwargs["primary"])
        return SimpleNamespace(
            to_dict=lambda: {
                "primary": self.primary,
                "fallback": self.fallback,
                "reasoning_effort": self.reasoning_effort,
            }
        )


def _make_runtime(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    store.main_chat_session()
    store.append_message(MAIN_CHAT_SESSION_ID, "user", "Remember the orbital launch checklist alpha-9.")
    store.create_scheduled_job(session_id=MAIN_CHAT_SESSION_ID, prompt="Check nightly backups", due_at=time.time() + 300)

    routing = _FakeRouting()
    memory = SimpleNamespace(
        list_facts=lambda limit=25: [
            {"subject": "user", "key": "favorite_editor", "value": "Neovim"},
            {"subject": "project", "key": "db_engine", "value": "SQLite WAL"},
        ]
    )
    mcp = SimpleNamespace(
        list_servers_health=lambda: [{"name": "context7", "status": "connected", "connected": True}]
    )
    governor = SimpleNamespace(snapshot=lambda: {"estop_active": False})
    sandbox = SimpleNamespace(name="seatbelt")
    rt = SimpleNamespace(
        store=store,
        workspace=tmp_path,
        state_dir=tmp_path,
        routing=routing,
        model=SimpleNamespace(model_id="codex:gpt-5.4", name="codex:gpt-5.4"),
        _build_active_model=lambda: SimpleNamespace(model_id=routing.primary, name=routing.primary),
        _autonomy_mode=SimpleNamespace(value="workspace_sandbox"),
        sandbox=sandbox,
        governor=governor,
        memory=memory,
        mcp=mcp,
        routines=None,
        _started_at=time.time() - 42,
    )
    return rt, store


def test_try_slash_command_expanded_handlers(tmp_path: Path, monkeypatch) -> None:
    rt, _store = _make_runtime(tmp_path)
    hub = _RecordingHub()

    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.memory_wiki_service.discover_skills",
        lambda _rt: [{"name": "git-review", "description": "Audit git diffs cleanly."}],
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.memory_wiki_service.list_memory_facts",
        lambda _rt, limit=25: {"facts": [{"subject": "user", "key": "favorite_editor", "value": "Neovim"}]},
    )

    for cmd, expected in [
        ("/help", "/status"),
        ("/status", "JaegerAI Gateway Status"),
        ("/model", "codex:gpt-5.4"),
        ("/effort", "medium"),
        ("/effort high", "Updated reasoning effort to `high`"),
        ("/effort bogus", "Invalid reasoning effort"),
        ("/sessions", MAIN_CHAT_SESSION_ID),
        ("/search", "Usage: `/search <query>`"),
        ("/search orbital", "orbital launch checklist"),
        ("/memory", "favorite_editor"),
        ("/memory editor", "Neovim"),
        ("/skills", "git-review"),
        ("/mcp", "context7"),
        ("/cron", "Check nightly backups"),
    ]:
        res = try_slash_command(rt, MAIN_CHAT_SESSION_ID, cmd, 1, hub)
        assert res is not None, f"{cmd} was not handled"
        assert expected in res["content"], f"{cmd} output missing {expected!r}: {res['content']!r}"

    # Non-slash and unknown slash paths must fall through (return None) in chat turns.
    assert try_slash_command(rt, MAIN_CHAT_SESSION_ID, "hello world", 1, hub) is None
    assert try_slash_command(rt, MAIN_CHAT_SESSION_ID, "/Users/example/file.py", 1, hub) is None
    assert try_slash_command(rt, MAIN_CHAT_SESSION_ID, "/definitely_unknown_cmd", 1, hub) is None


def test_phone_ws_slash_exec_uses_real_handlers_and_rejects_unknown(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "phone_gateway.sqlite3")
    store.main_chat_session()
    store.append_message(MAIN_CHAT_SESSION_ID, "user", "Deploying rocket telemetry token-42.")
    state = PhoneBridgeState(tmp_path)
    state.update_section("mcp_servers", lambda _s: {"context7": {"name": "context7", "status": "connected"}})

    def _call(cmd: str) -> dict:
        res = dispatch_extended_phone_ws_rpc(
            "slash.exec",
            {"command": cmd},
            store=store,
            authority=None,
            caller=None,
            state=state,
            workspace_root=tmp_path,
            tools_provider=lambda: {"tools": [{"name": "shell"}, {"name": "read_file"}]},
            models_provider=lambda: {"active": "codex:gpt-5.4", "models": [{"id": "codex:gpt-5.4"}]},
        )
        assert res is not None
        return res

    st = _call("/status")
    assert st["ok"] is True and "JaegerAI" in st["output"]

    hp = _call("/help")
    assert hp["ok"] is True and "/effort" in hp["output"] and "/search" in hp["output"]

    md = _call("/model")
    assert md["ok"] is True and "codex:gpt-5.4" in md["output"]

    ef = _call("/effort high")
    assert ef["ok"] is True and "high" in ef["output"]
    ef_read = _call("/effort")
    assert ef_read["ok"] is True and "high" in ef_read["output"]

    se = _call("/search telemetry")
    assert se["ok"] is True and "telemetry" in se["output"]

    mc = _call("/mcp")
    assert mc["ok"] is True and "context7" in mc["output"]

    tl = _call("/tools")
    assert tl["ok"] is True and "shell" in tl["output"]

    # Unknown commands must NEVER return fake "Executed slash command: ..."
    unk = _call("/totally_fake_command")
    assert unk["ok"] is False
    assert "Executed slash command" not in str(unk.get("output") or "")
    assert "Unknown slash command" in str(unk.get("error") or "")


def test_workflow_slash_commands_agents_priority_and_goal_directive(tmp_path: Path) -> None:
    from jaeger_orchestration.roster import BotRoster, bot_priority_tier, sort_bots_by_priority
    from jaeger_gateway.compat.hermes.phone_protocol import chat_read
    from jaeger_gateway.coordinator import OWNER_SCHEDULE_PROPOSAL_ALLOWED
    from jaeger_gateway.runtime_modules.slash_commands import expand_workflow_slash_command
    from jaeger_gateway.runtime_modules.turn_execution_settlement import chat_goal

    # 1. 3-tier priority hierarchy keeps runners enabled while ranking native agents first
    roster = BotRoster(tmp_path / "bot_roster.json")
    roster.upsert(bot_id="hermes", name="Hermes", specialty="External runner", backend="acp", acp_agent="hermes", kind="runner")
    roster.upsert(bot_id="codex", name="Codex", specialty="Overflow runner", backend="jaeger_loop", kind="runner")
    roster.upsert(bot_id="systems_principal", name="Rivet", specialty="Core systems engineering", backend="jaeger_loop", kind="agent", model_override="codex:gpt-6-sol")
    roster.upsert(bot_id="reliability_auditor", name="Vale", specialty="Reliability & QA", backend="jaeger_loop", kind="agent")
    roster.upsert(bot_id="robotics_architect", name="Caliper", specialty="Robotics & CAD", backend="jaeger_loop", kind="agent")

    ordered = sort_bots_by_priority(roster.list_bots(enabled_only=True))
    tiers = [(b.bot_id, bot_priority_tier(b)[0]) for b in ordered]
    assert tiers[0][1] == 1 and tiers[-1] == ("hermes", 3)
    assert dict(tiers)["codex"] == 2
    assert all(b.enabled for b in ordered)  # runners remain enabled!

    # pick_best_bot must NEVER pick external runners when native agents are enabled
    assert roster.pick_best_bot("fix python backend bug").bot_id == "systems_principal"
    assert roster.pick_best_bot("audit reliability regression").bot_id == "reliability_auditor"
    assert roster.pick_best_bot("design servo kinematics CAD").bot_id == "robotics_architect"
    assert bot_priority_tier(roster.pick_best_bot("general unclassified task"))[0] == 1

    prompt_text = roster.render_prompt_roster()
    assert prompt_text.index("Native Agents (Tier 1") < prompt_text.index("Runners (Tier 2")

    # 2. /agents and /workers list Tier 1 native agents before Tier 2-3 runners
    rt, store = _make_runtime(tmp_path)
    rt.bot_roster = roster
    rt._is_specialist_free = lambda _bid: True
    hub = _RecordingHub()
    for cmd in ("/agents", "/workers"):
        res = try_slash_command(rt, MAIN_CHAT_SESSION_ID, cmd, 1, hub)
        assert res is not None
        assert "Tier 1" in res["content"] and "systems_principal" in res["content"]
        assert res["content"].index("systems_principal") < res["content"].index("hermes")

    # 3. Workflow slash commands expand into structured execution directives
    for cmd, marker in [
        ("/plan add auth refresh", "[Slash workflow: /plan]"),
        ("/teamwork audit all routes", "[Slash workflow: /teamwork]"),
        ("/swarm refactor parser", "[Slash workflow: /teamwork]"),
        ("/boost optimize SQLite queries", "[Slash workflow: /boost]"),
        ("/grill-me our plugin design", "[Slash workflow: /grill-me]"),
        ("/review", "[Slash workflow: /review]"),
        ("/schedule daily backup at 8am", "[Slash workflow: /schedule]"),
        ("/learn always run ruff before commit", "[Slash workflow: /learn]"),
    ]:
        expanded = expand_workflow_slash_command(cmd)
        assert expanded is not None, f"{cmd} did not expand"
        assert marker in expanded[0]

    # Bare /plan still switches to read-only mode (does not expand)
    assert expand_workflow_slash_command("/plan") is None

    # 4. /goal saves persistent goal AND returns delegate_prompt to drive execution
    store.append_message(MAIN_CHAT_SESSION_ID, "user", "/goal ship full slash parity", metadata={"request_id": "req_goal_1"})
    saved: list[dict] = []

    class _GoalStub:
        def __init__(self, gid: str, title: str) -> None:
            self.goal_id = gid
            self.title = title

        def to_dict(self) -> dict:
            return {"goal_id": self.goal_id, "title": self.title}

    rt.learning = SimpleNamespace(
        upsert_goal=lambda **kw: (saved.append(kw), _GoalStub(kw["goal_id"], kw["title"]))[1],
        list_goals=lambda: [_GoalStub("g_1", "Ship parity")],
    )
    tok = OWNER_SCHEDULE_PROPOSAL_ALLOWED.set(True)
    try:
        goal_res = chat_goal(rt, MAIN_CHAT_SESSION_ID, "/goal ship full slash parity", None)
        assert goal_res is not None
        assert "delegate_prompt" in goal_res
        assert "propose_work_plan" in goal_res["delegate_prompt"]
        assert len(saved) == 1
        list_res = chat_goal(rt, MAIN_CHAT_SESSION_ID, "/goal", None)
        assert list_res is not None and "Ship parity" in list_res["content"]
    finally:
        OWNER_SCHEDULE_PROPOSAL_ALLOWED.reset(tok)

    # 5. Hermes phone commands.catalog exposes all new workflow slash commands AND pairs per category
    cat = chat_read("commands.catalog", {}, "codex:gpt-6-sol", workspace_root=tmp_path)
    for name in ("/goal", "/plan", "/teamwork", "/boost", "/grill-me", "/review", "/schedule", "/learn", "/compact", "/agents"):
        assert name in cat["commands"], f"Missing {name} in phone commands.catalog"
    assert cat["categories"] and all(isinstance(c.get("pairs"), list) and c["pairs"] for c in cat["categories"])

    # 6. Hermes complete.slash accepts `text` and returns `items` + `replace_from`
    state = PhoneBridgeState(tmp_path)
    comp = dispatch_extended_phone_ws_rpc(
        "complete.slash",
        {"text": "/pl"},
        store=store,
        authority=None,
        caller=None,
        state=state,
        workspace_root=tmp_path,
    )
    assert comp is not None and comp["replace_from"] == 0
    assert any(item["text"] == "/plan" and item["kind"] == "command" for item in comp["items"])

    # 7. Phone WS slash.exec & command.dispatch match exact Hermes desktop/iOS wire contract:
    #    - Hermes strips leading "/" in slash.exec (e.g. "agents", "goal status", "teamwork audit routes")
    #    - Hermes sends `name` (without "/") and `arg` (singular) in command.dispatch
    #    - Instant commands return `type: "exec"` + `output`; workflow turns return `type: "send"` + `message` + `display`
    slash_agents = dispatch_extended_phone_ws_rpc(
        "slash.exec",
        {"command": "agents", "session_id": MAIN_CHAT_SESSION_ID},
        store=store,
        authority=None,
        caller=None,
        state=state,
        workspace_root=tmp_path,
        runtime=rt,
    )
    assert slash_agents is not None and slash_agents["ok"] is True and slash_agents["type"] == "exec"
    assert "systems_principal" in slash_agents["output"]
    assert slash_agents["output"].index("systems_principal") < slash_agents["output"].index("hermes")

    slash_goal_status = dispatch_extended_phone_ws_rpc(
        "slash.exec",
        {"command": "goal status", "session_id": MAIN_CHAT_SESSION_ID},
        store=store,
        authority=None,
        caller=None,
        state=state,
        workspace_root=tmp_path,
        runtime=rt,
    )
    assert slash_goal_status is not None and slash_goal_status["ok"] is True and slash_goal_status["type"] == "exec"
    assert "Ship parity" in slash_goal_status["output"]

    cmd_team = dispatch_extended_phone_ws_rpc(
        "command.dispatch",
        {"name": "teamwork", "arg": "audit gateway routes", "session_id": MAIN_CHAT_SESSION_ID},
        store=store,
        authority=None,
        caller=None,
        state=state,
        workspace_root=tmp_path,
        runtime=rt,
    )
    assert cmd_team is not None and cmd_team["ok"] is True and cmd_team["type"] == "send"
    assert cmd_team["message"] == "/teamwork audit gateway routes"
    assert cmd_team["display"] == "/teamwork audit gateway routes"

    slash_goal = dispatch_extended_phone_ws_rpc(
        "slash.exec",
        {"command": "goal finish phase 0", "session_id": MAIN_CHAT_SESSION_ID},
        store=store,
        authority=None,
        caller=None,
        state=state,
        workspace_root=tmp_path,
        runtime=rt,
    )
    assert slash_goal is not None and slash_goal["ok"] is True and slash_goal["type"] == "send"
    assert slash_goal["message"] == "/goal finish phase 0"

    slash_plan = dispatch_extended_phone_ws_rpc(
        "slash.exec",
        {"command": "plan build caching layer", "session_id": MAIN_CHAT_SESSION_ID},
        store=store,
        authority=None,
        caller=None,
        state=state,
        workspace_root=tmp_path,
        runtime=rt,
    )
    assert slash_plan is not None and slash_plan["ok"] is True and slash_plan["type"] == "send"
    assert slash_plan["message"] == "/plan build caching layer"

    # Phone owner turn (OWNER_SCHEDULE_PROPOSAL_ALLOWED=False) still expands /goal into delegate_prompt
    tok_phone = OWNER_SCHEDULE_PROPOSAL_ALLOWED.set(False)
    try:
        phone_goal = chat_goal(rt, MAIN_CHAT_SESSION_ID, "/goal finish phase 0", None)
        assert phone_goal is not None and "delegate_prompt" in phone_goal
    finally:
        OWNER_SCHEDULE_PROPOSAL_ALLOWED.reset(tok_phone)


def test_inline_slash_anywhere_skills_and_goal_harness_auto_continue(tmp_path: Path) -> None:
    from jaeger_gateway.runtime_modules.slash_commands import extract_inline_slash_commands
    from jaeger_loop import AgentLoop, AgentMode, PlanModeMiddleware
    from jaeger_contracts import ToolResult

    # 1. Inline slash commands work at START, MIDDLE, and END — and ignore paths, URLs, and code spans!
    skill_dir = tmp_path / ".agents" / "skills" / "deploy-check"
    skill_dir.mkdir(parents=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text("# Deploy Check\nAlways verify health and rollback plan before shipping.", encoding="utf-8")
    skills_map = {"deploy-check": {"name": "deploy-check", "path": str(skill_md)}}

    mid = extract_inline_slash_commands(
        "Refactor src/plan/auth.py and https://example.com/review please /boost /goal until tests pass using /deploy-check",
        available_skills=skills_map,
    )
    assert mid is not None
    assert mid["workflows"] == ("/boost", "/goal")
    assert mid["goal_mode"] is True
    assert mid["elevate_effort"] is True
    assert mid["boost_budget"] is True
    assert mid["read_only_turn"] is False
    assert "src/plan/auth.py" in mid["cleaned_prompt"]
    assert "https://example.com/review" in mid["cleaned_prompt"]
    assert "/boost" not in mid["cleaned_prompt"]
    assert "/goal" not in mid["cleaned_prompt"]
    assert "/deploy-check" not in mid["cleaned_prompt"]
    assert "Always verify health and rollback plan before shipping." in mid["directive"]

    # Code-quoted slash tokens and plain filesystem paths must NOT trigger workflows
    assert extract_inline_slash_commands("Inspect `/Users/demo/plan` and `src/goal/x.py`", available_skills=skills_map) is None
    assert extract_inline_slash_commands("Read /Users/matthewjenkins/plan.md please", available_skills=skills_map) is None

    # /plan anywhere in prompt sets read_only_turn=True + plan_review_only=True + extra_allowed_tools={"propose_work_plan", "ask_user"}
    inline_plan = extract_inline_slash_commands("Add caching to the session repo /plan")
    assert inline_plan is not None
    assert inline_plan["workflows"] == ("/plan",)
    assert inline_plan["read_only_turn"] is True
    assert inline_plan["plan_review_only"] is True
    assert "propose_work_plan" in inline_plan["extra_allowed_tools"]
    assert inline_plan["cleaned_prompt"] == "Add caching to the session repo"

    # 2. PlanModeMiddleware blocks mutating tools during /plan while allowing propose_work_plan & read-only tools
    mw = PlanModeMiddleware(
        is_read_only=lambda name: name == "read_file",
        mode_getter=lambda: AgentMode.PLAN,
        extra_allowed_tools=inline_plan["extra_allowed_tools"],
    )
    blocked = mw.on_tool_call(None, "write_file", {}, lambda n, a: ToolResult(tool_name=n, ok=True, output="ok"))
    assert blocked.ok is False and "Blocked in PLAN mode" in (blocked.error or "")
    allowed = mw.on_tool_call(None, "propose_work_plan", {}, lambda n, a: ToolResult(tool_name=n, ok=True, output="saved"))
    assert allowed.ok is True and allowed.output == "saved"

    # 3. AgentLoop goal_mode auto-continues when model defers instead of executing
    class _FakeTools:
        def list_tools(self):
            return [{"name": "shell", "description": "run", "parameters": {"type": "object", "properties": {}}}]

        def execute(self, name: str, arguments: dict):
            return ToolResult(tool_name=name, ok=True, output="tests passed: 10/10")

        def is_read_only(self, name: str) -> bool:
            return False

    class _DeferThenExecuteModel:
        name = "test-model"
        model_id = "test:model"

        def __init__(self) -> None:
            self.calls = 0

        def complete(self, messages, tools=None, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return {"content": "Here is my plan. Would you like me to proceed with implementing it?"}
            if self.calls == 2:
                return {"content": "", "tool_calls": [{"id": "c1", "name": "shell", "arguments": {}}]}
            return {"content": "Implemented and verified: tests passed 10/10."}

    emitted: list[str] = []

    class _Events:
        def publish(self, name: str, payload: dict, *, session_id: str | None = None) -> None:
            emitted.append(name)

    loop = AgentLoop(
        model=_DeferThenExecuteModel(),
        tools=_FakeTools(),
        events=_Events(),
        session_id="sess_goal_test",
        workspace=tmp_path,
        progressive_tools=False,
    )
    res = loop.run_turn("Build feature /goal", max_steps=6, goal_mode=True)
    assert "turn.goal_continue" in emitted
    assert res["verdict"] == "complete"
    assert "10/10" in res["content"]
    assert len(res["tool_calls"]) == 1

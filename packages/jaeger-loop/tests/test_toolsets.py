"""Unit tests for ACI DomainToolsetRouter and AgentLoop <=24 schema pre-promotion."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop, DomainToolsetRouter


class _FakeModel:
    name = "fake-model"
    model_id = "fake-model"

    def __init__(self) -> None:
        self.seen_tool_names: list[list[str]] = []

    def complete(self, messages: Sequence[Mapping[str, Any]], *, tools: Sequence[Mapping[str, Any]] = (), **kwargs: Any) -> Mapping[str, Any]:
        self.seen_tool_names.append([str(t["name"]) for t in tools])
        return {"content": "done", "tool_calls": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


class _FakeToolPort:
    def __init__(self, names: list[str]) -> None:
        self._tools = [{"name": n, "description": f"Tool {n}", "parameters": {"type": "object"}} for n in names]

    def list_tools(self) -> list[dict[str, Any]]:
        return list(self._tools)

    def invoke(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        return ToolResult(ok=True, output="ok")


def test_agent_loop_pre_promotes_routed_domain_tools_under_24_schema_cap() -> None:
    catalog = [
        "self_health", "memory_recall", "memory_remember", "web_search", "web_fetch",
        "tool_search", "tool_describe", "tool_call",
        "desk_light", "homekit_set", "homekit_list", "homekit_rooms",
        "droid_look", "droid_act", "identify_room_people", "remember_person",
        "apple_mail", "apple_calendar", "apple_contacts", "apple_music",
        "read_file", "edit_file", "shell", "index_workspace", "search_workspace",
        "audio_output", "open_in_browser", "send_chat_media",
        *[f"mcp_plugin_{i}" for i in range(120)],
    ]
    model = _FakeModel()
    loop = AgentLoop(
        model=model,
        tools=_FakeToolPort(catalog),
        progressive_tools=True,
        toolset_router=DomainToolsetRouter(),
        max_active_tools=24,
        system_prompt="Core prompt.",
    )

    loop.run_turn("Turn on the Nanoleaf ceiling lights in the bedroom")
    first_turn_tools = model.seen_tool_names[-1]
    assert len(first_turn_tools) <= 24
    assert "homekit_set" in first_turn_tools and "desk_light" in first_turn_tools
    assert "tool_search" in first_turn_tools

    loop.run_turn("What do you see through your camera right now?")
    second_turn_tools = model.seen_tool_names[-1]
    assert len(second_turn_tools) <= 24
    assert "droid_look" in second_turn_tools and "droid_act" in second_turn_tools

    loop.run_turn("Check my unread Apple Mail and Calendar")
    third_turn_tools = model.seen_tool_names[-1]
    assert len(third_turn_tools) <= 24
    assert "apple_mail" in third_turn_tools and "apple_calendar" in third_turn_tools

    loop.run_turn("Report the portability marker from the supplied workspace sample.")
    fourth_turn_tools = model.seen_tool_names[-1]
    assert len(fourth_turn_tools) <= 24
    assert "read_file" in fourth_turn_tools and "edit_file" in fourth_turn_tools


def test_interactive_commands_keep_terminal_controls_and_tool_discovery_available():
    from jaeger_loop.toolsets import DEFAULT_DOMAIN_TOOLSETS

    controls = {"pty_start", "pty_read", "pty_send", "pty_stop"}
    discovery = {"tool_search", "tool_describe", "tool_call"}
    catalog = list(dict.fromkeys([name for domain in DEFAULT_DOMAIN_TOOLSETS for name in domain.exact_tools]))
    catalog.extend([*sorted(controls), *[f"git_extra_{i}" for i in range(40)]])
    router = DomainToolsetRouter()
    for prompt in (
        "Run the Python setup.py wizard interactively. Type my input when it prompts.",
        "Start a local web server for this workspace and keep it running while I check the page.",
        "Read the next prompt from the PTY and send the answer.",
        "Run the CLI in an interactive terminal. Wait for my next answer.",
        "Use the managed process tools to stop the background server.",
    ):
        plan = router.select(prompt, available_tools=catalog)
        assert controls | discovery <= set(plan.active_tools)
        assert len(plan.active_tools) <= 24
        assert not (set(plan.active_tools) & set(plan.deferred_tools))
        limited = router.select(prompt, available_tools=discovery)
        assert set(limited.active_tools) == discovery
    for prompt in ("Summarize the article.", "Make a background gradient.", "Read helpers.py and review its code."):
        assert controls.isdisjoint(router.select(prompt, available_tools=catalog).active_tools)


def test_fileless_repair_and_delegation_still_find_required_schemas():
    router = DomainToolsetRouter()
    project = {"read_file", "glob", "shell", "edit_file"}
    coordination = {"delegate_task", "message_subagent", "delegate_status"}
    catalog = sorted(project | coordination | {"web_search", "tool_search", "ask_user"})
    for text in (
        "The suite is failing. Locate the implementation and correct the bug.",
        "Fix the failing tests, leave the tests untouched and run the suite.",
        "Run the test suite and debug the error.",
        "Inspect the code to fix the production parser without changing tests.",
    ):
        assert project <= set(router.select(text, available_tools=catalog).active_tools)
    for text in (
        "Delegate implementation and independently verify the patch.",
        "Use two workers to review this project.",
        "Ask a subagent to check the changes.",
        "Give the reviewer a new instruction and check worker progress.",
    ):
        assert coordination <= set(router.select(text, available_tools=catalog).active_tools)


def test_ambiguous_engineering_and_general_prompts_always_keep_core_workspace_tools():
    """Phase 6A: ambiguous app-build, debug, and open-ended prompts must never start tool-starved."""
    router = DomainToolsetRouter()
    core = {"read_file", "write_file", "edit_file", "shell", "glob", "search_files", "web_search", "web_fetch"}
    catalog = sorted(
        core
        | {
            "apply_patch", "code_diagnostics", "browser_verify_local",
            "search_workspace_skills", "load_workspace_skill", "delegate_task",
            "ask_user", "self_health", "memory_recall", "memory_remember",
            "tool_search", "tool_describe", "tool_call",
            "homekit_set", "droid_look", "apple_mail",
        }
    )
    for text in (
        "Build me a sleek personal finance tracker web app with SQLite and React",
        "Research the latest Tauri v2 IPC patterns and scaffold a minimal prototype",
        "Why is my server slow? Investigate and optimize it.",
        "Make a polished landing page for my robotics company",
        "Review my work and tell me what is wrong with the architecture",
        "Can you help me organize my project and clean up technical debt?",
    ):
        plan = router.select(text, available_tools=catalog)
        assert "coding_workspace" in plan.domains
        assert core <= set(plan.active_tools)
        assert len(plan.active_tools) <= 24

    # Even a completely general prompt gets core engineering primitives in core_chat backfill
    general = router.select("Let's plan our approach before editing anything", available_tools=catalog)
    assert {"read_file", "edit_file", "shell", "web_search"} <= set(general.active_tools)
    assert len(general.active_tools) <= 24


def test_mcp_and_newly_wired_domains_auto_promote_under_24_cap():
    router = DomainToolsetRouter()
    catalog = [
        "tool_search", "tool_describe", "tool_call", "self_health", "ask_user",
        "read_file", "write_file", "edit_file", "shell", "web_search", "web_fetch",
        "inspect_image", "supervised_browser", "browser_verify_local",
        "mcp__chrome-devtools__navigate_page", "mcp__chrome-devtools__take_snapshot",
        "mcp__chrome-devtools__list_console_messages", "mcp__chrome-devtools__click",
        "deep_research", "knowledge_search", "cognition_graph", "commitments_list",
        "mcp__context7__resolve-library-id", "mcp__context7__query-docs",
        "mcp__shared-brain__search", "mcp__shared-brain__write",
        "mail_steward", "mail_list", "quick_reminder", "finance_overview",
        "workflow_create", "extension_list", "model_roundtable", "mcp__jaeger-verify__check",
        "workspace_get_ui_context", "workspace_open_file",
    ]
    for prompt in (
        "Open localhost:33418 in chrome-devtools and inspect console errors",
        "Take a DOM snapshot of the live web page using Playwright browser automation",
        "Use supervised_browser to inspect network requests on the live UI",
    ):
        plan = router.select(prompt, available_tools=catalog)
        assert "browser_devtools" in plan.domains
        assert {"mcp__chrome-devtools__navigate_page", "mcp__chrome-devtools__take_snapshot"} <= set(plan.active_tools)
        assert len(plan.active_tools) <= 24

    for prompt in (
        "Use context7 to look up the latest React library docs",
        "Check shared-brain and cognition_graph for our open commitments",
        "Run deep_research and check the owner timeline and decision digest",
    ):
        plan = router.select(prompt, available_tools=catalog)
        assert "research_knowledge" in plan.domains
        assert {"deep_research", "mcp__context7__query-docs", "mcp__shared-brain__search"} <= set(plan.active_tools)
        assert len(plan.active_tools) <= 24

    for prompt in (
        "Use mail_steward to triage my inbox and set a quick_reminder",
        "Check my finances and finance_overview",
        "Triage my unread email and check reminders",
    ):
        plan = router.select(prompt, available_tools=catalog)
        assert "apple_pim" in plan.domains
        assert {"mail_steward", "quick_reminder"} <= set(plan.active_tools)
        assert len(plan.active_tools) <= 24

    for prompt in (
        "Run a model_roundtable to compare models and check model_telemetry",
        "List custom workspace extensions and workflow_create status",
        "Run jaeger-verify check on this build",
    ):
        plan = router.select(prompt, available_tools=catalog)
        assert "workflows_and_extensions" in plan.domains
        assert {"workflow_create", "extension_list", "model_roundtable", "mcp__jaeger-verify__check"} <= set(plan.active_tools)
        assert len(plan.active_tools) <= 24

    for prompt in (
        "Inspect this screenshot PNG and tell me what's broken",
        "What is in this image attachment?",
        "Call inspect_image on out/preview.png",
    ):
        plan = router.select(prompt, available_tools=catalog)
        assert "inspect_image" in plan.active_tools
        assert len(plan.active_tools) <= 24


def test_project_plan_request_activates_work_plan_tools_under_24_cap() -> None:
    from jaeger_loop.toolsets import DEFAULT_DOMAIN_TOOLSETS

    names: list[str] = []
    for domain in DEFAULT_DOMAIN_TOOLSETS:
        names.extend(domain.exact_tools)
    available = list(dict.fromkeys(names))
    router = DomainToolsetRouter()
    plan = router.select(
        "Create a multi-step project plan for the website project",
        available_tools=available,
    )
    assert len(plan.active_tools) <= 24
    for name in ("propose_work_plan", "task_board_list", "task_board_update"):
        assert name in plan.active_tools
    hello = router.select("hello there", available_tools=available)
    assert "propose_work_plan" not in hello.active_tools


def test_group_history_request_prioritizes_only_available_recall():
    router = DomainToolsetRouter()
    tools = ['tool_search', 'tool_describe', 'tool_call', 'self_health', 'ask_user', 'read_file', 'shell']
    prompt = 'can u fix the stuff from the group chat'
    limited = router.select(prompt, available_tools=tools, max_active=6)
    assert 'channel_recall' not in limited.active_tools
    tools.append('channel_recall')
    plan = router.select(prompt, available_tools=tools, max_active=6)
    assert 'channel_recall' in plan.active_tools
    assert len(plan.active_tools) == 6
    unrelated = router.select('fix the build', available_tools=tools, max_active=6)
    assert 'channel_recall' not in unrelated.active_tools


def test_named_sidebar_tool_promotes_the_browser_schema() -> None:
    catalog = ["tool_search", "tool_call", "tool_describe", "open_in_browser", "supervised_browser"]
    plan = DomainToolsetRouter().select(
        "Use open_in_browser once with target sidebar for http://127.0.0.1:8080/ and finish.",
        available_tools=catalog,
    )
    assert "browser_devtools" in plan.domains
    assert "open_in_browser" in plan.active_tools

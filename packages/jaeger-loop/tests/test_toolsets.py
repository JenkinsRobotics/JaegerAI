"""Unit tests for ACI DomainToolsetRouter and AgentLoop <=24 schema pre-promotion."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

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

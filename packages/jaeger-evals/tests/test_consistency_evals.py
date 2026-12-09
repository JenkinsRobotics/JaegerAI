"""Unit tests for the 60-case behavioral consistency eval harness."""

from __future__ import annotations

from jaeger_evals import (
    default_consistency_cases,
    estimate_prompt_tokens,
    evaluate_routing_consistency,
    find_hidden_prompt_tools,
)


def test_consistency_harness_has_60_cases_and_detects_hidden_tools() -> None:
    cases = default_consistency_cases()
    assert len(cases) == 60
    assert len({c.intent for c in cases}) == 20
    assert estimate_prompt_tokens("hello world") >= 2

    all_tools = ["read_file", "send_chat_media", "persistent_goals", "self_health"]
    active = ["read_file", "self_health"]
    hidden = find_hidden_prompt_tools(
        "Always call `send_chat_media` and `persistent_goals` after `read_file`.",
        active,
        all_tools,
    )
    assert hidden == ["persistent_goals", "send_chat_media"]

    # Failing router reports exact failures cleanly
    bad_report = evaluate_routing_consistency(
        lambda _p: {"domains": ("core_chat",), "active_tools": ("self_health",), "prompt_block": "Use `send_chat_media`"},
        cases=cases[:3],
        all_registered_tools=all_tools,
        max_active_tools_budget=24,
    )
    assert bad_report.passed == 0 and bad_report.total == 3
    assert "send_chat_media" in bad_report.failures[0].hidden_prompt_tools

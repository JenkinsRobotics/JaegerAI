"""Check the exact tool visibility and instructions available to the lead."""

import pytest
from jaeger_gateway.prompt_composer import compose_domain_prompt
from jaeger_loop.toolsets import DomainToolsetRouter

TOOLS = ("delegate_task", "delegate_status", "message_subagent", "read_file", "shell")


@pytest.mark.parametrize(
    "prompt",
    [
        "Let your agents work on the migration while we talk.",
        "Dispatch a worker to investigate the build.",
        "Have a specialist review the patch in the background.",
        "Ask a subagent to inspect the tests.",
    ],
)
def test_background_dispatch_keeps_lead_available(prompt):
    plan = DomainToolsetRouter().select(prompt, available_tools=TOOLS)
    assert set(TOOLS[:3]) <= set(plan.active_tools)
    instructions = compose_domain_prompt(plan.domains, active_tools=plan.active_tools)
    assert "in the background" in instructions and "exact roster ID" in instructions
    assert "stay available" in instructions
    assert "duplicate" in instructions and "poll" in instructions
    assert "independent checks" in instructions


def test_no_direction_to_dispatch_without_permission_or_for_ordinary_chat():
    plan = DomainToolsetRouter().select(
        "Good morning, how are you?", available_tools=TOOLS
    )
    assert "delegate_task" not in plan.active_tools
    for allowed in ((), ("read_file",)):
        assert "delegate_task" not in compose_domain_prompt(
            ("delegation",), active_tools=allowed
        )


def test_model_dispatch_returns_immediately_with_the_named_specialist():
    from unittest.mock import Mock

    from jaeger_gateway.sse_middleware import _TRUSTED_SUPERVISED_SESSION
    from jaeger_gateway.tools.tools_orchestration_schedule import (
        register_orchestration_schedule_tools,
    )

    registered = {}
    runtime = Mock(
        _delegate_task=lambda **kwargs: kwargs, _delegate_status=lambda **kwargs: kwargs
    )

    def capture(name, description, schema, handler, **kwargs):
        registered[name] = (description, schema, handler)

    register_orchestration_schedule_tools(runtime, capture)
    description, schema, delegate = registered["delegate_task"]
    _, status_schema, status = registered["delegate_status"]
    assert not {"wait", "timeout_s"}.intersection(status_schema["properties"])
    fields = schema["properties"]
    assert "wait" not in fields and "timeout_s" not in fields
    assert "default" not in fields["role"]
    assert "specialist ID" in fields["role"]["description"]
    assert "background" in description
    # Old transcripts may still contain a request to block the lead.
    request = {
        "task": "Review",
        "role": "editor",
        "read_only": True,
        "wait": True,
        "timeout_s": 12,
    }
    token = _TRUSTED_SUPERVISED_SESSION.set("chat")
    try:
        args = delegate(request)
        assert not status({"agent_id": "job"})["wait"]
        assert not status({"wait": True})["wait"]
        assert status({"agent_id": "job", "wait": True})["wait"]
    finally:
        _TRUSTED_SUPERVISED_SESSION.reset(token)
    assert args["role"] == "editor" and args["read_only"] and args["wait"] is False
    direct = delegate(request)
    assert direct["wait"] and direct["timeout_s"] == 12
    assert status({"agent_id": "job", "wait": True})["wait"]
    assert not delegate({"task": "Review"})["role"]

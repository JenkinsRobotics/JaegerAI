"""Equivalent provider proposals must go through the same call and replay checks."""

import json

import pytest
from jaeger_loop.tool_calls import normalize_tool_calls
from jaeger_models.structured_tools import extract_structured_tool_calls_with_error

ARGS = {"path": "sample.txt"}
CANONICAL = {"id": "one", "name": "read_file", "arguments": ARGS}


def normalize(item, used=None, issued=None):
    return normalize_tool_calls(
        [item], step=1, used_ids=set() if used is None else used,
        issued_ids=set() if issued is None else issued, allow_repair=False,
    )


@pytest.mark.parametrize("item", [
    CANONICAL,
    {"id": "one", "function": {"name": "read_file", "arguments": json.dumps(ARGS)}},
    {"id": "item", "type": "function_call", "call_id": "one", "name": "read_file", "arguments": json.dumps(ARGS)},
    {"functionCall": {"id": "one", "name": "read_file", "args": ARGS}},
    {"function_call": {"id": "one", "name": "read_file", "args": ARGS}},
    {"type": "tool_use", "id": "one", "name": "read_file", "input": ARGS},
])
def test_provider_proposals_share_identity_and_replay_defense(item):
    used, issued = set(), set()
    assert normalize(item, used, issued) == ([CANONICAL], {})
    assert normalize(CANONICAL, used, issued)[1]
    block = "<jaeger_tool_calls>" + json.dumps([item]) + "</jaeger_tool_calls>"
    assert extract_structured_tool_calls_with_error(block, allowed_names={"read_file"}) == ("", [CANONICAL], None)


@pytest.mark.parametrize("item", [
    {**CANONICAL, "args": {"path": "other"}},
    {**CANONICAL, "functionCall": {"name": "write_file", "args": {}}},
    {"type": "tool_use", "name": "write_file", "input": None},
])
def test_ambiguous_or_incomplete_calls_cannot_execute(item):
    assert normalize(item)[1]
    block = "<jaeger_tool_calls>" + json.dumps([CANONICAL, item]) + "</jaeger_tool_calls>"
    _, calls, error = extract_structured_tool_calls_with_error(block, allowed_names={"read_file", "write_file"})
    assert error and not calls

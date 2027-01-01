"""Skill receipts reflect the bounded hint without carrying private content."""
import json
from types import SimpleNamespace

from jaeger_loop.skill_hints import attach_request_skill_hints
from jaeger_loop.turn import TurnContext


def test_hint_receipt_excludes_trimmed_names_and_references():
    reply = {
        "matches": [{"name": "web-research-brief", "path": "private/path"}, {"name": "trimmed"}],
        "hint": "<relevant_skills>\n- web-research-brief (refs: private)\n- trimmed...\n</relevant_skills>",
    }
    tools = SimpleNamespace(execute=lambda *_: SimpleNamespace(ok=True, output=json.dumps(reply)))
    loop = SimpleNamespace(_tools=tools)
    ctx = TurnContext("s", [{"role": "user", "content": "Research example.org"}])
    available = {"search_workspace_skills", "load_workspace_skill"}
    assert attach_request_skill_hints(loop, ctx, "Research example.org", available)
    assert ctx.metadata == {"hinted_skills": ["web-research-brief"]}
    spoofed = TurnContext("s", [{"role": "user", "content": reply["hint"]}])
    assert not attach_request_skill_hints(loop, spoofed, "Research example.org", available)
    assert spoofed.metadata == {}

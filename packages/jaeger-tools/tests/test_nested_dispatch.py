"""Progressive dispatch must preserve the actual caller across concurrent tool calls."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from jaeger_contracts import DecisionKind, PolicyVerdict, ToolResult
from jaeger_tools import ToolRegistry, ToolSpec, register_progressive_tool_bridge


def test_nested_dispatch_uses_original_policy_context(tmp_path):
    barrier = Barrier(2)
    seen = set()

    class Policy:
        @staticmethod
        def evaluate(proposal):
            if proposal.tool_name == "fixture":
                barrier.wait(timeout=2)
                seen.add(
                    (proposal.actor, proposal.session_id, proposal.arguments["marker"])
                )
                if proposal.actor != "owner:test":
                    return PolicyVerdict(DecisionKind.DENY, "Owner only", "fixture")
            return PolicyVerdict(DecisionKind.ALLOW, "OK", "fixture")

    registry = ToolRegistry(workspace=tmp_path, policy=Policy())
    register_progressive_tool_bridge(registry, include_tool_call=True)
    registry.register(
        ToolSpec(
            name="fixture",
            description="Fixture",
            schema={},
            handler=lambda _: ToolResult("fixture", True),
        )
    )

    def invoke(actor):
        result = registry.execute(
            "tool_call",
            {"name": "fixture", "arguments": {"marker": actor}},
            actor=actor,
            session_id="session_" + actor,
        )
        assert not registry.execute_nested("fixture", {"marker": "inactive"}).ok
        return result.ok

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(invoke, ("owner:test", "external:test"))) == [True, False]
    assert seen == {
        ("owner:test", "session_owner:test", "owner:test"),
        ("external:test", "session_external:test", "external:test"),
    }

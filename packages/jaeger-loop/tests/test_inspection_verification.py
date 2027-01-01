"""Reading source code alone cannot satisfy a request to run a suite."""

import pytest
from jaeger_loop.convergence import TaskConvergenceController


def inspected(prompt):
    controller = TaskConvergenceController(prompt)
    controller.record_tool_result("read_file", {"path": "test_calc.py"})
    return controller


@pytest.mark.parametrize("request_text", ["Run the focused tests.", "Please run targeted unit tests and report."])
def test_prompt_once_for_requested_execution_even_without_edits(request_text):
    controller = inspected(request_text)
    assert "shell" in controller.maybe_finish_nudge(verify_edits=False)
    assert controller.maybe_finish_nudge(verify_edits=False) is None


@pytest.mark.parametrize("prompt", [
    "Explain how to run the tests.",
    "Do not run the tests.",
    "Inspect the tests without running them.",
    "Review the changes.",
])
def test_no_unsolicited_execution(prompt):
    assert inspected(prompt).maybe_finish_nudge() is None


def test_no_replay_after_attempt_or_if_shell_is_unavailable():
    controller = inspected("Investigate and run the focused tests.")
    assert controller.maybe_finish_nudge(has_verify_tool=False) is None
    controller.record_tool_result("shell", {"command": "python3 -m unittest"}, ok=False, returncode=1)
    assert controller.maybe_finish_nudge() is None


@pytest.mark.parametrize(("text", "tools", "expected"), [
    ("Investigate and run the focused tests.", {"shell"}, True),
    ("Run tests.", {"read_file"}, False),
    ("Do not run tests.", {"shell"}, False),
    ("Explain how to run tests.", {"shell"}, False),
])
def test_direct_execution_promotes_only_available_shell(text, tools, expected):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from jaeger_loop.verification_hints import attach_proof_hints

    loop = Mock()
    ctx = SimpleNamespace(messages=[{"role": "user", "content": text}])
    attach_proof_hints(loop, ctx, inspected(text).evidence, tools, text)
    assert loop._promote_tools.called == expected
    assert ("no:cacheprovider" in ctx.messages[0]["content"]) == expected


def test_edit_after_inspection_keeps_the_grouped_check_plan():
    controller = inspected("Fix the calculation and run the tests.")
    hint = controller.record_tool_result("write_file", {"path": "calc.py", "content": "x = 1"})
    assert hint and "one test run" in hint
    assert controller.record_tool_result("write_file", {"path": "calc.py", "content": "x = 2"}) is None


@pytest.mark.parametrize(("command", "code", "output", "verified"), [
    ("echo passed", 0, "1 passed", False),
    ("pytest", None, "", False),
    ("pytest", False, "1 passed", False),
    ("python3 -m unittest", 0, "-" * 70 + "\nRan 0 tests in 0.001s\n\nOK", False),
    ("python3 -m unittest", 0, "-" * 70 + "\nRan 1 test in 0.001s\n\nOK", True),
    ("pytest -q", 0, "1 passed", True),
])
def test_claim_requires_test_evidence(command, code, output, verified):
    from jaeger_loop.verification_receipt import TurnVerificationReceipt

    receipt = TurnVerificationReceipt()
    receipt.record_tool("shell", {"command": command}, ok=True, returncode=code, output=output)
    assert receipt.unit_tests_passed == verified
    assert receipt.unsupported_pass("All tests passed.") != verified
    assert not receipt.unsupported_pass("Tests did not pass.")


def test_filename_listing_cannot_establish_test_success(tmp_path):
    from jaeger_contracts import ToolResult
    from jaeger_loop import AgentLoop
    from jaeger_models import CallableModel

    class Files:
        def list_tools(self):
            return [{"name": "glob", "read_only": True}]

        def execute(self, name, arguments):
            return ToolResult(name, True, "test_calc.py")

    def respond(messages, _):
        if any(m["role"] == "tool" for m in messages):
            return {"content": "The suite passed. 2 passed."}
        return {"tool_calls": [{"id": "list", "name": "glob", "arguments": {"pattern": "*"}}]}

    loop = AgentLoop(model=CallableModel("fixture/claim", respond), tools=Files(), workspace=tmp_path)
    result = loop.run_turn("Investigate and run the focused tests.")
    assert result["verdict"] == "incomplete"
    assert "unverified" in result["content"]
    assert "2 passed" not in result["content"]

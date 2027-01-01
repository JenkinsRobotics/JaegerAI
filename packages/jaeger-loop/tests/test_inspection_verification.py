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

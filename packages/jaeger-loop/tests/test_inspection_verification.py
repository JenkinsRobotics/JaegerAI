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

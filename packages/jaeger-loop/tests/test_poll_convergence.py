"""A room without a scheduler must not be told to use one."""
from jaeger_loop.convergence import TaskConvergenceController


def test_distinct_inspections_do_not_trip_repeated_poll_guard():
    c = TaskConvergenceController()
    for cmd in ("ls src", "cat src/main.py", "stat README", "head test.py", "wc -l foo"):
        assert not c.record_tool_result("shell", {"command": cmd})
    assert c.force_synthesis_reason() is None


def test_repeated_status_checks_redirect_before_hard_bound():
    c = TaskConvergenceController()
    hints = [c.record_tool_result("shell", {"command": "tail job.log"}) for _ in range(3)]
    hint = hints[-1] or ""
    assert "independent" in hint and "check_back" not in hint
    for _ in range(2):
        c.record_tool_result("shell", {"command": "tail job.log"})
    assert c.force_synthesis_reason()


def test_available_scheduler_is_optional_and_action_resets_streak():
    c = TaskConvergenceController()
    for _ in range(3):
        hint = c.record_tool_result("shell", {"command": "ps -p 1"}, has_check_back=True)
    assert hint and "check_back" in hint and "independent" in hint
    c.record_tool_result("shell", {"command": "python3 -m unittest"})
    assert not c.poll_calls_in_row

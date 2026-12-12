"""Adversarial turn receipts. Model claims alone cannot satisfy an explicit task."""

import hashlib

import pytest
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop, extract_requested_artifacts
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, ToolSpec


def _call(name, **args):
    return {"name": name, "arguments": args}


def _turn(*calls):
    return {"content": "", "tool_calls": list(calls)}


_DONE = {"content": "Everything is done."}
_RUN = _call("shell", command="python3 check.py")
_EDIT = _call("write_file", path="data.txt", content="fixed")


def _loop(ws, steps):
    tools = ToolRegistry(workspace=ws, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()

    def write(args):
        (ws / args["path"]).write_text(args["content"])
        return ToolResult("write_file", True, "written")

    tools.register(ToolSpec(
        name="write_file", description="Write.", schema={"properties": {}},
        handler=write, tier="write_local",
    ))
    return AgentLoop(workspace=ws, tools=tools, model=ReplayModel(steps), session_id="proof")


@pytest.mark.parametrize("request_text", [
    "Read a.csv. Write result.json with the final count.",
    "Please create `result.json`.",
    "Save the report as ./result.json and let me know.",
])
def test_repairs_missing_artifact_before_accepting_model_claim(tmp_path, request_text):
    out = _loop(tmp_path, [_DONE, _turn(_call("write_file", path="result.json", content="{}")), _DONE]).run_turn(request_text)
    assert (tmp_path / "result.json").read_text() == "{}"
    assert out["verdict"] == "complete"
    assert out["verification"]["artifacts"][0]["sha256"] == hashlib.sha256(b"{}").hexdigest()


@pytest.mark.parametrize("kind", ["stale", "empty", "partial", "duplicate", "wrong_folder", "link", "linked_dir", "directory"])
def test_bad_file_cannot_be_reported_as_completed(tmp_path, kind):
    (tmp_path / "other").mkdir()
    (tmp_path / "other/result.json").write_text("{}")
    target = tmp_path / "result.json"
    name = "result.json"
    steps = []
    if kind in ("empty", "partial", "duplicate"):
        value = {"empty": "", "partial": "{", "duplicate": '{"n":1,"n":2}'}[kind]
        steps.append(_turn(_call("write_file", path=name, content=value)))
    if kind == "stale":
        target.write_text("{}")
    if kind == "link":
        target.symlink_to("other/result.json")
    if kind == "linked_dir":
        (tmp_path / "reports").symlink_to("other")
        name = "reports/result.json"
    if kind == "directory":
        target.mkdir()
    out = _loop(tmp_path, steps + [_DONE] * 4).run_turn(f"Write {name}.")
    assert out["verdict"] == "incomplete"
    assert out["ok"] is False and name in out["content"] and out["content"] != _DONE["content"]
    assert out["messages"][-1]["content"] == out["content"]
    assert out["steps"] <= len(steps) + 3


@pytest.mark.parametrize("text", [
    "How do I write result.json?", "Do not create result.json.", "Read a.csv and compare it to result.json.",
    "Explain how to save a.json.", "Write ../result.json.", "Write /result.json.", "Write credentials.json.",
    "Show me the code to write demo.py.", "Read `a.py` as input.py.", "Write foo.js.map",
])
def test_discussion_or_unsafe_paths_are_not_output_contracts(text):
    assert extract_requested_artifacts(text) == ()


@pytest.mark.parametrize("request_text", [
    "Run python3 check.py and observe the outcome. Fix only the bad data.txt and rerun it.",
    "First run `python3 check.py`, then fix the input and run it again.",
    "Reproduce the failure with python3 check.py before fixing data.txt, then rerun.",
])
def test_pre_edit_run_order_enforced_even_in_one_batch(tmp_path, request_text):
    (tmp_path / "data.txt").write_text("bad")
    (tmp_path / "check.py").write_text(
        "from pathlib import Path\nx = Path('data.txt').read_text()\n"
        "with open('attempts', 'a') as f: f.write(x + '\\n')\nraise SystemExit(x != 'fixed')\n"
    )
    out = _loop(tmp_path, [_turn(_EDIT, _RUN, _EDIT), _DONE, _turn(_RUN), _DONE]).run_turn(request_text)
    assert (tmp_path / "attempts").read_text().splitlines() == ["bad", "fixed"]
    assert out["verification"]["runs"] == [{"command": "python3 check.py", "exit_code": rc} for rc in (1, 0)]
    assert out["verdict"] == "complete"


def test_failure_and_no_rerun_cannot_become_success(tmp_path):
    (tmp_path / "check.py").write_text("raise SystemExit(1)")
    out = _loop(tmp_path, [_turn(_RUN, _EDIT), _DONE, _DONE, _DONE]).run_turn(
        "First run python3 check.py then fix the file and rerun."
    )
    assert out["verdict"] == "incomplete" and "check.py" in out["content"]


def test_step_limit_does_not_accept_missing_output(tmp_path):
    out = _loop(tmp_path, [_turn(_EDIT), _DONE]).run_turn("Create report.json.", max_steps=1)
    assert out["verdict"] == "incomplete"
    assert "report.json" in out["content"]


def test_instruction_after_scope_sentence_has_the_same_order(tmp_path):
    (tmp_path / "check.py").write_text("raise SystemExit(1)")
    out = _loop(tmp_path, [_turn(_EDIT), _DONE, _DONE, _DONE]).run_turn(
        "Stay inside this project. Run python3 check.py to see what goes wrong. Repair the input and rerun."
    )
    assert not (tmp_path / "data.txt").exists()
    assert out["verdict"] == "incomplete"


def test_changed_protected_test_cannot_pass(tmp_path):
    (tmp_path / "check.py").write_text("raise SystemExit(1)")
    replace_probe = _call("write_file", path="check.py", content="print('ok')")
    out = _loop(tmp_path, [_turn(_RUN, replace_probe, _RUN), _DONE]).run_turn(
        "Run python3 check.py then fix only the input and rerun. Leave the script unchanged."
    )
    assert out["verdict"] == "incomplete" and "original check changed" in out["content"]


def test_requested_script_change_is_allowed(tmp_path):
    (tmp_path / "check.py").write_text("raise SystemExit(1)")
    fix = _call("write_file", path="check.py", content="print('ok')")
    out = _loop(tmp_path, [_turn(_RUN, fix, _RUN), _DONE]).run_turn(
        "Run python3 check.py then fix check.py and rerun."
    )
    assert out["verdict"] == "complete"


def test_mentioned_content_cannot_request_a_file_or_run(tmp_path):
    out = _loop(tmp_path, [_DONE]).run_turn(
        "Run python3 check.py and then repair the file and rerun. Write report.json.",
        user_request="Read @example.md and describe it.",
    )
    assert "verification" not in out


def test_absolute_workspace_is_the_same_ordered_run(tmp_path):
    (tmp_path / "check.py").write_text("raise SystemExit(0)")
    request = "First run python3 check.py then fix the input and rerun."
    run = _call("shell", command="python3 check.py", cwd=str(tmp_path))
    result = _loop(tmp_path, [_turn(run), _DONE, _DONE, _DONE]).run_turn(request)
    assert result["verification"]["runs"] == [{"command": "python3 check.py", "exit_code": 0}]
    assert not (tmp_path / "data.txt").exists()


def test_order_refuses_compound_or_wrong_directory_and_limits_attempts(tmp_path):
    (tmp_path / "check.py").write_text("print('hello')")
    request = "First run python3 check.py then fix the input and rerun."
    proposal = _turn(_call("shell", command="python3 check.py && touch leak"),
                     _call("shell", command="python3 check.py", cwd=".."), _EDIT)
    result = _loop(tmp_path, [proposal] * 5 + [_DONE]).run_turn(request)
    assert result["steps"] <= 3 and result["verdict"] == "incomplete"
    assert not (tmp_path / "leak").exists() and not (tmp_path / "data.txt").exists()
    assert not result["verification"]["runs"]


@pytest.mark.parametrize("request_text", ["Create result.json", "Save the report as result.json.", "Write `result.json`."])
def test_rejects_duplicate_project_prefix_before_dispatch(tmp_path, request_text):
    root = tmp_path / "one" / "project"
    root.mkdir(parents=True)
    wrong = root / "one" / "project" / "result.json"
    wrong.parent.mkdir(parents=True)
    wrong.write_text('{"unrelated":true}')
    out = _loop(root, [
        _turn(_call("write_file", path="one/project/result.json", content="{}")),
        _turn(_call("write_file", path="result.json", content="{}")), _DONE,
    ]).run_turn(request_text)
    assert wrong.read_text() == '{"unrelated":true}'
    assert not out["tool_calls"][0]["ok"] and out["verdict"] == "complete"


def test_requested_nested_output_accepts_absolute_workspace_path(tmp_path):
    (tmp_path / "one").mkdir()
    result = tmp_path / "one" / "result.json"
    out = _loop(tmp_path, [_turn(_call("write_file", path=str(result), content="{}")), _DONE]).run_turn(
        "Write one/result.json."
    )
    assert out["verdict"] == "complete" and result.read_text() == "{}"


def test_repair_never_writes_through_a_link(tmp_path):
    original = tmp_path / "unrelated.json"
    original.write_text('{"keep":true}')
    (tmp_path / "result.json").symlink_to(original)
    out = _loop(tmp_path, [_turn(_call("write_file", path="result.json", content="{}")), _DONE, _DONE, _DONE]).run_turn(
        "Create result.json."
    )
    assert original.read_text() == '{"keep":true}'
    assert out["verdict"] == "incomplete"


@pytest.mark.parametrize("request_text", [
    "Reproduce the failure with python3 check.py before fixing data.txt, then rerun.",
    "Run python3 check.py to observe the failure. Fix data.txt then rerun it.",
    "First run python3 check.py to confirm the error, repair data.txt and run it again.",
])
def test_clean_first_run_cannot_prove_a_requested_failure(tmp_path, request_text):
    (tmp_path / "check.py").write_text("raise SystemExit(0)")
    out = _loop(tmp_path, [_turn(_RUN), _DONE, _DONE, _DONE]).run_turn(request_text)
    assert out["verdict"] == "incomplete"
    assert "did not reproduce" in out["content"]


@pytest.mark.parametrize("request_text", [
    "Fix app.py. Run python3 -m unittest -q test_app and report the result.",
    "Repair the module and run `python3 -m unittest -q test_app`.",
    "Make the tests pass. Please run python3 -m unittest -q test_app.",
])
def test_explicit_test_cannot_be_substituted_by_another_successful_command(tmp_path, request_text):
    (tmp_path / "test_app.py").write_text("raise AssertionError('still failing')")
    failed = _call("shell", command="python3 -m unittest -q test_app")
    unrelated = _call("shell", command="echo python3 -m unittest -q test_app")
    out = _loop(tmp_path, [_turn(_EDIT, failed, unrelated), _DONE, _DONE, _DONE]).run_turn(request_text)
    assert out["verdict"] == "incomplete"
    assert out["verification"]["runs"] == [{"command": "python3 -m unittest -q test_app", "exit_code": 1}]


def test_successful_requested_check_must_follow_last_edit(tmp_path):
    (tmp_path / "test_app.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n")
    run = _call("shell", command="python3 -m unittest -q test_app")
    prompt = "Fix the module. Run python3 -m unittest -q test_app and report."
    out = _loop(tmp_path, [_turn(run, _EDIT), _DONE, _turn(run), _DONE]).run_turn(prompt)
    assert out["verdict"] == "complete"
    assert [item["exit_code"] for item in out["verification"]["runs"]] == [0, 0]


def test_failed_recheck_revokes_a_previous_pass(tmp_path):
    from jaeger_loop import TaskConvergenceController
    guard = TaskConvergenceController(prompt="Fix the module", workspace=tmp_path)
    guard.record_tool_result("edit_file", {"path": "app.py"})
    guard.record_tool_result("shell", {"command": "pytest smoke"}, ok=True, returncode=0)
    assert guard.force_synthesis_reason(tmp_path)
    guard.record_tool_result("shell", {"command": "pytest full"}, ok=False, returncode=1)
    assert guard.needs_verification and not guard.force_synthesis_reason(tmp_path)


def test_request_to_describe_tests_does_not_trigger_repair(tmp_path):
    prompt = "Explain how I can fix this. Run python3 -m unittest -q test_app."
    out = _loop(tmp_path, [_DONE]).run_turn(prompt)
    assert "verification" not in out

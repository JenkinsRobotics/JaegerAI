"""Bounded model recovery must not repeat a write or fabricate a final answer."""

import pytest
from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop, TurnMailbox
from jaeger_models import ReplayModel, bind_stream_sink
from jaeger_models.providers import _emit_delta
from jaeger_tools import ToolRegistry, ToolSpec


def call(name, **args):
    return {"tool_calls": [{"name": name, "arguments": args}]}


@pytest.fixture
def project(tmp_path):
    writes = []
    registry = ToolRegistry(workspace=tmp_path)
    registry.register_shell_tool()

    def write(args):
        path = args["path"]
        writes.append(path)
        if path == "denied.py":
            return ToolResult("write_file", False, error="denied")
        (tmp_path / path).write_text(args.get("content", "{}"))
        return ToolResult("write_file", True, "written")

    registry.register(ToolSpec(name="write_file", description="Write.", schema={}, handler=write, tier="write_local"))
    return registry, writes


@pytest.mark.parametrize("recovery", [
    {"content": "\t "}, {"thinking": "no visible text"},
    call("write_file", path="duplicate.py"), TypeError("provider decoder error"),
    TimeoutError("read timed out"),
])
def test_empty_after_tools_stops_with_receipts_and_never_replays(project, tmp_path, recovery):
    tools, writes = project
    model = ReplayModel([
        call("write_file", path="result.json"),
        call("write_file", path="denied.py"),
        {"content": "  ", "usage": {"prompt_tokens": 12}},
        recovery,
        call("write_file", path="retry.py"),
    ])
    result = AgentLoop(
        tools=tools, model=model, workspace=tmp_path, auto_recovery_schedule=(0.001,),
    ).run_turn("Write result.json.")
    assert result["verdict"] == "incomplete" and result["ok"] is False
    assert "no usable final answer" in result["content"]
    assert "1 succeeded" in result["content"] and "1 failed" in result["content"]
    assert result["error"] == result["content"] == result["messages"][-1]["content"]
    assert [record["ok"] for record in result["tool_calls"]] == [True, False]
    assert result["usage"]["prompt_tokens"] == 12
    assert result["verification"]["artifacts"][0]["sha256"]
    assert writes == ["result.json", "denied.py"]
    assert len(model.calls) == 4 and model.calls[-1]["kwargs"]["tools"] == []


def test_missing_output_after_empty_recovery_cannot_trigger_another_write(project, tmp_path):
    tools, writes = project
    model = ReplayModel([
        call("write_file", path="denied.py"), {}, {},
        call("write_file", path="result.json"), {"content": "Done."},
    ])
    result = AgentLoop(tools=tools, model=model, workspace=tmp_path).run_turn("Write result.json.")
    assert writes == ["denied.py"] and len(model.calls) == 3
    assert result["verdict"] == "incomplete" and "result.json" in result["error"]
    assert result["verification"]["issues"]


def test_no_tools_and_no_visible_reply_is_incomplete(project):
    tools, writes = project
    model = ReplayModel([{}, {"content": "  "}])
    result = AgentLoop(tools=tools, model=model).run_turn("Hello")
    assert result["verdict"] == "incomplete" and "no usable final answer" in result["error"]
    assert writes == [] and len(model.calls) == 2


@pytest.mark.parametrize("reply", ["Verified with unittest.", ""])
def test_forced_summary_gets_only_one_tool_free_retry(project, tmp_path, reply):
    tools, writes = project
    model = ReplayModel([
        call("write_file", path="test_app.py", content="import unittest\nclass T(unittest.TestCase):\n def test_ok(self): pass"),
        call("shell", command="python3 -m unittest -q test_app"), {}, {"content": reply},
    ])
    result = AgentLoop(tools=tools, model=model, workspace=tmp_path, verify_after_edit=True).run_turn("Fix the module.")
    assert result["verdict"] == ("complete" if reply else "incomplete")
    if reply:
        assert result["content"] == reply
    else:
        assert "no usable final answer" in result["content"]
    assert writes == ["test_app.py"] and len(model.calls) == 4
    assert all(not row["kwargs"]["tools"] for row in model.calls[-2:])


@pytest.mark.parametrize("message", ["decoder failed", "timeout must be numeric"])
def test_internal_typeerror_cannot_trigger_a_second_request(project, message):
    tools, _ = project
    model = ReplayModel([TypeError(message), {"content": "duplicate"}])
    loop = AgentLoop(tools=tools, model=model, auto_recovery_schedule=(0.001,))
    with pytest.raises(TypeError, match=message):
        loop.run_turn("Hello", mailbox=TurnMailbox())
    assert len(model.calls) == 1


def test_provider_without_cancel_keyword_remains_compatible(project):
    class LegacyModel(ReplayModel):
        def complete(self, messages, *, tools):
            return super().complete(messages, tools=tools)

    model = LegacyModel([{"content": "once"}])
    result = AgentLoop(tools=project[0], model=model).run_turn("Hello", mailbox=TurnMailbox())
    assert result["content"] == "once" and len(model.calls) == 1


def test_partial_stream_and_blank_result_do_not_replay_a_request(project):
    class Partial(ReplayModel):
        def complete(self, messages, **kwargs):
            _emit_delta("text", "partial")
            return super().complete(messages, **kwargs)

    model = Partial([{}, {"content": "duplicate"}])
    chunks = []
    with bind_stream_sink(lambda kind, delta: chunks.append((kind, delta))):
        result = AgentLoop(tools=project[0], model=model).run_turn("Hello")
    assert result["verdict"] == "incomplete"
    assert chunks == [("text", "partial")] and len(model.calls) == 1


def test_generic_post_edit_candidate_is_held_until_verified(project, tmp_path):
    flags = []

    class Capture:
        def on_model_call(self, ctx, call_next):
            flags.append(bool(ctx.metadata.get("_pending_verification")))
            return call_next(ctx)

        def on_tool_call(self, ctx, name, args, call_next):
            return call_next(name, args)

    model = ReplayModel([
        call("write_file", path="test_app.py", content="import unittest\nclass T(unittest.TestCase):\n def test_ok(self): pass"),
        {"content": "Already passed."},
        call("shell", command="python3 -m unittest -q test_app"), {"content": "Verified."},
    ])
    result = AgentLoop(
        tools=project[0], model=model, workspace=tmp_path, verify_after_edit=True, middlewares=[Capture()],
    ).run_turn("Fix the module.")
    assert flags == [False, True, True, False]
    assert result["content"] == "Verified."


@pytest.mark.parametrize("answer", [
    "Done. All tests passed.",
    "Let me verify:<tool_call>\n<function=execute_code>\n<parameter=code>pass</parameter></function></tool_call>",
])
def test_no_success_for_unverified_edit_after_final_reminder(project, tmp_path, answer):
    (tmp_path / "app.py").write_text("value = 0\n")
    model = ReplayModel([
        call("write_file", path="app.py", content="value = 1"),
        {"content": "Done."}, {"content": answer},
    ])
    out = AgentLoop(
        tools=project[0], model=model, workspace=tmp_path, verify_after_edit=True,
    ).run_turn("Fix app.py and run tests.")
    assert out["verdict"] == "incomplete" and out["ok"] is False
    assert out["verification"]["artifacts"][0]["path"] == "app.py"
    assert out["verification"]["issues"] and "passing" in out["error"]
    assert out["content"] == out["messages"][-1]["content"] == out["error"]
    assert "<tool_call>" not in out["content"] and len(model.calls) == 3
    assert project[1] == ["app.py"]


def test_user_can_ask_for_a_code_change_without_running_tests(project, tmp_path):
    (tmp_path / "app.py").write_text("value = 0\n")
    model = ReplayModel([
        call("write_file", path="app.py", content="value = 1"),
        {"content": "Edited app.py. Tests were skipped."},
    ])
    out = AgentLoop(
        tools=project[0], model=model, workspace=tmp_path, verify_after_edit=True,
    ).run_turn("Edit app.py. Do not run tests.")
    assert out["verdict"] == "complete" and len(model.calls) == 2
    assert [action["tool"] for action in out["tool_calls"]] == ["write_file"]


def test_tool_free_recovery_cannot_print_an_action_as_a_completed_answer(project, tmp_path):
    model = ReplayModel([
        call("write_file", path="report.json"), {},
        {"content": "Verifying:<tool_call>\n<function=shell>\n<parameter=command>ls"},
    ])
    out = AgentLoop(tools=project[0], model=model, workspace=tmp_path).run_turn("Write report.json.")
    assert out["verdict"] == "incomplete" and out["ok"] is False
    assert "did not run" in out["content"] and "<tool_call>" not in out["content"]
    assert len(out["tool_calls"]) == 1 and len(model.calls) == 3


def test_documentation_sample_is_still_text(project):
    text = "Example\n```xml\n<tool_call><function=shell></function></tool_call>\n```"
    model = ReplayModel([{"content": text}])
    out = AgentLoop(tools=project[0], model=model).run_turn("Explain the XML format.")
    assert out["verdict"] == "complete" and out["content"] == text


def test_requested_checks_are_grouped_after_edit_before_individual_probes(project, tmp_path):
    model = ReplayModel([
        call("write_file", path="app.py", content="flag = True"),
        call("write_file", path="test_app.py", content="import app\nassert app.flag"),
        call("shell", command="python3 test_app.py"),
        {"content": "Ran the project check."},
    ])
    out = AgentLoop(
        tools=project[0], model=model, workspace=tmp_path, verify_after_edit=True,
    ).run_turn("Implement the flag and verify it.")
    assert out["verdict"] == "complete"
    assert "one test" in model.calls[1]["messages"][-1]["content"]
    assert model.calls[2]["messages"][-1]["role"] == "tool"
    assert [t["tool"] for t in out["tool_calls"]] == ["write_file", "write_file", "shell"]


def test_repeated_inline_prints_cannot_consume_the_turn_or_prove_an_edit(project, tmp_path):
    class ProbeModel:
        def complete(self, messages, **kwargs):
            if not kwargs.get("tools"):
                return {"content": "Everything passed."}
            position = sum(m["role"] == "tool" for m in messages)
            if not position:
                return call("write_file", path="app.py", content="flag = True")
            return call("shell", command=f'python3 -c "print({position})"')

    out = AgentLoop(
        tools=project[0], model=ProbeModel(), workspace=tmp_path, verify_after_edit=True,
    ).run_turn("Fix this function and verify it.", max_steps=12)
    assert out["verdict"] == "incomplete"
    assert 3 < len(out["tool_calls"]) < 10
    assert "passing" in out["error"]
    assert any("individual" in m["content"] for m in out["messages"] if m["role"] == "user")


def test_explicit_individual_checks_and_new_edits_keep_their_own_budget(tmp_path):
    from jaeger_loop import TaskConvergenceController

    controller = TaskConvergenceController("Edit and verify cases separately.", workspace=tmp_path)

    def record(name, **args):
        return controller.record_tool_result(name, args, ok=True, returncode=0, verify_edits=True)

    assert not record("write_file", path="main.py")
    for i in range(7):
        assert not record("shell", command=f'python3 -c "print({i})"')
    assert not controller.force_synthesis_reason()
    controller.reset("Edit the program and verify the change.")
    for _ in range(2):
        record("write_file", path="main.py")
        for i in range(3):
            record("shell", command=f'python3 -c "print({i})"')
    assert not controller.force_synthesis_reason()
    record("shell", command="python3 -m unittest test_main")
    assert "successful targeted test" in controller.force_synthesis_reason()


def test_verification_hint_prefers_existing_tests_for_minimal_edits(tmp_path):
    from jaeger_loop import TaskConvergenceController

    controller = TaskConvergenceController("Make a minimal fix and run tests.", workspace=tmp_path)
    hint = controller.record_tool_result("edit_file", {"path": "parser.py"}, verify_edits=True)
    assert "existing" in hint and "minimal" in hint
    assert "only if" in hint and "in scope" in hint
    assert controller.record_tool_result("edit_file", {"path": "parser.py"}, verify_edits=True) is None


def test_data_task_reminder_checks_original_reader_values_and_respects_scope(tmp_path):
    from jaeger_loop import TaskConvergenceController

    controller = TaskConvergenceController("Use readings.tsv and verify the changes.", workspace=tmp_path)

    def edit():
        return controller.record_tool_result("edit_file", {"path": "converter.py"}, verify_edits=True)

    hint = edit()
    assert "actual reader" in hint and "before any conversion" in hint
    assert edit() is None
    controller.reset("Improve converter.py. Do not run tests.")
    assert not any(edit() for _ in range(4))
    controller.reset("Fix this module and run python3 -m unittest test_units.")
    assert not edit()

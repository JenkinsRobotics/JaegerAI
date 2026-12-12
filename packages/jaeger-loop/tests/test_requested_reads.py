"""Only a matching read_file result can support an explicitly requested read."""

import pytest
from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop
from jaeger_loop.task_evidence import TaskEvidence
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, ToolSpec, register_builtin_tools


def call(path):
    return {"tool_calls": [{"name": "read_file", "arguments": {"path": path}}]}


CLAIM = {"content": "There is no such file in this workspace."}


def run(workspace, request, responses, *, tools=None, user_request=None):
    flags = []

    class Capture:
        def on_model_call(self, ctx, call_next):
            flags.append(bool(ctx.metadata.get("_pending_verification")))
            return call_next(ctx)

        def on_tool_call(self, ctx, name, args, call_next):
            return call_next(name, args)

    if tools is None:
        tools = ToolRegistry(workspace=workspace)
        register_builtin_tools(tools, workspace=workspace, include_macos=False)
    model = ReplayModel(responses)
    loop = AgentLoop(tools=tools, model=model, workspace=workspace, middlewares=[Capture()])
    return loop.run_turn(request, user_request=user_request), model.calls, flags


@pytest.mark.parametrize(("request_text", "path"), [
    ("Read dispatch.txt in this workspace with read_file. Reply with only its confirmation code. Leave all files unchanged.", "dispatch.txt"),
    ("Please use `read_file` to read ./data/version.json and tell me the version.", "data/version.json"),
    ("Open `notes.md` using the read_file tool. Summarize it.", "notes.md"),
    ("Use read_file on reports/totals.csv.", "reports/totals.csv"),
])
def test_unsupported_claim_is_held_then_repaired(tmp_path, request_text, path):
    target = tmp_path / path
    target.parent.mkdir(exist_ok=True)
    target.write_text("fixture-canary")
    result, calls, flags = run(tmp_path, request_text, [CLAIM, call(path), {"content": "fixture-canary"}])
    assert flags == [True, True, False]
    assert result["verdict"] == "complete" and result["content"] == "fixture-canary"
    assert "read_file" in calls[1]["messages"][-1]["content"] and path in calls[1]["messages"][-1]["content"]
    assert "fixture-canary" in calls[2]["messages"][-1]["content"]
    assert result["verification"]["reads"] == [{"path": path, "status": "read"}]
    assert "fixture-canary" not in str(result["verification"])


def test_missing_call_retries_are_bounded_and_never_execute_the_tool(tmp_path):
    (tmp_path / "note.txt").write_text("present")
    result, calls, flags = run(tmp_path, "Read note.txt with read_file.", [CLAIM] * 5)
    assert 1 < len(calls) <= 3 and all(flags)
    assert result["verdict"] == "incomplete" and not result["ok"] and not result["tool_calls"]
    assert "note.txt" in result["error"] and CLAIM["content"] not in result["content"]


def test_real_absence_is_reported_without_repeating_the_read(tmp_path):
    result, calls, flags = run(tmp_path, "Read missing.txt with read_file. Return its contents.", [
        call("missing.txt"), {"content": "invented contents"},
    ])
    assert flags == [True, True] and len(calls) == 2
    assert result["verdict"] == "incomplete" and "not found" in result["content"].lower()
    assert "missing.txt" in result["content"] and "invented" not in result["content"]
    assert result["verification"]["reads"] == [{"path": "missing.txt", "status": "not_found"}]


@pytest.mark.parametrize("fallback", ["If missing, report it.", "If the file is missing, say so."])
def test_explicit_absence_report_can_complete_after_real_read(tmp_path, fallback):
    result, calls, _ = run(tmp_path, f"Read config.json with read_file. {fallback}", [
        call("config.json"), {"content": "config.json is missing."},
    ])
    assert len(calls) == 2 and result["verdict"] == "complete"
    assert result["content"] == "config.json is missing."
    assert result["verification"]["reads"] == [{"path": "config.json", "status": "not_found"}]


def test_wrong_target_and_tool_do_not_satisfy_a_named_read(tmp_path):
    (tmp_path / "other").mkdir()
    (tmp_path / "other/item.txt").write_text("decoy")
    (tmp_path / "item.txt").write_text("actual")
    result, _, flags = run(tmp_path, "Read item.txt via read_file.", [
        call("other/item.txt"), {"tool_calls": [{"name": "glob", "arguments": {"pattern": "item.txt"}}]},
        {"content": "decoy"}, call(str(tmp_path / "item.txt")), {"content": "actual"},
    ])
    assert flags == [True, True, True, True, False]
    assert result["content"] == "actual" and result["verdict"] == "complete"


def test_unavailable_and_denied_reads_are_never_retried_or_called_automatically(tmp_path):
    tools = ToolRegistry(workspace=tmp_path)
    request = "Read note.txt with read_file."
    result, calls, _ = run(tmp_path, request, [CLAIM], tools=tools)
    assert result["verdict"] == "incomplete" and len(calls) == 1 and not result["tool_calls"]
    attempts = []

    def denied(args):
        attempts.append(args)
        return ToolResult("read_file", False, error="denied sensitive detail", metadata={"decision": "deny"})

    tools.register(ToolSpec(name="read_file", description="Fixture.", schema={}, handler=denied, read_only=True))
    result, calls, _ = run(tmp_path, request, [call("note.txt"), CLAIM, call("note.txt")], tools=tools)
    assert result["verdict"] == "incomplete" and len(calls) == 2 and len(attempts) == 1
    assert "not found" not in result["content"].lower()
    assert "sensitive detail" not in str(result["verification"])


def test_requested_read_does_not_traverse_symlinks(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/note.txt").write_text("private-canary")
    (tmp_path / "alias").symlink_to(tmp_path / "src", target_is_directory=True)
    result, calls, _ = run(tmp_path, "Read alias/note.txt with read_file.", [call("alias/note.txt"), CLAIM])
    assert result["verdict"] == "incomplete" and len(calls) == 2
    assert "private-canary" not in str(result)


def test_reads_are_turn_local_and_handle_actual_empty_files(tmp_path):
    (tmp_path / "empty.txt").touch()
    model = ReplayModel([call("empty.txt"), {"content": "Empty file."}, CLAIM, CLAIM, CLAIM])
    tools = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    loop = AgentLoop(tools=tools, model=model, workspace=tmp_path)
    request = "Read empty.txt with read_file."
    assert loop.run_turn(request)["verdict"] == "complete"
    next_turn = loop.run_turn(request)
    assert next_turn["verdict"] == "incomplete" and not next_turn["tool_calls"]
    assert next_turn["verification"]["reads"][0]["status"] == "unconfirmed"


def test_each_explicit_path_requires_its_own_read(tmp_path):
    (tmp_path / "a.txt").write_text("one")
    (tmp_path / "b.txt").write_text("two")
    result, calls, _ = run(tmp_path, "Read a.txt with read_file. Read b.txt with read_file.", [
        call("a.txt"), CLAIM, call("b.txt"), {"content": "one, two"},
    ])
    assert "b.txt" in calls[2]["messages"][-1]["content"]
    assert result["verdict"] == "complete"
    assert result["verification"]["reads"] == [
        {"path": "a.txt", "status": "read"}, {"path": "b.txt", "status": "read"},
    ]


@pytest.mark.parametrize("request_text", [
    "How can I read note.txt with read_file?", "Do not read note.txt with read_file.",
    "Read note.txt and discuss the read_file API.", "Read note.txt.", "Use read_file as an example.",
    "Read ../note.txt with read_file.", "Read /note.txt with read_file.", "Read .env with read_file.",
    "Read credentials.json with read_file.", "Read note.txt.bak/../note.txt with read_file.",
    "Explain this snippet. ```Read note.txt with read_file.```",
])
def test_no_inferred_or_unsafe_read(request_text, tmp_path):
    proof = TaskEvidence(request_text, tmp_path)
    assert not proof.assessment() and not proof.repair_hint(tmp_path, True, True)


def test_content_in_attachment_is_not_a_read_instruction(tmp_path):
    result, calls, _ = run(
        tmp_path, "Read local.txt with read_file.", [{"content": "Summary."}], user_request="Summarize this attachment.",
    )
    assert result["verdict"] == "complete" and "verification" not in result and len(calls) == 1

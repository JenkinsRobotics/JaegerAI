"""Owner chat lets the agent choose its workflow. Only explicitly named checks bind it."""

import pytest
from jaeger_gateway import ModularGatewayRuntime
from jaeger_models import ReplayModel


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_AUTONOMY_MODE", "full_access")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    workspace = tmp_path / "project"
    workspace.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=workspace)
    sid = rt.store.create_session(workspace=str(workspace))["session_id"]

    def send(prompt, *steps, answer="Done."):
        model = ReplayModel([*steps, *[{"content": answer}] * 4])
        rt.model = model
        rid, future = rt.coordinator.submit(sid, prompt)
        result = future.result(timeout=12)
        assert rt.store.get_request(rid)["result"]["verdict"] == result["verdict"]
        assert all(row["ok"] for row in result["tool_calls"]), result
        return model, result

    try:
        yield send
    finally:
        rt.close()


def call(tool, **arguments):
    return {"tool_calls": [{"name": tool, "arguments": arguments}]}


WRITE = call("write_file", path="ledger.py", content="def double(n): return 2 * n\n")


@pytest.mark.parametrize("prompt,source", [
    ("Write ledger.py and verify it.", "from ledger import double\nassert double(2) == 4"),
    ("Create ledger.py and test it.", "import ledger\nassert ledger.double(2) > 3\nprint('Verified four')"),
    ("Save ledger.py and run checks.", "from ledger import double as f\nassert f(2) == 4"),
])
def test_normal_chat_does_not_grade_assertion_style(chat, prompt, source):
    model, result = chat(prompt, WRITE, call("execute_code", code=source), answer="I ran the check.")
    assert result["verdict"] == "complete" and result["content"] == "I ran the check."
    assert len(model.calls) == 3
    assert not any("Group normal and edge" in str(m) for m in result["messages"])


def test_ordinary_edit_finishes_without_an_extra_turn(chat):
    model, result = chat("Create ledger.py.", WRITE)
    assert result["verdict"] == "complete" and len(model.calls) == 2
    assert "run one focused verification" not in str(model.calls[0]["messages"])


def test_multiple_edits_leave_regular_tools_available(chat):
    steps = [call("write_file", path=f"file{i}.py", content="value = 1\n") for i in range(4)]
    model, result = chat("Write four Python files in this workspace.", *steps)
    assert result["verdict"] == "complete" and len(model.calls) == 5
    assert "write_file" in {t["name"] for t in model.calls[0]["kwargs"]["tools"]}
    assert "write_file" in {t["name"] for t in model.calls[3]["kwargs"]["tools"]}


def test_a_test_does_not_cut_off_followup_work(chat):
    script = "import unittest\nclass T(unittest.TestCase):\n def test_one(self): self.assertTrue(True)\n"
    model, result = chat(
        "Write a test, run it, then read it back.",
        call("write_file", path="test_one.py", content=script),
        call("shell", command="python3 -m unittest -q"),
        call("read_file", path="test_one.py"),
    )
    assert [t["tool"] for t in result["tool_calls"]] == ["write_file", "shell", "read_file"]
    assert len(model.calls) == 4


def test_explicit_suite_still_needs_the_requested_command(chat):
    _, result = chat("Create ledger.py and run python3 -m unittest -q.", WRITE, answer="Passed.")
    assert result["verdict"] == "incomplete" and not result["verification"]["runs"]

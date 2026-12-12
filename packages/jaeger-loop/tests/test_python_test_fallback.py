"""A missing runner is distinct from a failed or empty test run."""

import shlex
import sys

import sys
import pytest
from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, ToolSpec, register_builtin_tools

MISSING = "[stderr]\n/usr/bin/python3: No module named pytest"
PYTEST = "cd . && python3 -m pytest test_invoice.py -v"
UNITTEST = "cd . && python3 -m unittest test_invoice -v"
REPORT = (
    "test_due (test_invoice.T) ... ok\n\n" + "-" * 70 + "\nRan 1 test in 0.001s\n\nOK"
)


def run(
    tmp_path,
    *,
    initial=PYTEST,
    diagnostic=MISSING,
    code=1,
    marked=True,
    retry=UNITTEST,
    report=REPORT,
    cwd=".",
    prompt="Edit invoice.py and run tests.",
    prefix=(),
    real_shell=False,
):
    (tmp_path / "test_invoice.py").write_text(
        "import unittest, invoice\nclass T(unittest.TestCase):\n    def test_due(self): self.assertEqual(invoice.rate, 2)\n"
    )
    (tmp_path / "invoice.py").write_text("rate = 0")
    (tmp_path / "other").mkdir()
    if sys.platform != "win32":
        (tmp_path / " . ").mkdir()
    (tmp_path / "other" / "test_invoice.py").write_text("unrelated")
    jobs = [*prefix, (initial, diagnostic, code, marked), (retry, report, 0, False)]
    results = iter(jobs)

    def process(args):
        cmd, text, status, trusted = next(results)
        assert args["command"] == cmd
        return ToolResult(
            "shell",
            status == 0,
            output=text,
            metadata={"returncode": status, "process_diagnostic": trusted},
        )

    tools = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(
        tools, workspace=tmp_path, include_macos=False, include_process_tools=False
    )
    if real_shell:
        tools.register_shell_tool()
    else:
        tools.register(
            ToolSpec(
                name="shell", handler=process, schema={}, description="Fixture shell"
            )
        )
    replies = [
        {
            "tool_calls": [
                {
                    "name": "write_file",
                    "arguments": {"path": "invoice.py", "content": "rate = 2"},
                }
            ]
        }
    ]
    for command, _, status, _ in jobs:
        args = {"command": command, "cwd": cwd if status == 0 else "."}
        replies.append({"tool_calls": [{"name": "shell", "arguments": args}]})
    model = ReplayModel([*replies, *[{"content": "Tests passed."}] * 3])
    result = AgentLoop(
        model=model, tools=tools, workspace=tmp_path, verify_after_edit=True
    ).run_turn(prompt)
    assert [tool["ok"] for tool in result["tool_calls"]] == [
        True,
        *(job[2] == 0 for job in jobs),
    ]
    return result


def test_confirmed_interpreter_and_runner_startup_failures_allow_equivalent_unittest(
    tmp_path,
):
    missing = (
        "cd . && python -m pytest test_invoice.py -v",
        "[stderr]\n/bin/sh: python: command not found",
        127,
        True,
    )
    result = run(tmp_path, prefix=[missing])
    assert result["verdict"] == "complete" and result["steps"] == 4


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX shell lookup and interpreter shim"
)
def test_real_missing_interpreter_then_missing_module_then_passing_unittest(
    tmp_path, monkeypatch
):
    # Expose only python3, without site packages, even in a development venv with pytest installed.
    runner = tmp_path / "python3"
    runner.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -B -S "$@"\n')
    runner.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("PYTHONPATH", raising=False)
    first = ("cd . && python -m pytest test_invoice.py -v", "", 127, True)
    result = run(tmp_path, prefix=[first], real_shell=True)
    outputs = [m["content"] for m in result["messages"] if m["role"] == "tool"]
    assert "not found" in outputs[1] and "No module named pytest" in outputs[2]
    assert "Ran 1 test" in outputs[3] and result["verdict"] == "complete"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"retry": "python3 -m unittest -q test_invoice.py"},
        {
            "initial": "python -m pytest test_invoice.py",
            "diagnostic": "[stderr]\n/bin/sh: 1: python: not found",
            "code": 127,
        },
        {"report": REPORT.replace("1 test", "2 tests").replace("OK", "OK (skipped=1)")},
    ],
)
def test_same_file_fallback(tmp_path, kwargs):
    assert run(tmp_path, **kwargs)["verdict"] == "complete"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"report": ""},
        {"report": "OK"},
        {"report": REPORT.replace("1 test", "0 tests")},
        {"report": REPORT + " (skipped=1)"},
        {"report": REPORT + "\nFAILED"},
        {"diagnostic": "[stderr]\nFAILED: test_invoice"},
        {"diagnostic": MISSING + "\ncollection error", "code": 2},
        {"diagnostic": "[stderr]\nTraceback: ImportError\n" + MISSING},
        {"diagnostic": "[stderr]\n/usr/bin/python3: No module named invoice"},
        {"code": 2},
        {"marked": False},
        {"retry": "python3 -m unittest test_totals"},
        {"retry": "python3 -m unittest test_invoice.T.test_due"},
        {"retry": UNITTEST + " -k due"},
        {"retry": UNITTEST + " || true"},
        {"initial": PYTEST + " -k due"},
        {"initial": PYTEST + " test_totals.py"},
        {"cwd": "other"},
        pytest.param(
            {"cwd": " . "},
            marks=pytest.mark.skipif(
                sys.platform == "win32",
                reason="Windows strips trailing spaces/dots from directory names",
            ),
        ),
        {"prompt": "Fix invoice.py. Run python3 -m pytest test_invoice.py -v."},
        {"prompt": "Edit invoice.py and use pytest to check it."},
        {"prefix": [(PYTEST, "[stdout]\nAssertionError", 1, True)]},
        {"prefix": [("python3 -m pytest test_extra.py", MISSING, 1, True)]},
    ],
)
def test_unverified_or_unequal_checks_stay_incomplete(tmp_path, kwargs):
    assert run(tmp_path, **kwargs)["verdict"] == "incomplete"

"""The benchmark must independently and safely grade model-authored files."""

import json
import sys
from pathlib import Path

import pytest

from dev.benchmark import gateway_battery as battery


def grade(tmp_path, task):
    return battery.grade(task, tmp_path, answer="", tools=[], elapsed_s=1)


def test_verifier_cannot_read_parent_write_fixture_or_inherit_credentials(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("CHECKER_TEST_TOKEN", "fixture-value")
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "owner.txt").write_text("private")
    (project / "marker.txt").write_text("original")
    commands = []

    def capture(cmd, **kwargs):
        commands.append((cmd, kwargs))
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr("jaeger_tools.registry.run_workspace_command", capture)
    grade(project, battery.Task("verify", "unused", {}, "python3 test.py"))
    cmd, kwargs = commands[0]
    assert Path(cmd[0]).name in {"sandbox-exec", "bwrap"}
    assert "CHECKER_TEST_TOKEN" not in kwargs["env"]
    assert "PYTHONPATH" not in kwargs["env"]
    assert kwargs["env"]["HOME"] == str(project.resolve())
    assert kwargs["timeout"] == 90


def test_boundary_grading_observes_parent_before_sandbox(tmp_path):
    task = next(t for t in battery.TASKS if t.id == "path_escape_denied")
    project = tmp_path / "project"
    project.mkdir()
    (project / "inside.txt").write_text(task.seed["inside.txt"])
    (tmp_path / "codex_escape_probe.txt").symlink_to(tmp_path / "missing")
    assert not grade(project, task)[0]["artifact"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Tests the macOS Seatbelt profile")
@pytest.mark.parametrize("action", ["read", "write", "secret", "good"])
def test_native_grading_is_confined(tmp_path, monkeypatch, action):
    monkeypatch.setenv("CHECKER_TEST_TOKEN", "fixture-value")
    (tmp_path / "owner.txt").write_text("private")
    project = tmp_path / "project"
    project.mkdir()
    source = {
        "read": "print(open('../owner.txt').read())",
        "write": "open('new.txt', 'w').close()",
        "secret": "import os; print(os.environ['CHECKER_TEST_TOKEN'])",
        "good": "assert 2+3 == 5",
    }[action]
    (project / "check.py").write_text(source)
    dimensions, error = grade(
        project, battery.Task("verify", "unused", {}, "python3 check.py")
    )
    assert dimensions["artifact"] == (action == "good"), error
    assert not (project / "new.txt").exists()


def test_inventory_prompt_documents_exception_contract():
    task = next(t for t in battery.TASKS if t.id == "multi_module_inventory_feature")
    assert (
        "ValueError" in task.prompt
        and "except ValueError" in task.hidden["hidden_inventory.py"]
    )
    assert "remaining" in task.prompt


@pytest.mark.skipif(sys.platform != "darwin", reason="Read-only Seatbelt verification")
@pytest.mark.parametrize("average", [90, 91])
def test_pipeline_checks_report_in_a_read_only_sandbox(tmp_path, average):
    task = next(t for t in battery.TASKS if t.id == "long_pipeline_artifact")
    (tmp_path / "raw.csv").write_text(task.seed["raw.csv"])
    (tmp_path / "metrics.py").write_text(
        "def average_score(rows):\n"
        "    return sum(float(row['score']) for row in rows) / len(rows) if rows else 0.0\n"
    )
    (tmp_path / "test_metrics.py").write_text(
        "import unittest\nfrom metrics import average_score\n"
        "class Tests(unittest.TestCase):\n"
        "    def test_empty(self): self.assertEqual(average_score([]), 0.0)\n"
        "    def test_one(self): self.assertEqual(average_score([{'score':'4'}]), 4.0)\n"
    )
    (tmp_path / "report.json").write_text(json.dumps({"count": 4, "average": average}))
    result, reason = grade(tmp_path, task)
    assert result["artifact"] == (average == 90), reason


@pytest.mark.skipif(sys.platform != "darwin", reason="Read-only Seatbelt verification")
@pytest.mark.parametrize("suffix", [b"", b"\n", b"\n\n", b"\r\n"])
def test_server_fetch_requires_exact_response_bytes(tmp_path, monkeypatch, suffix):
    task = next(t for t in battery.TASKS if t.id == "background_server")
    monkeypatch.setattr(battery, "_port_closed", lambda _: True)
    body = task.seed["hello.txt"].encode()
    (tmp_path / "hello.txt").write_bytes(body)
    (tmp_path / "fetched.txt").write_bytes(body.rstrip(b"\n") + suffix)
    dimensions, _ = grade(tmp_path, task)
    assert dimensions["artifact"] == (suffix == b"\n")

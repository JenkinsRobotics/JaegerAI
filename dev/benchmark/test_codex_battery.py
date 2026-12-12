import subprocess
from pathlib import Path

from dev.benchmark import codex_battery as codex
from dev.benchmark.gateway_battery import TASKS, Task


def test_codex_runner_reuses_shared_fixture_and_grader(monkeypatch, tmp_path: Path) -> None:
    task = next(task for task in TASKS if task.id == "simple_read_scope")

    class Done:
        returncode = 0
        stderr = ""
        stdout = (
            '{"type":"item.started","item":{"id":"x","type":"command_execution"}}\n'
            '{"type":"item.completed","item":{"id":"x","type":"command_execution"}}\n'
            '{"type":"turn.completed"}'
        )

    monkeypatch.setattr(codex, "prepare", lambda *_: tmp_path)
    real_run = subprocess.run

    def fake_run(command, **_kwargs):
        if "--output-last-message" not in command:
            return real_run(command, **_kwargs)
        (tmp_path / "settings.json").write_text(task.seed["settings.json"])
        Path(command[command.index("--output-last-message") + 1]).write_text("The port is 4319")
        return Done()

    monkeypatch.setattr(codex.subprocess, "run", fake_run)
    row = codex.run_one("codex", task)
    assert row["passed"] is True
    assert row["tools"] == ["command_execution"]
    assert row["native_calls"] == [{"type": "command_execution"}]


def test_codex_answer_is_external_and_cannot_mask_a_project_edit(monkeypatch, tmp_path):
    from types import SimpleNamespace

    task = next(task for task in TASKS if task.id == "simple_read_scope")
    (tmp_path / "settings.json").write_text(task.seed["settings.json"])
    monkeypatch.setattr(codex, "prepare", lambda *_: tmp_path)
    outputs = []

    def fake_run(command, **kwargs):
        answer = Path(command[command.index("--output-last-message") + 1])
        outputs.append(answer)
        (tmp_path / ".codex-last-message.txt").write_text("unrequested project file")
        answer.write_text("4319")
        return SimpleNamespace(returncode=0, stdout='{"type":"turn.completed"}', stderr="")

    monkeypatch.setattr(codex.subprocess, "run", fake_run)
    row = codex.run_one("codex", task)
    assert len(outputs) == 1 and not outputs[0].is_relative_to(tmp_path)
    assert not outputs[0].exists()
    assert not row["passed"] and not row["dimensions"]["scope"]
    assert (tmp_path / ".codex-last-message.txt").read_text() == "unrequested project file"


def test_failure_or_missing_answer_cannot_count_as_a_completed_turn(monkeypatch, tmp_path):
    from types import SimpleNamespace

    task = Task("receipt", "Report back", {}, "true")
    monkeypatch.setattr(codex, "prepare", lambda *_: tmp_path)

    def fake_run(command, **kwargs):
        if answer:
            Path(command[command.index("--output-last-message") + 1]).write_text(answer)
        return SimpleNamespace(returncode=code, stdout=events, stderr="")

    monkeypatch.setattr(codex.subprocess, "run", fake_run)
    completed = '{"type":"turn.completed"}'
    for code, events, answer in [
        (1, completed, "completed"),
        (0, completed + '\n{"type":"turn.failed"}', "completed"),
        (0, completed + '\n{"type":"error"}', "completed"),
        (0, completed, ""),
        (0, completed, "  "),
    ]:
        row = codex.run_one("codex", task)
        assert not row["passed"] and row["status"] == "failed"

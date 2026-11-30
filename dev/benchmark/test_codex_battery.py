import subprocess
from pathlib import Path

from codex_battery import run_one
from gateway_battery import TASKS


def test_codex_runner_reuses_shared_fixture_and_grader(monkeypatch, tmp_path: Path) -> None:
    task = next(task for task in TASKS if task.id == "simple_read_scope")

    class Done:
        returncode = 0
        stderr = ""
        stdout = '\n'.join((
            '{"type":"item.started","item":{"id":"x","type":"command_execution"}}',
            '{"type":"item.completed","item":{"id":"x","type":"command_execution"}}',
            '{"type":"turn.completed"}',
        ))

    monkeypatch.setattr("codex_battery.prepare", lambda *_: tmp_path)
    real_run = subprocess.run

    def fake_run(command, **_kwargs):
        if "--output-last-message" not in command:
            return real_run(command, **_kwargs)
        (tmp_path / "settings.json").write_text(task.seed["settings.json"])
        Path(command[command.index("--output-last-message") + 1]).write_text("The port is 4319")
        return Done()

    monkeypatch.setattr("codex_battery.subprocess.run", fake_run)
    row = run_one("codex", task)
    assert row["passed"] is True
    assert row["tools"] == ["command_execution"]
    assert row["native_calls"] == [{"type": "command_execution"}]

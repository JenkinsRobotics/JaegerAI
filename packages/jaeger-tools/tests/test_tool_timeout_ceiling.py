"""BUG-118: shell and execute_code accept explicit timeouts up to 600s, defaults stay short."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from jaeger_tools import registry as registry_mod
from jaeger_tools.builtins import register_builtin_tools
from jaeger_tools.registry import ToolRegistry


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, float]]:
    seen: list[tuple[str, float]] = []

    def fake_run(name: str, argv: Any, **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append((name, float(kw["timeout"])))
        return subprocess.CompletedProcess(list(argv), 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(registry_mod, "run_tool_command", fake_run)
    import jaeger_tools.builtins as builtins_mod

    monkeypatch.setattr(builtins_mod, "run_tool_command", fake_run)
    return seen


def _registry(tmp_path: Path) -> ToolRegistry:
    reg = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(reg, workspace=tmp_path, include_macos=False)
    return reg


def test_shell_default_timeout_stays_short_and_explicit_up_to_600(tmp_path: Path, captured: list) -> None:
    reg = _registry(tmp_path)
    assert reg.execute("shell", {"command": "echo hi"}).ok
    assert captured[-1] == ("shell", 45.0)
    assert reg.execute("shell", {"command": "./jaeger verify ci", "timeout_s": 600}).ok
    assert captured[-1] == ("shell", 600.0)
    assert reg.execute("shell", {"command": "sleep 1", "timeout_s": 5000}).ok
    assert captured[-1] == ("shell", 600.0)
    assert reg.execute("shell", {"command": "sleep 1", "timeout_s": 300}).ok
    assert captured[-1] == ("shell", 300.0)


def test_execute_code_default_timeout_stays_short_and_explicit_up_to_600(tmp_path: Path, captured: list) -> None:
    reg = _registry(tmp_path)
    assert reg.execute("execute_code", {"code": "print(1)"}).ok
    assert captured[-1] == ("execute_code", 30.0)
    assert reg.execute("execute_code", {"code": "print(1)", "timeout_s": 600}).ok
    assert captured[-1] == ("execute_code", 600.0)
    assert reg.execute("execute_code", {"code": "print(1)", "timeout_s": 900}).ok
    assert captured[-1] == ("execute_code", 600.0)
    # Previously capped at 60s; 250s (a full CI run) is now honoured.
    assert reg.execute("execute_code", {"code": "print(1)", "timeout_s": 250}).ok
    assert captured[-1] == ("execute_code", 250.0)

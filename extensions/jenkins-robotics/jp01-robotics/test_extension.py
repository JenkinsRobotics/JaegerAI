"""Isolated pytest suite for extensions/jenkins-robotics/jp01-robotics."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


class _StubContext:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self.tools: dict[str, Any] = {}
        self.slots: dict[str, tuple[str, Any, dict[str, Any]]] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def register_slot(self, slot_type: str, name: str, impl: Any, **kwargs: Any) -> None:
        self.slots[slot_type] = (name, impl, kwargs)


def _load_module() -> Any:
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("jr_jp01_robotics_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_jp01_robotics_register_probe_and_teardown(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("JAEGER_REPOS_ROOT", str(tmp_path))
    jros_dir = tmp_path / "JROS"
    jros_dir.mkdir()
    (jros_dir / "pyproject.toml").write_text("[project]\nname='jros'\n", encoding="utf-8")
    scservo_dir = tmp_path / "SCServo_JR"
    scservo_dir.mkdir()
    (scservo_dir / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")

    mod = _load_module()
    assert len(mod.REPO_SPECS) == 10

    ctx = _StubContext()
    mod.register(ctx)
    assert set(ctx.tools.keys()) == {
        "jp01_robotics_status",
        "jp01_robotics_probe_repo",
        "jp01_robotics_plan_install",
    }
    slot_name, adapter, slot_meta = ctx.slots["connector"]
    assert slot_name == "jenkins-jp01-robotics"
    assert slot_meta["priority"] == 50

    summary = ctx.tools["jp01_robotics_status"]({})
    assert summary["total"] == 10
    assert summary["installed_count"] == 2
    assert summary["missing_count"] == 8

    probe = ctx.tools["jp01_robotics_probe_repo"]({"repo": "SCServo_JR"})
    assert probe["status"] == "installed"
    assert "CMakeLists.txt" in probe["markers"]

    plan = ctx.tools["jp01_robotics_plan_install"]({"repo": "Jaeger-JP01"})
    assert plan["requires_owner_approval"] is True
    assert "Jaeger-JP01.git" in plan["remote_url"]

    caps = adapter.dispatch_action("JROS", "list_capabilities")
    assert "robotics_middleware" in caps["capabilities"]

    mod.teardown()
    assert mod._STATE["adapter"] is None

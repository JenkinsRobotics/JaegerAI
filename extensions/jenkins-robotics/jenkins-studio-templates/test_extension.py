"""Isolated pytest suite for extensions/jenkins-robotics/jenkins-studio-templates."""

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
    spec = importlib.util.spec_from_file_location("jr_studio_templates_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_jenkins_studio_templates_register_probe_and_teardown(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("JAEGER_REPOS_ROOT", str(tmp_path))
    tpl_dir = tmp_path / "template-software-application"
    tpl_dir.mkdir()
    (tpl_dir / "pyproject.toml").write_text("[project]\nname='tpl'\n", encoding="utf-8")

    mod = _load_module()
    assert len(mod.REPO_SPECS) == 8

    ctx = _StubContext()
    mod.register(ctx)
    assert set(ctx.tools.keys()) == {
        "jenkins_studio_templates_status",
        "jenkins_studio_templates_probe_repo",
        "jenkins_studio_templates_plan_install",
    }
    slot_name, adapter, slot_meta = ctx.slots["connector"]
    assert slot_name == "jenkins-studio-templates"
    assert slot_meta["priority"] == 50

    summary = ctx.tools["jenkins_studio_templates_status"]({})
    assert summary["total"] == 8
    assert summary["installed_count"] == 1
    assert summary["missing_count"] == 7

    probe = ctx.tools["jenkins_studio_templates_probe_repo"]({"repo": "template-software-application"})
    assert probe["status"] == "installed"
    assert "pyproject.toml" in probe["markers"]

    local_plan = ctx.tools["jenkins_studio_templates_plan_install"]({"repo": "JaegerAI-Website"})
    assert local_plan["requires_owner_approval"] is True
    assert local_plan["clone_cmd"] == []

    remote_plan = adapter.plan_install("JaegerTemplate")
    assert "JaegerTemplate.git" in remote_plan["remote_url"]

    mod.teardown()
    assert mod._STATE["adapter"] is None

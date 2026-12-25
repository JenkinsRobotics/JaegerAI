"""Isolated pytest suite for extensions/jenkins-robotics/jenkins-fabrication."""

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
    spec = importlib.util.spec_from_file_location("jr_jenkins_fabrication_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_jenkins_fabrication_register_probe_and_teardown(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("JAEGER_REPOS_ROOT", str(tmp_path))
    duet_dir = tmp_path / "Duet2CNC"
    (duet_dir / "firmware").mkdir(parents=True)
    (duet_dir / "README.md").write_text("# Duet2CNC\n", encoding="utf-8")

    mod = _load_module()
    assert len(mod.REPO_SPECS) == 7

    ctx = _StubContext()
    mod.register(ctx)
    assert set(ctx.tools.keys()) == {
        "jenkins_fabrication_status",
        "jenkins_fabrication_probe_repo",
        "jenkins_fabrication_plan_install",
    }
    slot_name, adapter, slot_meta = ctx.slots["connector"]
    assert slot_name == "jenkins-fabrication"
    assert slot_meta["priority"] == 50

    summary = ctx.tools["jenkins_fabrication_status"]({})
    assert summary["total"] == 7
    assert summary["installed_count"] == 1
    assert summary["missing_count"] == 6

    probe = ctx.tools["jenkins_fabrication_probe_repo"]({"repo": "Duet2CNC"})
    assert probe["status"] == "installed"
    assert "firmware" in probe["markers"]
    assert "firmware" in probe["entrypoints"]

    plan = ctx.tools["jenkins_fabrication_plan_install"]({"repo": "JenkinsCNC"})
    assert plan["requires_owner_approval"] is True
    assert "JenkinsCNC.git" in plan["remote_url"]

    denied = adapter.dispatch_action("JenkinsCNC", "install")
    assert denied["ok"] is False
    assert denied["requires_owner_approval"] is True

    mod.teardown()
    assert mod._STATE["adapter"] is None

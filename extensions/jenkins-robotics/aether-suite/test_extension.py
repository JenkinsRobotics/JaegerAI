"""Isolated pytest suite for extensions/jenkins-robotics/aether-suite."""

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
    spec = importlib.util.spec_from_file_location("jr_aether_suite_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_aether_suite_register_probe_and_teardown(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("JAEGER_REPOS_ROOT", str(tmp_path))
    repo_dir = tmp_path / "Aether-CAD"
    repo_dir.mkdir()
    (repo_dir / "pyproject.toml").write_text("[project]\nname='aether-cad'\n", encoding="utf-8")
    (repo_dir / "package.json").write_text("{}\n", encoding="utf-8")

    mod = _load_module()
    assert len(mod.REPO_SPECS) == 8

    ctx = _StubContext()
    mod.register(ctx)
    assert set(ctx.tools.keys()) == {
        "aether_suite_status",
        "aether_suite_probe_repo",
        "aether_suite_plan_install",
    }
    assert "connector" in ctx.slots
    slot_name, adapter, slot_meta = ctx.slots["connector"]
    assert slot_name == "jenkins-aether-suite"
    assert slot_meta["priority"] == 50

    summary = ctx.tools["aether_suite_status"]({})
    assert summary["total"] == 8
    assert summary["installed_count"] == 1
    assert summary["missing_count"] == 7

    cad_probe = ctx.tools["aether_suite_probe_repo"]({"repo": "Aether-CAD"})
    assert cad_probe["status"] == "installed"
    assert "pyproject.toml" in cad_probe["markers"]
    assert "package.json" in cad_probe["markers"]

    plan = ctx.tools["aether_suite_plan_install"]({"repo": "AetherStudio"})
    assert plan["requires_owner_approval"] is True
    assert plan["dry_run"] is True
    assert plan["clone_cmd"][:2] == ["git", "clone"]

    denied = adapter.dispatch_action("AetherStudio", "install", {"owner_approved": False, "dry_run": False})
    assert denied["ok"] is False
    assert denied["requires_owner_approval"] is True

    mod.teardown()
    assert mod._STATE["adapter"] is None

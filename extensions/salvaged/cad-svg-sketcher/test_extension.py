"""Isolated pytest suite for extensions/salvaged/cad-svg-sketcher."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest


class _StubContext:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self.tools: dict[str, Any] = {}
        self.hooks: dict[str, list[Any]] = {}
        self.slots: dict[tuple[str, str], Any] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def on(self, hook_name: str, callback: Any) -> None:
        self.hooks.setdefault(hook_name, []).append(callback)

    def register_slot(self, slot_type: str, name: str, impl: Any, **_kwargs: Any) -> None:
        self.slots[(slot_type, name)] = impl


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("salvaged_cad_svg_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_all_seven_templates_render_valid_1to1_mm_svg() -> None:
    mod = _load_module()
    sketcher = mod.CadSvgSketcher()
    templates = sketcher.list_templates()
    assert len(templates) == 7

    for entry in templates:
        res = sketcher.generate(template=entry["id"], seed=42)
        assert res["template"] == entry["id"]
        assert res["units"] == "mm"
        assert res["scale"] == "1:1"
        assert res["hole_count"] >= 1
        assert res["svg"].startswith('<svg xmlns="http://www.w3.org/2000/svg"')
        assert 'mm"' in res["svg"]
        assert res["svg"].endswith("</svg>\n")


def test_deterministic_seed_and_invalid_template() -> None:
    mod = _load_module()
    sketcher = mod.CadSvgSketcher()
    a = sketcher.generate(template="flange", seed=12345)
    b = sketcher.generate(template="flange", seed=12345)
    assert a["svg"] == b["svg"]

    with pytest.raises(ValueError, match="Unknown CAD template"):
        sketcher.generate(template="nonexistent_part")


def test_register_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext({"default_seed": 99})
    mod.register(ctx)
    assert "generate_cad_sketch" in ctx.tools
    assert "list_cad_templates" in ctx.tools
    assert ("connector", "cad-svg-sketcher") in ctx.slots
    assert "on_config_change" in ctx.hooks

    listing = ctx.tools["list_cad_templates"]({})
    assert len(listing["templates"]) == 7
    out = ctx.tools["generate_cad_sketch"]({"template": "l_bracket"})
    assert out["part_name"] == "L-Bracket"
    assert out["seed"] == 99
    mod.teardown()

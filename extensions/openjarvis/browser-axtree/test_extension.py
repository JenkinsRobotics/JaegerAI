"""Isolated pytest suite for extensions/openjarvis/browser-axtree."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


class _StubContext:
    def __init__(self) -> None:
        self.config: dict[str, Any] = {}
        self.tools: dict[str, Any] = {}
        self.slots: dict[str, Any] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def register_slot(self, slot_type: str, impl: Any) -> None:
        self.slots[slot_type] = impl


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("oj_browser_axtree_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_compresses_verbose_axtree_and_drops_decorative_nodes() -> None:
    mod = _load_module()
    compressor = mod.AXTreeCompressor()

    tree = {
        "role": "RootWebArea",
        "name": "Example App",
        "children": [
            {"role": "generic", "name": "", "children": [{"role": "presentation", "name": ""}]},
            {
                "role": "group",
                "name": "Toolbar",
                "children": [
                    {"role": "textbox", "name": "Search", "value": "", "focusable": True},
                    {"role": "button", "name": "Submit", "focusable": True},
                    {"role": "img", "name": "Decorative Icon", "focusable": False},
                    {"role": "checkbox", "name": "Remember me", "checked": True, "focusable": True},
                ],
            },
        ],
    }

    res = compressor.compress(tree)
    assert res["raw_node_count"] == 8
    assert res["kept_node_count"] == 3
    assert res["reduction_ratio"] > 0.5
    lines = res["compressed_text"].splitlines()
    assert lines[0] == '[1] textbox "Search" value=""'
    assert lines[1] == '[2] button "Submit"'
    assert lines[2] == '[3] checkbox "Remember me" checked=true'


def test_register_tool_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext()
    mod.register(ctx)
    assert "compress_axtree" in ctx.tools
    assert "browser_grounding" in ctx.slots

    res = ctx.tools["compress_axtree"](
        {"tree": {"role": "RootWebArea", "children": [{"role": "button", "name": "Save", "focusable": True}]}}
    )
    assert res["compressed_text"] == '[1] button "Save"'
    mod.teardown()

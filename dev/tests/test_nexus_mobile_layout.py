"""Regression checks for phone-only Nexus navigation layering."""

from __future__ import annotations

import re
from pathlib import Path


CSS = Path(__file__).parents[2] / "jaeger_ai/interfaces/nexus/web/src/app.css"


def _z_index(css: str, selector: str) -> int:
    rules = re.findall(re.escape(selector) + r"\s*\{([^}]+)\}", css, re.DOTALL)
    assert rules, f"missing CSS rule for {selector}"
    for rule in rules:
        if layer := re.search(r"z-index:\s*(\d+)", rule):
            return int(layer.group(1))
    raise AssertionError(f"missing z-index for {selector}")


def test_phone_drawer_controls_stay_above_workspace_toolbar() -> None:
    css = CSS.read_text(encoding="utf-8")
    toolbar = _z_index(css, ".workspace-topbar")

    assert _z_index(css, ".nx-drawer-toggle") > toolbar
    assert _z_index(css, '.nx-app[data-drawer="true"] .nx-sidebar') > toolbar
    assert _z_index(css, ".nx-drawer-shade") > toolbar
    toggle = re.search(r"\.nx-drawer-toggle\s*\{([^}]+)\}", css, re.DOTALL)
    assert toggle and "height: 44px" in toggle.group(1) and "width: 44px" in toggle.group(1)

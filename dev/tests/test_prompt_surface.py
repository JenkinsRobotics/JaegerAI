"""CI tripwire ensuring the committed prompt & toolset surface snapshot matches live code."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("jaeger_prompt_surface", REPO_ROOT / "scripts" / "prompt_surface.py")
assert _SPEC is not None and _SPEC.loader is not None
prompt_surface = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = prompt_surface
_SPEC.loader.exec_module(prompt_surface)


def test_committed_prompt_surface_matches_live_renderer(tmp_path: Path) -> None:
    rendered = tmp_path / "prompt_surface"
    assert prompt_surface.render(rendered) == 0
    diffs = prompt_surface.diff_trees(prompt_surface.SNAPSHOT_DIR, rendered)
    assert not diffs, (
        "Core prompt or default domain toolsets changed without updating the committed snapshot.\n"
        "Run: python scripts/prompt_surface.py render\n"
        + "\n".join(diffs)
    )


def test_prompt_surface_snapshots_use_lf_and_stay_within_token_budget() -> None:
    core_file = prompt_surface.SNAPSHOT_DIR / "core_prompt.txt"
    assert core_file.is_file()
    for snap in sorted(prompt_surface.SNAPSHOT_DIR.iterdir()):
        if snap.is_file():
            assert b"\r\n" not in snap.read_bytes(), f"{snap.name} must use LF line endings"
    core_text = core_file.read_text(encoding="utf-8")
    # Conservative 4 chars/token estimate: core rules must stay lean (< 500 tokens).
    est_tokens = max(1, len(core_text) // 4)
    assert est_tokens < 500, f"Core prompt bloated to ~{est_tokens} tokens (budget < 500)"

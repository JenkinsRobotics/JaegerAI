"""Repository hygiene guard: zero in-repo runtime state, virtualenvs, or legacy shims."""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

FORBIDDEN_ROOT_NAMES = {
    ".venv",
    ".jaeger_ai",
    ".jaeger_agent",
    ".jaeger_os",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "jaeger_ai.egg-info",
}


def test_repo_root_has_zero_runtime_junk() -> None:
    found = [p.name for p in REPO_ROOT.iterdir() if p.name in FORBIDDEN_ROOT_NAMES]
    assert not found, f"Forbidden runtime directories in repo root: {found}"


def test_no_in_repo_ui_dist() -> None:
    assert not list((REPO_ROOT / "packages").glob("jaeger-ui*"))
    assert not (REPO_ROOT / "jaeger_ai/interfaces").exists()


def test_saved_character_cards_stay_out_of_git() -> None:
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "data/character_cards/", "*.character-card.json"],
        cwd=REPO_ROOT,
    ).decode().split("\0")
    private = [name for name in tracked if name and Path(name).parent != Path("examples/character-cards")]
    assert not private, f"Keep personal cards local. Publish neutral examples only: {private}"

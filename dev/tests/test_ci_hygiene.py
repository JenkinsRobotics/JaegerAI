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


def test_all_packages_covered_by_verify_and_ci() -> None:
    """Every `packages/jaeger-*` package must be discovered identically by verify.sh and ci.yml."""
    import importlib.util

    disc_path = REPO_ROOT / "scripts" / "discover_packages.py"
    assert disc_path.is_file(), "Missing scripts/discover_packages.py"
    spec = importlib.util.spec_from_file_location("discover_packages", disc_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    discovered = mod.discover(REPO_ROOT)

    expected_src = sorted(
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "packages").glob("jaeger-*/src")
        if p.is_dir()
    )
    expected_src.extend(
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "packages").glob("jaeger-*")
        if not (p / "src").is_dir() and (p / p.name.replace("-", "_") / "__init__.py").is_file()
    )
    expected_src.sort()
    expected_tests = sorted(
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "packages").glob("jaeger-*/tests")
        if p.is_dir()
    )
    assert discovered["src_paths"] == expected_src
    assert discovered["package_test_paths"] == expected_tests
    assert "tests" in discovered["all_test_paths"]

    verify_sh = (REPO_ROOT / "scripts" / "verify.sh").read_text(encoding="utf-8")
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "discover_packages.py" in verify_sh, "scripts/verify.sh must use scripts/discover_packages.py"
    assert "discover_packages.py" in ci_yml, ".github/workflows/ci.yml must use scripts/discover_packages.py"
    assert "ci)" in verify_sh and "run_ci" in verify_sh, "scripts/verify.sh must provide the `ci` preflight target"
    assert "--import-mode=importlib" in ci_yml, "ci.yml monolithic pytest must use --import-mode=importlib"
    assert 'node-version: "24"' not in ci_yml, "ci.yml must align Node.js version to 22 across nexus and mac-app"

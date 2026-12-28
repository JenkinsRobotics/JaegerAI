"""Strict AST layering guard: standalone packages NEVER import jaeger_ai or retired monoliths."""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

def _discover_standalone_package_src_roots() -> list[str]:
    roots: list[str] = []
    packages_dir = REPO / "packages"
    for pkg_dir in sorted(
        p for p in packages_dir.iterdir() if p.is_dir() and p.name.startswith("jaeger-")
    ):
        src_dir = pkg_dir / "src"
        flat_dir = pkg_dir / pkg_dir.name.replace("-", "_")
        if src_dir.is_dir():
            roots.append(str(src_dir.relative_to(REPO)))
        elif flat_dir.is_dir():
            roots.append(str(flat_dir.relative_to(REPO)))
    return roots


STANDALONE_PACKAGE_SRC_ROOTS = _discover_standalone_package_src_roots()


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


def test_standalone_packages_have_zero_upward_or_legacy_imports() -> None:
    forbidden = {"jaeger_ai", "jaeger_agent", "jaeger_os"}
    violations: list[str] = []
    for rel_root in STANDALONE_PACKAGE_SRC_ROOTS:
        root = REPO / rel_root
        assert root.is_dir(), f"missing standalone package root: {rel_root}"
        for py in sorted(root.rglob("*.py")):
            if "tests" in py.relative_to(root).parts:
                continue
            bad = sorted(_imported_modules(py) & forbidden)
            if bad:
                violations.append(f"{py.relative_to(REPO)}: {bad}")
    assert not violations, "Forbidden upward/legacy imports:\n" + "\n".join(violations)


def test_layering_scan_covers_all_required_standalone_packages() -> None:
    scanned = set(STANDALONE_PACKAGE_SRC_ROOTS)
    for pkg in (
        "jaeger-finance",
        "jaeger-shopping",
        "jaeger-travel",
        "jaeger-worldview",
        "jaeger-status",
    ):
        assert f"packages/{pkg}/src" in scanned, f"{pkg} must be covered by layering scan"


def test_legacy_monoliths_are_deleted() -> None:
    assert not (REPO / "packages/jaeger-agent").exists()
    assert not (REPO / "packages/jaeger-os").exists()
    assert not (REPO / "jaeger_ai/main.py").exists()
    assert not (REPO / "jaeger_ai/core/gateway/session_store.py").exists()

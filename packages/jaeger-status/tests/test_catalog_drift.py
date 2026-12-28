"""Catalog drift, dependency boundary, graph invariant, and hashing tests for jaeger-status."""

from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path

import pytest

from jaeger_contracts import ModuleNode
from jaeger_status import (
    ModuleGraph,
    compute_package_content_hash,
    discover_repo_packages,
    find_repo_root,
    parse_architecture_section8,
)


def _imported_top_level_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


def test_catalog_matches_repo_and_architecture_section8_with_zero_drift() -> None:
    repo_root = find_repo_root()
    repo_packages = set(discover_repo_packages(repo_root))
    arch_entries = parse_architecture_section8(
        repo_root / "docs" / "architecture" / "ARCHITECTURE.md"
    )
    graph = ModuleGraph.from_repo(repo_root, compute_hashes=False)
    graph_packages = set(graph.module_names())

    assert len(repo_packages) == 40
    assert graph_packages == repo_packages
    assert set(arch_entries.keys()) == repo_packages, (
        f"Missing from ARCHITECTURE.md Section 8: {sorted(repo_packages - set(arch_entries))}; "
        f"Phantom in Section 8: {sorted(set(arch_entries) - repo_packages)}"
    )

    status_node = graph.get_node("jaeger-status")
    assert status_node is not None
    assert status_node.category == "core_plumbing"
    assert status_node.python_package == "jaeger_status"
    assert status_node.dependencies == ("jaeger-contracts",)
    assert "module_status.sqlite3" in status_node.owned_state


def test_jaeger_status_dependencies_and_ast_imports_are_strictly_bounded() -> None:
    repo_root = find_repo_root()
    status_dir = repo_root / "packages" / "jaeger-status"
    pyproject = tomllib.loads((status_dir / "pyproject.toml").read_text(encoding="utf-8"))

    assert pyproject["project"]["dependencies"] == ["jaeger-contracts"]

    allowed = set(sys.stdlib_module_names) | {"jaeger_contracts", "jaeger_status"}
    violations: list[str] = []
    for py_file in sorted((status_dir / "src").rglob("*.py")):
        bad = sorted(_imported_top_level_modules(py_file) - allowed)
        if bad:
            violations.append(f"{py_file.relative_to(repo_root)}: {bad}")

    assert not violations, "Disallowed imports in packages/jaeger-status/src:\n" + "\n".join(
        violations
    )


def test_graph_invariants_across_all_40_packages() -> None:
    repo_root = find_repo_root()
    graph = ModuleGraph.from_repo(repo_root, compute_hashes=False)
    names = set(graph.module_names())
    assert len(names) == 40

    # Reverse dependents must exactly mirror forward dependencies for all in-repo packages.
    for mod in graph.module_names():
        for dep in graph.dependencies_of(mod):
            if dep in names:
                assert mod in graph.dependents_of(dep), (
                    f"{mod} depends on {dep} but {dep}.dependents missing {mod}"
                )
        for dependent in graph.dependents_of(mod):
            assert mod in graph.dependencies_of(dependent), (
                f"{mod}.dependents includes {dependent} but {dependent}.dependencies missing {mod}"
            )

    contracts_dependents = set(graph.transitive_dependents("jaeger-contracts"))
    assert {"jaeger-loop", "jaeger-status", "jaeger-gateway"} <= contracts_dependents

    gateway_deps = set(graph.transitive_dependencies("jaeger-gateway"))
    assert {"jaeger-contracts", "jaeger-loop", "jaeger-events"} <= gateway_deps


def test_modules_for_paths_maps_relative_and_absolute_paths() -> None:
    repo_root = find_repo_root()
    graph = ModuleGraph.from_repo(repo_root, compute_hashes=False)

    abs_status_file = str(
        repo_root / "packages" / "jaeger-status" / "src" / "jaeger_status" / "graph.py"
    )
    mapped = graph.modules_for_paths(
        [
            "packages/jaeger-loop/src/jaeger_loop/loop.py",
            "./packages/jaeger-contracts/pyproject.toml",
            abs_status_file,
            "docs/architecture/ARCHITECTURE.md",
            "packages/not-a-real-package/src/foo.py",
        ]
    )
    assert mapped == ("jaeger-contracts", "jaeger-loop", "jaeger-status")


def test_graph_transitive_traversal_is_cycle_safe() -> None:
    nodes = (
        ModuleNode(name="jaeger-a", folder="packages/jaeger-a", dependencies=("jaeger-b",), dependents=("jaeger-b",)),
        ModuleNode(name="jaeger-b", folder="packages/jaeger-b", dependencies=("jaeger-a",), dependents=("jaeger-a",)),
    )
    graph = ModuleGraph(nodes)
    assert graph.transitive_dependencies("jaeger-a") == ("jaeger-b",)
    assert graph.transitive_dependents("jaeger-a") == ("jaeger-b",)


def test_content_hash_is_deterministic_and_detects_changes(tmp_path: Path) -> None:
    pkg_dir = tmp_path / "packages" / "jaeger-demo"
    src_pkg = pkg_dir / "src" / "jaeger_demo"
    src_pkg.mkdir(parents=True)
    (pkg_dir / "pyproject.toml").write_text('[project]\nname = "jaeger-demo"\n', encoding="utf-8")
    (src_pkg / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")

    h1 = compute_package_content_hash(pkg_dir)
    h2 = compute_package_content_hash(pkg_dir)
    assert h1 == h2
    assert len(h1) == 64

    # Ignored artifacts must not affect the content hash.
    pycache = src_pkg / "__pycache__"
    pycache.mkdir()
    (pycache / "__init__.cpython-311.pyc").write_bytes(b"bytecode")
    (src_pkg / ".DS_Store").write_bytes(b"finder-junk")
    egg_info = pkg_dir / "src" / "jaeger_demo.egg-info"
    egg_info.mkdir()
    (egg_info / "PKG-INFO").write_text("Name: jaeger-demo\n", encoding="utf-8")

    assert compute_package_content_hash(pkg_dir) == h1

    # Real source edits must change the content hash.
    (src_pkg / "__init__.py").write_text("VALUE = 2\n", encoding="utf-8")
    h3 = compute_package_content_hash(pkg_dir)
    assert h3 != h1

    # ModuleGraph.compute_package_hash recomputes live hash when repo_root is set.
    node = ModuleNode(
        name="jaeger-demo",
        folder="packages/jaeger-demo",
        content_hash=h1,
    )
    live_graph = ModuleGraph([node], repo_root=tmp_path)
    assert live_graph.compute_package_hash("jaeger-demo") == h3

    static_graph = ModuleGraph([node])
    assert static_graph.compute_package_hash("jaeger-demo") == h1

    with pytest.raises(KeyError):
        live_graph.compute_package_hash("jaeger-missing")

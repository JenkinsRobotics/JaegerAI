"""Prove source installs do not borrow undeclared packages from a developer venv."""

import ast
import re
import runpy
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ROOT / "packages"


def dependencies(package):
    project = tomllib.loads((package / "pyproject.toml").read_text())["project"]
    return {
        re.split(r"[ =<>;\[]", req)[0]
        for req in project.get("dependencies", [])
        if req.startswith("jaeger-")
    }


def test_required_source_imports_declared():
    missing = set()
    for project in PACKAGES.glob("jaeger-*/pyproject.toml"):
        root = project.parent
        declared = dependencies(root) | {root.name}
        for path in (root / "src").rglob("*.py"):
            for stmt in ast.parse(path.read_text()).body:
                if isinstance(stmt, ast.ImportFrom) and not stmt.level:
                    modules = [stmt.module]
                elif isinstance(stmt, ast.Import):
                    modules = [a.name for a in stmt.names]
                else:
                    continue
                for module in modules:
                    name = module.split(".")[0].replace("_", "-")
                    if name.startswith("jaeger-") and name not in declared:
                        missing.add((root.name, name))
    assert not missing, sorted(missing)


def test_profile_dependencies_and_shell_parity():
    setup = runpy.run_path(str(ROOT / "scripts/setup.py"))
    issues = []
    for profile in ("core", "business", "companion", "droid", "full"):
        expected = setup["select_packages"](profile)
        assert len(set(expected)) == len(expected)
        if profile == "core":
            assert {"jaeger-business", "jaeger-embodiment-minecraft"}.isdisjoint(
                expected
            )
        for pkg in expected:
            for dep in dependencies(PACKAGES / pkg) - set(expected):
                issues.append((profile, pkg, dep))
        if sys.platform != "win32":
            dry_run = subprocess.check_output(
                ["bash", "install.sh", "--profile", profile, "--dry-run"],
                cwd=ROOT,
                text=True,
            )
            assert dry_run.split("Would install: ")[1].split() == expected
    assert not issues, issues


def test_release_version_surfaces_stay_aligned():
    import json

    init_tree = ast.parse((ROOT / "jaeger_ai/__init__.py").read_text(encoding="utf-8"))
    pkg_version = next(
        ast.literal_eval(n.value)
        for n in init_tree.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__version__" for t in n.targets)
    )
    toml_version = tomllib.loads((ROOT / "jaeger.toml").read_text(encoding="utf-8"))["app"]["version"]
    ws_text = (ROOT / "packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py").read_text(
        encoding="utf-8"
    )
    assert toml_version == pkg_version
    assert f'gateway_version: str = "{pkg_version}"' in ws_text


def all_declared_jaeger_dependencies(package: Path) -> set[str]:
    project = tomllib.loads((package / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    reqs = list(project.get("dependencies", []) or [])
    for extra_reqs in (project.get("optional-dependencies", {}) or {}).values():
        reqs.extend(extra_reqs or [])
    return {
        re.split(r"[ =<>;\[]", req.strip())[0]
        for req in reqs
        if req.strip().startswith("jaeger-")
    }


def test_all_sibling_imports_declared_in_dependencies_or_optional():
    known_pkgs = {
        p.name for p in PACKAGES.iterdir() if p.is_dir() and p.name.startswith("jaeger-")
    }
    missing: set[tuple[str, str]] = set()
    for project in sorted(PACKAGES.glob("jaeger-*/pyproject.toml")):
        root = project.parent
        declared = all_declared_jaeger_dependencies(root) | {root.name}
        src_dir = root / "src"
        flat_dir = root / root.name.replace("-", "_")
        scan_root = src_dir if src_dir.is_dir() else (flat_dir if flat_dir.is_dir() else None)
        if scan_root is None:
            continue
        for path in sorted(scan_root.rglob("*.py")):
            if "tests" in path.relative_to(scan_root).parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    modules = [node.module]
                elif isinstance(node, ast.Import):
                    modules = [a.name for a in node.names]
                else:
                    continue
                for module in modules:
                    name = module.split(".")[0].replace("_", "-")
                    if name in known_pkgs and name not in declared:
                        missing.add((root.name, name))
    assert not missing, f"Undeclared sibling jaeger-* imports: {sorted(missing)}"


def test_required_sibling_dependency_graph_is_acyclic():
    graph: dict[str, set[str]] = {}
    for project in sorted(PACKAGES.glob("jaeger-*/pyproject.toml")):
        root = project.parent
        graph[root.name] = dependencies(root)

    visiting: set[str] = set()
    visited: set[str] = set()
    cycles: list[list[str]] = []

    def dfs(node: str, trail: list[str]) -> None:
        visiting.add(node)
        for dep in sorted(graph.get(node, ())):
            if dep not in graph:
                continue
            if dep in visiting:
                cycles.append(trail[trail.index(dep) :] + [dep])
            elif dep not in visited:
                dfs(dep, trail + [dep])
        visiting.remove(node)
        visited.add(node)

    for pkg in sorted(graph):
        if pkg not in visited:
            dfs(pkg, [pkg])
    assert not cycles, f"Circular jaeger-* package dependencies: {cycles}"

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
    desktop_version = json.loads(
        (ROOT / "frontend/web/apps/desktop/package.json").read_text(encoding="utf-8")
    )["version"]
    ws_text = (ROOT / "packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py").read_text(
        encoding="utf-8"
    )
    assert toml_version == pkg_version
    assert desktop_version == pkg_version
    assert f'gateway_version: str = "{pkg_version}"' in ws_text

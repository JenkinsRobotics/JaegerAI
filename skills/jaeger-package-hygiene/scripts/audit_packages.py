#!/usr/bin/env python3
"""
Deterministic AST + isolated-import auditor for all standalone packages under packages/jaeger-*.
Detects Golden Rule #2 layering violations (jaeger_ai, jaeger_agent, jaeger_os), broken standalone
imports, and pytest test-module basename collisions.
"""
import argparse
import ast
import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

FORBIDDEN_ROOTS = frozenset({"jaeger_ai", "jaeger_agent", "jaeger_os"})


def resolve_packages_dir(raw: str | None) -> Path:
    if raw:
        return Path(raw).expanduser().resolve()
    cwd_pkg = Path.cwd() / "packages"
    if cwd_pkg.is_dir():
        return cwd_pkg
    fallback = Path.home() / "GitHub" / "JaegerAI" / "packages"
    return fallback if fallback.is_dir() else cwd_pkg


def find_forbidden_imports(py_file: Path) -> list[dict]:
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    except SyntaxError as exc:
        return [{"line": exc.lineno or 0, "module": "<syntax-error>", "detail": str(exc)}]
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_ROOTS:
                    hits.append({"line": node.lineno, "module": alias.name})
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in FORBIDDEN_ROOTS:
                hits.append({"line": node.lineno, "module": node.module})
    return hits


def detect_module_name(pkg_dir: Path) -> str | None:
    src = pkg_dir / "src"
    search_root = src if src.is_dir() else pkg_dir
    for child in sorted(search_root.iterdir()):
        if child.is_dir() and (child / "__init__.py").is_file() and child.name.startswith("jaeger_"):
            return child.name
    return None


def probe_import(pkg_dir: Path, mod_name: str) -> dict:
    py_path = str(pkg_dir / "src") if (pkg_dir / "src").is_dir() else str(pkg_dir)
    clean_env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": py_path}
    proc = subprocess.run(
        [sys.executable, "-c", f"import {mod_name}; print('OK')"],
        capture_output=True,
        text=True,
        env=clean_env,
        timeout=15,
    )
    if proc.returncode == 0:
        return {"ok": True, "module": mod_name}
    err = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["unknown import error"]
    return {"ok": False, "module": mod_name, "error": err[0]}


def audit_packages(packages_dir: Path) -> dict:
    pkg_dirs = sorted(p for p in packages_dir.iterdir() if p.is_dir() and p.name.startswith("jaeger-"))
    prod_violations = []
    test_violations = []
    import_failures = []
    test_basenames = defaultdict(list)

    for pkg in pkg_dirs:
        mod = detect_module_name(pkg)
        if mod:
            res = probe_import(pkg, mod)
            if not res["ok"]:
                import_failures.append({"package": pkg.name, **res})

        for py_file in sorted(pkg.rglob("*.py")):
            if any(part in ("__pycache__", ".venv", "node_modules", "build", "dist") for part in py_file.parts):
                continue
            rel = str(py_file.relative_to(packages_dir))
            is_test = "tests" in py_file.parts or py_file.name.startswith("test_")
            if py_file.name.startswith("test_") and not (py_file.parent / "__init__.py").is_file():
                test_basenames[py_file.name].append(rel)

            hits = find_forbidden_imports(py_file)
            for h in hits:
                entry = {"package": pkg.name, "file": rel, **h}
                if is_test:
                    test_violations.append(entry)
                else:
                    prod_violations.append(entry)

    collisions = {name: paths for name, paths in sorted(test_basenames.items()) if len(paths) > 1}
    return {
        "schemaVersion": 1,
        "packagesDir": str(packages_dir),
        "summary": {
            "packagesScanned": len(pkg_dirs),
            "prodLayeringViolations": len(prod_violations),
            "testLayeringViolations": len(test_violations),
            "standaloneImportFailures": len(import_failures),
            "pytestBasenameCollisions": len(collisions),
        },
        "prodViolations": prod_violations,
        "testViolations": test_violations,
        "importFailures": import_failures,
        "pytestBasenameCollisions": collisions,
    }


def render_md(report: dict) -> str:
    s = report["summary"]
    lines = [
        "# Jaeger Standalone Package Hygiene Report",
        "",
        "| Check | Count |",
        "| :--- | ---: |",
        f"| Packages Scanned | {s['packagesScanned']} |",
        f"| Production Layering Violations (`src`) | **{s['prodLayeringViolations']}** |",
        f"| Test Layering Violations (`tests`) | **{s['testLayeringViolations']}** |",
        f"| Standalone Import Failures | **{s['standaloneImportFailures']}** |",
        f"| Pytest Basename Collisions | **{s['pytestBasenameCollisions']}** |",
        "",
    ]
    if report["prodViolations"]:
        lines.append("## Production Layering Violations")
        for v in report["prodViolations"]:
            lines.append(f"- `{v['file']}:{v['line']}` imports `{v['module']}`")
        lines.append("")
    if report["testViolations"]:
        lines.append("## Test Layering Violations")
        for v in report["testViolations"]:
            lines.append(f"- `{v['file']}:{v['line']}` imports `{v['module']}`")
        lines.append("")
    if report["importFailures"]:
        lines.append("## Standalone Import Failures")
        for f in report["importFailures"]:
            lines.append(f"- `{f['package']}` (`{f['module']}`): `{f['error']}`")
        lines.append("")
    if report["pytestBasenameCollisions"]:
        lines.append("## Pytest Basename Collisions (Missing `__init__.py` Isolation)")
        for name, paths in report["pytestBasenameCollisions"].items():
            lines.append(f"- `{name}`: " + ", ".join(f"`{p}`" for p in paths))
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Audit standalone packages under packages/jaeger-*")
    ap.add_argument("--packages-dir", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--fail-on-violation", action="store_true")
    args = ap.parse_args()

    packages_dir = resolve_packages_dir(args.packages_dir)
    report = audit_packages(packages_dir)
    if args.out:
        out_dir = Path(args.out).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "package-hygiene-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        (out_dir / "package-hygiene-report.md").write_text(render_md(report), encoding="utf-8")
        print(f"Wrote package hygiene report to {out_dir}")

    print(json.dumps(report["summary"], indent=2))

    if args.self_test:
        assert report["summary"]["packagesScanned"] >= 20, "Expected >= 20 jaeger-* packages"
        print("SELF-TEST PASSED ✓")

    if args.fail_on_violation:
        s = report["summary"]
        if s["prodLayeringViolations"] or s["standaloneImportFailures"]:
            sys.exit(1)


if __name__ == "__main__":
    main()

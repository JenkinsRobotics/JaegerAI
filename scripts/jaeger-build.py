#!/usr/bin/env python3
"""Unified 4-tier self-builder for JaegerAI (UI, Backend, Mac App, All).

Guarantees strict Vite build ordering so Nexus UI (`:8798`), its embedded
`workspace-bundle`, and the standalone Main Screen (`:8790`) never clobber
each other and never leave in-repo `dist/` or `__pycache__` junk behind.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
VENV_PY = Path(os.environ.get("JAEGER_VENV") or Path.home() / ".jaeger" / "venv").expanduser() / "bin" / "python"
NEXUS_DIST = Path.home() / ".cache" / "jaeger" / "nexus-ui" / "dist"
MAINSCREEN_DIST = Path.home() / ".cache" / "jaeger" / "ui-rebuild-mainscreen" / "dist"


def _run(cmd: list[str], *, cwd: Path, timeout: float = 180.0) -> dict[str, Any]:
    t0 = time.monotonic()
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPYCACHEPREFIX": str(Path.home() / ".cache" / "jaeger" / "pycache"),
    }
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return {
        "cmd": " ".join(cmd),
        "cwd": str(cwd),
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "stdout_tail": (proc.stdout or "").strip()[-800:],
        "stderr_tail": (proc.stderr or "").strip()[-800:],
    }


def build_ui(*, skip_tests: bool = False) -> dict[str, Any]:
    """Verify & build unified Studio SPA, standalone @jaeger/ui-*, and Nexus compat mount."""
    nexus_web = REPO_ROOT / "jaeger_ai" / "interfaces" / "nexus" / "web"
    studio_ui = REPO_ROOT / "jaeger_ai" / "interfaces" / "ui"
    studio_web = REPO_ROOT / "jaeger_ai" / "interfaces" / "studio" / "web"
    py = str(VENV_PY if VENV_PY.is_file() else Path(sys.executable))
    steps: list[dict[str, Any]] = []

    plan: list[tuple[str, list[str], Path]] = [
        ("studio_typecheck", ["npm", "run", "typecheck"], studio_web),
    ]
    if not skip_tests:
        plan.append(("studio_tests", ["npm", "test"], studio_web))
    plan.extend([
        ("studio_vite_build", ["npm", "run", "build"], studio_web),
        (
            "studio_bundle",
            [py, "-B", "-c", "from jaeger_ai.interfaces.studio.build import build; build()"],
            REPO_ROOT,
        ),
        ("theme_literals", ["node", "scripts/check-theme-literals.mjs"], studio_ui),
        ("ui_typecheck", ["npm", "run", "typecheck"], studio_ui),
    ])
    if not skip_tests:
        plan.append(("ui_tests", ["npm", "test"], studio_ui))
    plan.extend([
        (
            "workspace_bundle",
            [
                "npx",
                "vite",
                "build",
                "--base",
                "/workspace-bundle/",
                "--outDir",
                str(NEXUS_DIST / "workspace-bundle"),
                "--configLoader",
                "runner",
            ],
            studio_ui,
        ),
        (
            "mainscreen_bundle",
            [
                "npx",
                "vite",
                "build",
                "--outDir",
                str(MAINSCREEN_DIST),
                "--configLoader",
                "runner",
            ],
            studio_ui,
        ),
        (
            "no_mock_check",
            ["node", str(studio_ui / "scripts" / "check-no-mock.mjs")],
            MAINSCREEN_DIST.parent,
        ),
        ("nexus_typecheck", ["./node_modules/.bin/tsc", "--noEmit"], nexus_web),
    ])
    if not skip_tests:
        plan.append(("nexus_tests", ["npm", "test"], nexus_web))
    plan.append(("nexus_build", ["npm", "run", "build"], nexus_web))

    for name, cmd, cwd in plan:
        res = _run(cmd, cwd=cwd)
        res["step"] = name
        steps.append(res)
        if not res["ok"]:
            return {"ok": False, "target": "ui", "failed_step": name, "steps": steps}
    return {"ok": True, "target": "ui", "steps": steps}


def build_backend(*, full: bool = False) -> dict[str, Any]:
    """Run Python import preflight, strict package layering check, and targeted or full pytest."""
    py = str(VENV_PY if VENV_PY.is_file() else Path(sys.executable))
    steps: list[dict[str, Any]] = []

    preflight = _run(
        [
            py,
            "-B",
            "-c",
            "import jaeger_gateway, jaeger_cognition, jaeger_macos, jaeger_mcp, jaeger_tools, jaeger_loop; print('ok')",
        ],
        cwd=REPO_ROOT,
        timeout=30.0,
    )
    preflight["step"] = "import_preflight"
    steps.append(preflight)
    if not preflight["ok"]:
        return {"ok": False, "target": "backend", "failed_step": "import_preflight", "steps": steps}

    ruff_bin = (VENV_PY.parent / "ruff") if VENV_PY.is_file() else None
    if ruff_bin and ruff_bin.is_file():
        lint = _run(
            [str(ruff_bin), "check", "--no-cache", "packages/", "jaeger_ai/", "--select", "E9,F63,F7,F82,F811"],
            cwd=REPO_ROOT,
            timeout=60.0,
        )
        lint["step"] = "ruff_critical"
        steps.append(lint)
        if not lint["ok"]:
            return {"ok": False, "target": "backend", "failed_step": "ruff_critical", "steps": steps}

    pytest_targets = (
        ["packages", "dev/tests"]
        if full
        else [
            "dev/tests/test_package_layering.py",
            "packages/jaeger-cognition/tests",
            "packages/jaeger-gateway/tests/test_agent_bus.py",
            "packages/jaeger-gateway/tests/test_gateway.py",
            "packages/jaeger-gateway/tests/test_subagent_delegation_e2e.py",
            "packages/jaeger-gateway/tests/test_agent_handoff_e2e.py",
            "packages/jaeger-macos/tests/test_apple_home.py",
        ]
    )
    tests = _run(
        [py, "-B", "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", *pytest_targets],
        cwd=REPO_ROOT,
        timeout=240.0,
    )
    tests["step"] = "pytest"
    steps.append(tests)
    return {"ok": tests["ok"], "target": "backend", "failed_step": None if tests["ok"] else "pytest", "steps": steps}


def build_mac_app() -> dict[str, Any]:
    """Rebuild the ~/Applications/Jaeger AI.app bundle."""
    py = str(VENV_PY if VENV_PY.is_file() else Path(sys.executable))
    res = _run([py, "-B", "scripts/build-jaeger-mac-app.py"], cwd=REPO_ROOT, timeout=180.0)
    res["step"] = "build_mac_app"
    return {"ok": res["ok"], "target": "mac-app", "steps": [res]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified JaegerAI self-builder (ui | frontend | backend | mac-app | all)")
    parser.add_argument("target", nargs="?", default="all", choices=["ui", "frontend", "backend", "mac-app", "all"])
    parser.add_argument("--full", action="store_true", help="Run full backend pytest suite instead of fast core suite.")
    parser.add_argument("--skip-tests", action="store_true", help="Skip npm tests during UI build.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON summary.")
    args = parser.parse_args()

    results: list[dict[str, Any]] = []
    ok = True
    if args.target in ("backend", "all"):
        r = build_backend(full=args.full)
        results.append(r)
        ok = ok and r["ok"]
    if ok and args.target in ("ui", "frontend", "all"):
        r = build_ui(skip_tests=args.skip_tests)
        results.append(r)
        ok = ok and r["ok"]
    if ok and args.target == "mac-app":
        r = build_mac_app()
        results.append(r)
        ok = ok and r["ok"]

    summary = {"ok": ok, "target": args.target, "results": results}
    if args.as_json:
        print(json.dumps(summary, indent=2))
    else:
        for group in results:
            for st in group.get("steps", []):
                mark = "✓" if st["ok"] else "✕"
                print(f" {mark} [{group['target']}] {st['step']} ({st['elapsed_s']}s)")
                if not st["ok"]:
                    print(st.get("stderr_tail") or st.get("stdout_tail"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

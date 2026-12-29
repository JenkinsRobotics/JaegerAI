#!/usr/bin/env python3
"""Run JaegerAI build verification."""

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


def main() -> int:
    parser = argparse.ArgumentParser(description="JaegerAI build verification")
    parser.add_argument("target", nargs="?", default="all", choices=["ui", "frontend", "backend", "mac-app", "all"])
    parser.add_argument("--full", action="store_true", help="Run full backend pytest suite instead of fast core suite.")
    parser.add_argument("--skip-tests", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON summary.")
    args = parser.parse_args()

    results = []
    if args.target in ('backend', 'all'):
        results.append(build_backend(full=args.full))
    if args.target == 'mac-app':
        parser.error('Use scripts/build-macos-release.py for macOS packaging.')
    if args.target in ('ui', 'frontend', 'all') and all(r['ok'] for r in results):
        step = _run([sys.executable, '-B', 'scripts/build-webui.py', '--verify'],
                    cwd=REPO_ROOT, timeout=600.0)
        step['step'] = 'verify and publish Nexus'
        results.append({'target': 'ui', 'ok': step['ok'], 'steps': [step]})
    ok = all(r['ok'] for r in results)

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

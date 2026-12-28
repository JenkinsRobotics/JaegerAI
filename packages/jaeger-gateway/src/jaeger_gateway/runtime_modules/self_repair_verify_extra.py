"""Extra self-repair verification stages: frontend/nexus checks and full CI (BUG-117)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any
from collections.abc import Callable, Sequence

NEXUS_PREFIX = "frontend/nexus/"
NEXUS_TSC_TIMEOUT_S = 240.0
NEXUS_TEST_TIMEOUT_S = 420.0
FULL_CI_TIMEOUT_S = 900.0

CheckRunner = Callable[..., bool]


def touches_nexus(changed: Sequence[str]) -> bool:
    return any(str(p).replace("\\", "/").lstrip("./").startswith(NEXUS_PREFIX) for p in changed)


def _record_failure(checks: list[dict[str, Any]], name: str, error: str) -> bool:
    checks.append({"name": name, "ok": False, "returncode": None, "output_tail": error})
    return False


def run_extra_checks(
    wt_path: Path,
    changed: Sequence[str],
    checks: list[dict[str, Any]],
    run_check: CheckRunner,
    *,
    full_ci: bool = False,
) -> bool:
    """Run nexus typecheck/tests when frontend/nexus changed, then full CI when requested."""
    if touches_nexus(changed):
        nexus = wt_path / "frontend" / "nexus"
        if not (nexus / "package.json").is_file():
            return _record_failure(checks, "nexus_tsc", f"frontend/nexus/package.json missing in {nexus}")
        tsc = nexus / "node_modules" / ".bin" / "tsc"
        npx = shutil.which("npx")
        npm = shutil.which("npm")
        if not tsc.is_file():
            return _record_failure(checks, "nexus_tsc", f"frontend/nexus dependencies missing ({tsc}); install them in the worktree first.")
        if not npx or not npm:
            return _record_failure(checks, "nexus_tsc", "npx/npm not found on PATH; cannot verify frontend/nexus.")
        # --no-install keeps npx from fetching packages over the network.
        if not _safe_run(checks, run_check, "nexus_tsc", [npx, "--no-install", "tsc", "--noEmit"], NEXUS_TSC_TIMEOUT_S, nexus):
            return False
        if not _safe_run(checks, run_check, "nexus_test", [npm, "test"], NEXUS_TEST_TIMEOUT_S, nexus):
            return False
    if full_ci:
        launcher = wt_path / "jaeger"
        if not launcher.is_file():
            return _record_failure(checks, "full_ci", f"./jaeger launcher missing in {wt_path}")
        if not _safe_run(checks, run_check, "full_ci", [str(launcher), "verify", "ci"], FULL_CI_TIMEOUT_S, wt_path):
            return False
    return True


def _safe_run(
    checks: list[dict[str, Any]],
    run_check: CheckRunner,
    name: str,
    cmd: list[str],
    timeout_s: float,
    cwd: Path,
) -> bool:
    try:
        return bool(run_check(name, cmd, timeout_s=timeout_s, cwd=cwd))
    except subprocess.TimeoutExpired:
        return _record_failure(checks, name, f"{name} timed out after {timeout_s:.0f}s")
    except OSError as exc:
        return _record_failure(checks, name, f"{name} could not start: {exc}")


__all__ = ["FULL_CI_TIMEOUT_S", "run_extra_checks", "touches_nexus"]

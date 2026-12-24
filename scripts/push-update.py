#!/usr/bin/env python3
"""Push local JaegerAI repo changes to the live running Mac Gateway and WebUI.

Steps:
1. Build frontend/nexus into ~/.cache/jaeger/web/current (unless --backend-only)
   and remove any in-repo frontend/nexus/dist so Gateway mounts the external cache.
2. Restart com.jenkinsrobotics.jaeger-gateway via launchctl kickstart -k
   (falls back to `./jaeger restart` if launchd job is not loaded).
3. Wait for http://127.0.0.1:33418/health to report ok=true with a new PID,
   query authenticated health via the local loopback key, and write
   ~/.jaeger/build-provenance.json.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
LAUNCHD_LABEL = "com.jenkinsrobotics.jaeger-gateway"
HEALTH_URL = "http://127.0.0.1:33418/health"
GATEWAY_PORT = 33418
logger = logging.getLogger(__name__)


def _state_dir() -> Path:
    override = os.environ.get("JAEGER_STATE_DIR", "").strip()
    return Path(override).expanduser().resolve() if override else (Path.home() / ".jaeger")


def _local_auth_headers() -> dict[str, str]:
    try:
        from jaeger_gateway.web_login import local_client_headers

        return local_client_headers(_state_dir(), GATEWAY_PORT)
    except Exception:  # noqa: BLE001
        logger.debug("Local client auth headers unavailable", exc_info=True)
        return {}


def _git_head() -> str:
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short=9", "HEAD"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return proc.stdout.strip()


def _build_webui(verify: bool) -> None:
    cmd = [sys.executable, "-B", str(REPO_ROOT / "scripts" / "build-webui.py")]
    if verify:
        cmd.append("--verify")
    subprocess.run(cmd, cwd=str(REPO_ROOT), timeout=300, check=True)
    # Remove in-repo dist so Gateway mounts ~/.cache/jaeger/web/current and repo stays clean.
    in_repo_dist = REPO_ROOT / "frontend" / "nexus" / "dist"
    if in_repo_dist.exists():
        shutil.rmtree(in_repo_dist, ignore_errors=True)


def _restart_gateway() -> str:
    uid = os.getuid()
    target = f"gui/{uid}/{LAUNCHD_LABEL}"
    probe = subprocess.run(
        ["launchctl", "print", target],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if probe.returncode == 0:
        subprocess.run(["launchctl", "kickstart", "-k", target], timeout=15, check=True)
        return f"launchctl kickstart -k {target}"
    subprocess.run([str(REPO_ROOT / "jaeger"), "restart"], cwd=str(REPO_ROOT), timeout=60, check=True)
    return "./jaeger restart"


def _fetch_health() -> dict[str, Any]:
    req = urllib.request.Request(HEALTH_URL, headers=_local_auth_headers())
    with urllib.request.urlopen(req, timeout=3.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _wait_health(old_pid: int | None, timeout_s: float = 30.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last_err = "not checked"
    while time.monotonic() < deadline:
        try:
            data = _fetch_health()
            pid = data.get("pid")
            if data.get("ok") and (old_pid is None or pid != old_pid):
                return data
        except (OSError, ValueError, urllib.error.URLError) as exc:
            last_err = str(exc)
            logger.debug("Waiting for gateway health: %s", exc)
        time.sleep(0.5)
    raise RuntimeError(f"Gateway did not become healthy within {timeout_s:.0f}s ({last_err})")


def _current_pid() -> int | None:
    try:
        data = _fetch_health()
        pid = data.get("pid")
        return int(pid) if isinstance(pid, int) else None
    except (OSError, ValueError, urllib.error.URLError):
        logger.debug("Gateway not currently reachable before restart", exc_info=True)
        return None


def _record_provenance(benchmark_revision: str | None = None) -> dict[str, Any] | None:
    try:
        from jaeger_gateway.build_provenance import collect_build_provenance, write_provenance_receipt

        receipt = collect_build_provenance(
            state_dir=_state_dir(),
            repo_root=REPO_ROOT,
            benchmark_revision=benchmark_revision,
        )
        write_provenance_receipt(_state_dir(), receipt)
        return receipt
    except Exception:  # noqa: BLE001
        logger.debug("Could not write build provenance receipt", exc_info=True)
        return None


def _run_live_alignment_gate(*, skip_browser: bool = False) -> None:
    cmd = [sys.executable, "-B", str(REPO_ROOT / "scripts" / "live_alignment_gate.py")]
    if skip_browser:
        cmd.append("--skip-browser")
    subprocess.run(cmd, cwd=str(REPO_ROOT), timeout=60, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-only", action="store_true", help="Skip rebuilding frontend/nexus.")
    parser.add_argument("--verify-ui", action="store_true", help="Run npm test during WebUI build.")
    parser.add_argument("--skip-live-gate", action="store_true", help="Skip post-deploy cross-surface alignment gate.")
    parser.add_argument("--skip-browser", action="store_true", help="Skip Playwright check inside the live alignment gate.")
    parser.add_argument("--timeout", type=float, default=30.0, help="Seconds to wait for /health.")
    parser.add_argument("--benchmark-revision", default="", help="Optional benchmark commit SHA to record.")
    args = parser.parse_args()

    head = _git_head()
    old_pid = _current_pid()
    if not args.backend_only:
        print("1/4 Building Nexus WebUI into ~/.cache/jaeger/web/current ...")
        _build_webui(verify=args.verify_ui)
    else:
        print("1/4 Skipping WebUI build (--backend-only).")

    print("2/4 Restarting Jaeger Gateway ...")
    method = _restart_gateway()
    print(f"    restarted via: {method}")

    print("3/4 Waiting for live /health ...")
    health = _wait_health(old_pid, timeout_s=args.timeout)
    if not args.skip_live_gate:
        print("4/4 Running live cross-surface alignment & UI gate ...")
        _run_live_alignment_gate(skip_browser=args.skip_browser)
    else:
        print("4/4 Skipping live alignment gate (--skip-live-gate).")
    receipt = _record_provenance(benchmark_revision=args.benchmark_revision.strip() or None)
    prov_tag = f" provenance={receipt['receipt_sha256'][:12]} webui={receipt.get('frontend_artifact_id')}" if receipt else ""
    print(
        f"LIVE OK: pid={health.get('pid')} (was {old_pid}) "
        f"commit={health.get('git_commit') or head} model={health.get('model')} "
        f"all_green={health.get('all_green')}{prov_tag}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

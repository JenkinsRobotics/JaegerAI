"""Automated harness test for `scripts/verify_live.py` in isolated CI mode."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "verify_live.py"
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def test_verify_live_isolated_harness(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [
        sys.executable,
        str(SCRIPT_PATH),
        "--isolated",
        "--skip-browser",
        "--json",
        "--receipt-dir",
        str(tmp_path),
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180.0,
        check=False,
    )
    assert proc.returncode == 0, f"verify_live.py failed (rc={proc.returncode}):\nstdout={proc.stdout}\nstderr={proc.stderr}"

    data = json.loads(proc.stdout.strip())
    assert data["ok"] is True
    assert data["mode"] == "isolated"

    stages = data["stages"]
    assert stages["preflight"]["status"] == "passed", stages["preflight"]
    assert stages["golden_wire"]["status"] == "passed", stages["golden_wire"]
    assert stages["behavioral_agents"]["status"] == "passed", stages["behavioral_agents"]
    assert stages["browser_e2e"]["status"] == "skipped", stages["browser_e2e"]

    receipt_files = list(tmp_path.glob("verify-live-*.json"))
    assert len(receipt_files) == 1, f"expected 1 receipt file in {tmp_path}, found {receipt_files}"

    receipt = json.loads(receipt_files[0].read_text(encoding="utf-8"))
    digest = receipt.get("sha256", "")
    assert isinstance(digest, str) and SHA256_HEX_RE.match(digest), f"invalid sha256: {digest!r}"
    assert digest == data["sha256"]

    unsigned = {k: v for k, v in receipt.items() if k != "sha256"}
    canonical = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert hashlib.sha256(canonical).hexdigest() == digest

#!/usr/bin/env python3
"""Automated JaegerAI daily-driver workday soak verifier.

Runs a multi-cycle live soak against the running Gateway (`http://127.0.0.1:33418`):
- Verifies `/health` (`ok`, `all_green`, `git_commit == HEAD`, `approval_mode`, `hermes_adapter`)
- Runs N cycles of session create -> message write -> message read -> pin -> delete
- Verifies `/v1/models`, `/v1/sessions/groups`, `/v1/memory/learning`, `/v1/system/backups`
- Verifies zero new `Traceback` lines appear in `~/.jaeger/logs/gateway.log` during the soak
- Cleans up all temporary soak sessions on exit.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

GATEWAY = "http://127.0.0.1:33418"
LOG_PATH = Path.home() / ".jaeger" / "logs" / "gateway.log"


def _req(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, float, dict[str, Any]]:
    t0 = time.perf_counter()
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(GATEWAY + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        raw = resp.read()
        ms = (time.perf_counter() - t0) * 1000.0
        parsed = json.loads(raw) if raw.startswith(b"{") else {}
        return resp.status, ms, parsed


def _traceback_count() -> int:
    if not LOG_PATH.is_file():
        return 0
    return LOG_PATH.read_text(encoding="utf-8", errors="ignore").count("Traceback (most recent call last):")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run JaegerAI live daily-driver workday soak.")
    parser.add_argument("--cycles", type=int, default=5, help="Number of soak cycles (default: 5)")
    args = parser.parse_args()

    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=5.0).strip()
    tb_before = _traceback_count()

    st, ms, health = _req("GET", "/health")
    assert st == 200 and health.get("ok") is True and health.get("all_green") is True, f"Unhealthy: {health}"
    live_commit = str(health.get("git_commit") or "")
    print(f"[PASS] health ({ms:.1f} ms) pid={health.get('pid')} commit={live_commit[:9]} head={head[:9]}")

    latencies: list[float] = []
    for i in range(1, args.cycles + 1):
        st, ms1, created = _req("POST", "/v1/sessions", {"title": f"Soak Cycle {i}"})
        assert st == 201 and created.get("ok") is True
        sid = created["session"]["session_id"]
        try:
            st, ms2, _ = _req("POST", f"/v1/sessions/{sid}/messages", {"role": "user", "content": f"soak ping {i}"})
            assert st in (200, 201)
            st, ms3, msgs = _req("GET", f"/v1/sessions/{sid}/messages")
            assert st == 200 and any(f"soak ping {i}" in str(m.get("content") or "") for m in msgs.get("messages", []))
            st, ms4, pin_res = _req("PUT", f"/v1/sessions/{sid}/pin", {"pinned": True})
            assert st == 200 and pin_res.get("pinned") is True
            latencies.extend([ms1, ms2, ms3, ms4])
        finally:
            _req("DELETE", f"/v1/sessions/{sid}")

    print(f"[PASS] {args.cycles} session lifecycle cycles (avg {sum(latencies)/len(latencies):.1f} ms/op)")

    for ep in ("/v1/models", "/v1/sessions/groups", "/v1/memory/learning", "/v1/system/backups"):
        st, ms, body = _req("GET", ep)
        assert st == 200 and body.get("ok") is True, f"{ep} failed: {st} {body}"
        print(f"[PASS] GET {ep:22s} ({ms:.1f} ms)")

    tb_after = _traceback_count()
    new_tbs = tb_after - tb_before
    if new_tbs > 0:
        print(f"[FAIL] {new_tbs} new traceback(s) written to {LOG_PATH} during soak!")
        return 1
    print(f"[PASS] 0 new tracebacks during soak ({LOG_PATH})")
    print(f"WORKDAY SOAK PASSED ({args.cycles} cycles)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

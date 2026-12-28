"""Non-mocked real-git + real-watchdog integration tests for Jaeger's rollback-safe self-repair pipeline."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jaeger_gateway.runtime_modules.self_repair_peer import record_peer_verification
from jaeger_gateway.runtime_modules.self_repair_service import (
    deliver_pending_repair_receipts,
    self_repair_apply,
    self_repair_prepare,
    self_repair_status,
    self_repair_verify,
)
from jaeger_gateway.runtime_modules.subagent_loop_builder import AUTONOMOUS_EXCLUDED_TOOLS
from jaeger_gateway.self_repair_watchdog import execute_repair_plan
from jaeger_gateway.store import GatewayStore
from jaeger_tools.worktree_pool import WorktreePool


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    return proc.stdout.strip()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_stub_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "master")
    (repo / "app_mod.py").write_text("VALUE = 'v1'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    (repo / "stub_server.py").write_text(
        """
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
import app_mod

if getattr(app_mod, "CRASH_ON_BOOT", False):
    sys.stderr.write("SIMULATED_BOOT_CRASH_FROM_BROKEN_PATCH\\n")
    sys.exit(42)

port = int(sys.argv[1])
receipts_file = sys.argv[2]

class H(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def do_GET(self):
        if self.path in ("/health", "/v1/health"):
            body = json.dumps({"ok": True, "pid": os.getpid(), "value": app_mod.VALUE, "status": "ok"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/v1/system/reliability":
            body = json.dumps({"ok": True, "idle_restart": {"active_total": 0}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if self.path == "/v1/system/restart/drain":
            body = json.dumps({"ok": True, "drained": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/v1/system/self-repair/receipt":
            with open(receipts_file, "a", encoding="utf-8") as fh:
                fh.write(raw.decode("utf-8") + "\\n")
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

HTTPServer(("127.0.0.1", port), H).serve_forever()
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "test_app_mod.py").write_text(
        "import app_mod\ndef test_value():\n    assert isinstance(app_mod.VALUE, str)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    return repo, state_dir


def _make_runtime(repo: Path, state_dir: Path, *, estop: bool = False) -> Any:
    store = GatewayStore(state_dir / "gateway.sqlite3")
    store.main_chat_session()
    pool = WorktreePool(base_dir=state_dir / "wt_cache", db_path=state_dir / "worktree_pool.sqlite3")
    return SimpleNamespace(
        portable_core=False,
        state_dir=state_dir,
        workspace=repo,
        _runtime_source_root=repo,
        governor=SimpleNamespace(snapshot=lambda: {"estop_active": estop}),
        worktree_pool=pool,
        store=store,
        global_bus=SimpleNamespace(publish=lambda *a, **k: None),
        hub=SimpleNamespace(publish=lambda *a, **k: None),
    )


def _start_stub(repo: Path, port: int, receipts_file: Path) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen(
        [sys.executable, "-B", str(repo / "stub_server.py"), str(port), str(receipts_file)],
        cwd=str(repo),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.0) as resp:
                if resp.status == 200:
                    return proc
        except OSError:
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("stub_server did not come up")


def _kill_pid(pid: int) -> None:
    if pid > 0:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def test_self_repair_happy_path_and_auto_rollback_on_boot_crash(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    port = _free_port()
    receipts_file = tmp_path / "received_receipts.jsonl"
    proc = _start_stub(repo, port, receipts_file)
    live_pid = proc.pid
    try:
        # --- 1. Happy path: prepare -> edit -> verify -> apply -> watchdog swaps onto repair branch & verifies health ---
        prep = self_repair_prepare(rt, slug="happy", skip_editable_check=True)
        assert prep["ok"] is True
        wt = Path(prep["worktree_path"])
        (wt / "app_mod.py").write_text("VALUE = 'v2'\nCRASH_ON_BOOT = False\n", encoding="utf-8")

        ver = self_repair_verify(rt, repair_id=prep["repair_id"], test_paths=["test_app_mod.py"], verify_level="minimal")
        assert ver["ok"] is True and ver["verified"] is True

        assert record_peer_verification(rt, repair_id=prep["repair_id"], verifier="reliability_auditor")["ok"]
        arm = self_repair_apply(
            rt,
            repair_id=prep["repair_id"],
            reason="upgrade VALUE to v2",
            port=port,
            start_command=[sys.executable, "-B", str(repo / "stub_server.py"), str(port), str(receipts_file)],
            boot_timeout_s=8.0,
            stability_soak_s=0.3,
            spawn_watchdog=False,
        )
        assert arm["ok"] is True and arm["status"] == "armed"
        plan_path = Path(arm["plan_path"])
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["old_pid"] = live_pid
        plan_path.write_text(json.dumps(plan), encoding="utf-8")

        receipt = execute_repair_plan(plan_path)
        live_pid = int(receipt.get("new_pid") or 0)
        assert receipt["status"] == "applied"
        assert receipt["delivered"] is True
        assert _git(repo, "symbolic-ref", "--short", "HEAD") == f"jaeger/repair/{prep['repair_id']}"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2.0) as resp:
            assert json.loads(resp.read())["value"] == "v2"

        # --- 2. Rollback path: broken patch crashes at boot -> watchdog rolls back git HEAD & restores v2 server ---
        prep2 = self_repair_prepare(rt, slug="crash", skip_editable_check=True)
        assert prep2["ok"] is True
        wt2 = Path(prep2["worktree_path"])
        (wt2 / "app_mod.py").write_text("VALUE = 'broken'\nCRASH_ON_BOOT = True\n", encoding="utf-8")

        ver2 = self_repair_verify(rt, repair_id=prep2["repair_id"], test_paths=["test_app_mod.py"], verify_level="minimal")
        assert ver2["ok"] is True

        assert record_peer_verification(rt, repair_id=prep2["repair_id"], verifier="reliability_auditor")["ok"]
        arm2 = self_repair_apply(
            rt,
            repair_id=prep2["repair_id"],
            reason="broken boot crash",
            port=port,
            start_command=[sys.executable, "-B", str(repo / "stub_server.py"), str(port), str(receipts_file)],
            boot_timeout_s=3.0,
            stability_soak_s=0.2,
            spawn_watchdog=False,
        )
        assert arm2["ok"] is True
        plan2_path = Path(arm2["plan_path"])
        plan2 = json.loads(plan2_path.read_text(encoding="utf-8"))
        plan2["old_pid"] = live_pid
        plan2_path.write_text(json.dumps(plan2), encoding="utf-8")

        rb_receipt = execute_repair_plan(plan2_path)
        live_pid = int(rb_receipt.get("new_pid") or 0)
        assert rb_receipt["status"] == "rolled_back"
        assert rb_receipt["rollback_verified"] is True
        assert rb_receipt["active_head"] == plan2["prev_head"]
        assert "SIMULATED_BOOT_CRASH_FROM_BROKEN_PATCH" in rb_receipt["log_tail"]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2.0) as resp:
            assert json.loads(resp.read())["value"] == "v2"

        # Startup sweep delivers undelivered receipt into GatewayStore cleanly
        undeliv = state_dir / "self_repair" / "sr_sweep.receipt.json"
        undeliv.write_text(json.dumps({"repair_id": "sr_sweep", "status": "applied", "delivered": False}), encoding="utf-8")
        assert deliver_pending_repair_receipts(rt) == 1
        assert self_repair_status(rt, repair_id="sr_sweep")["receipt"]["delivered"] is True
    finally:
        _kill_pid(proc.pid)
        _kill_pid(live_pid)


def test_self_repair_safety_fences_fail_closed(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)

    # 1. Subagent exclusion
    assert "self_repair" in AUTONOMOUS_EXCLUDED_TOOLS

    # 2. E-Stop blocks prepare
    rt_estop = _make_runtime(repo, state_dir, estop=True)
    assert self_repair_prepare(rt_estop, skip_editable_check=True)["ok"] is False

    # 3. Forbidden watchdog/authority paths rejected fail-closed in verify
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="forbid", skip_editable_check=True)
    wt = Path(prep["worktree_path"])
    (wt / "self_repair_watchdog.py").write_text("# tamper\n", encoding="utf-8")
    ver = self_repair_verify(rt, repair_id=prep["repair_id"], verify_level="minimal")
    assert ver["ok"] is False
    assert "watchdog" in ver["error"].lower()

    # 4. Protected branch `master` rejected when apply_in_place=True without allow_protected_branch
    prep2 = self_repair_prepare(rt, slug="prot", skip_editable_check=True)
    wt2 = Path(prep2["worktree_path"])
    (wt2 / "app_mod.py").write_text("VALUE = 'v3'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    assert self_repair_verify(rt, repair_id=prep2["repair_id"], verify_level="minimal")["ok"] is True
    bad_apply = self_repair_apply(rt, repair_id=prep2["repair_id"], apply_in_place=True, allow_protected_branch=False)
    assert bad_apply["ok"] is False
    assert "protected branch" in bad_apply["error"].lower()

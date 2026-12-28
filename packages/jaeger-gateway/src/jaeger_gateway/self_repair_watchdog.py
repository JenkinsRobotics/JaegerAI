"""One-shot detached rollback-safe watchdog for JaegerAI self-repair reloads.

Zero persistent external daemon: spawned strictly on demand by `self_repair_service.py`
when an isolated, verified worktree patch is ready to swap onto the live checkout.
Exits cleanly once the reloaded Gateway passes dual health + stability soak probes,
or automatically rolls back git HEAD and restores the previous Gateway on boot failure.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from jaeger_tools.dirty_overlap import (
    StagedIndexLift,
    changed_paths,
    dirty_overlap_error,
    restore_local_changes,
    snapshot_local_changes,
)

logger = logging.getLogger("jaeger.self_repair_watchdog")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _git(repo: Path, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _local_headers(state_dir: Path, port: int) -> dict[str, str]:
    try:
        from jaeger_gateway.web_login import local_client_headers

        return dict(local_client_headers(state_dir, port))
    except Exception:
        logger.debug("Could not load local_client_headers; falling back to bare headers", exc_info=True)
        return {}


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            return int(resp.status), parsed if isinstance(parsed, dict) else {"raw": parsed}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except ValueError:
            parsed = {"error": raw[:300]}
        return int(exc.code), parsed if isinstance(parsed, dict) else {"error": str(parsed)}
    except (OSError, ValueError) as exc:
        return 0, {"error": f"{type(exc).__name__}: {exc}"}


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        logger.debug("PID %s is not running", pid)
        return False
    except PermissionError:
        logger.debug("PID %s is alive (owned by another user)", pid)
        return True


def _stop_old_pid(pid: int, *, timeout_s: float = 8.0) -> None:
    if pid <= 0 or not _pid_alive(pid):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        logger.debug("SIGTERM skipped for pid=%s", pid, exc_info=True)
        return
    deadline = time.monotonic() + max(1.0, timeout_s)
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.15)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        logger.debug("SIGKILL skipped for already-exited pid=%s", pid)
    time.sleep(0.2)


def _drain_gateway(base_url: str, state_dir: Path, port: int, *, timeout_s: float) -> dict[str, Any]:
    headers = _local_headers(state_dir, port)
    code, body = _http_json(
        f"{base_url}/v1/system/restart/drain",
        method="POST",
        body={"reason": "self_repair_watchdog", "drain_timeout_seconds": min(30.0, timeout_s)},
        headers=headers,
        timeout=min(35.0, max(5.0, timeout_s + 2.0)),
    )
    if code == 200 and body.get("drained"):
        time.sleep(0.5)
        return {"drained": True, "method": "idle_restart", "status": code}
    deadline = time.monotonic() + min(15.0, max(1.0, timeout_s))
    while time.monotonic() < deadline:
        sc, rel = _http_json(f"{base_url}/v1/system/reliability", headers=headers, timeout=3.0)
        idle = (rel.get("idle_restart") or {}) if isinstance(rel, dict) else {}
        if sc == 200 and int(idle.get("active_total", 0)) == 0:
            time.sleep(0.5)
            return {"drained": True, "method": "poll_reliability", "status": sc}
        time.sleep(0.4)
    return {"drained": False, "method": "timeout", "status": code}


def _spawn_gateway(plan: dict[str, Any], *, old_pid: int) -> None:
    repo = Path(plan["repo_root"])
    state_dir = Path(plan["state_dir"])
    plist_path = str(plan.get("plist_path") or "").strip()
    start_cmd = plan.get("start_command")
    if isinstance(start_cmd, list) and start_cmd:
        _stop_old_pid(old_pid)
        log_path = state_dir / "logs" / "gateway.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log_fh:
            subprocess.Popen(
                [str(x) for x in start_cmd],
                cwd=str(repo),
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=log_fh,
                start_new_session=True,
                close_fds=True,
            )
        return

    if plist_path and Path(plist_path).is_file() and sys.platform == "darwin":
        uid = os.getuid()
        domain = f"gui/{uid}"
        label = str(plan.get("launchd_label") or "com.jaeger.gateway")
        subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{label}"], check=False, capture_output=True, timeout=15)
        _stop_old_pid(old_pid)
        for _ in range(3):
            boot = subprocess.run(
                ["/bin/launchctl", "bootstrap", domain, plist_path],
                check=False,
                capture_output=True,
                timeout=15,
            )
            if boot.returncode == 0:
                break
            time.sleep(0.5)
        subprocess.run(["/bin/launchctl", "kickstart", "-k", f"{domain}/{label}"], check=False, capture_output=True, timeout=15)
        return

    _stop_old_pid(old_pid)
    jaeger_bin = repo / "jaeger"
    log_path = state_dir / "logs" / "gateway.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as log_fh:
        subprocess.Popen(
            [str(jaeger_bin), "start"],
            cwd=str(repo),
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            start_new_session=True,
            close_fds=True,
        )


def _probe_health(
    base_url: str,
    state_dir: Path,
    port: int,
    *,
    old_pid: int,
    timeout_s: float,
    soak_s: float,
) -> dict[str, Any]:
    deadline = time.monotonic() + max(2.0, timeout_s)
    last_detail: dict[str, Any] = {}
    while time.monotonic() < deadline:
        c1, h1 = _http_json(f"{base_url}/health", timeout=3.0)
        headers = _local_headers(state_dir, port)
        c2, h2 = _http_json(f"{base_url}/v1/health", headers=headers, timeout=3.0)
        new_pid = int(h1.get("pid") or h2.get("pid") or 0)
        ok_basic = c1 == 200 and bool(h1.get("ok"))
        ok_v1 = c2 == 200 and bool(h2.get("ok")) and str(h2.get("status") or "ok") != "degraded"
        pid_changed = (old_pid <= 0) or (new_pid > 0 and new_pid != old_pid)
        last_detail = {"health_code": c1, "v1_health_code": c2, "pid": new_pid, "h1": h1, "h2": h2}
        if ok_basic and ok_v1 and pid_changed:
            if soak_s > 0:
                time.sleep(soak_s)
                c3, h3 = _http_json(f"{base_url}/health", timeout=3.0)
                soak_pid = int(h3.get("pid") or 0)
                if c3 == 200 and bool(h3.get("ok")) and (new_pid <= 0 or soak_pid == new_pid):
                    return {"ok": True, "pid": new_pid, "probes": last_detail}
                last_detail["soak_failed"] = {"code": c3, "body": h3}
                return {"ok": False, "pid": soak_pid, "probes": last_detail}
            return {"ok": True, "pid": new_pid, "probes": last_detail}
        time.sleep(0.35)
    return {"ok": False, "pid": int(last_detail.get("pid") or 0), "probes": last_detail}


def _tail_log(path: Path, max_chars: int = 2400) -> str:
    if not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return text[-max_chars:]
    except OSError:
        logger.debug("Could not read log tail from %s", path, exc_info=True)
        return ""


def _rollback_repo(repo: Path, prev_branch: str, rollback_ref: str, prev_head: str) -> bool:
    if prev_branch and prev_branch != "HEAD":
        _git(repo, "checkout", "-f", prev_branch)
    res = _git(repo, "reset", "--hard", rollback_ref or prev_head)
    return res.returncode == 0


def _deliver_receipt(base_url: str, state_dir: Path, port: int, receipt_path: Path, receipt: dict[str, Any]) -> None:
    _atomic_write_json(receipt_path, receipt)
    headers = _local_headers(state_dir, port)
    code, body = _http_json(
        f"{base_url}/v1/system/self-repair/receipt",
        method="POST",
        body=receipt,
        headers=headers,
        timeout=5.0,
    )
    if code == 200 and body.get("ok"):
        receipt["delivered"] = True
        _atomic_write_json(receipt_path, receipt)


def execute_repair_plan(plan_path: Path) -> dict[str, Any]:
    """Execute one persisted self-repair plan with automatic rollback on boot failure."""
    started = time.monotonic()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    repair_id = str(plan["repair_id"])
    repo = Path(plan["repo_root"]).resolve()
    state_dir = Path(plan["state_dir"]).resolve()
    host = str(plan.get("host") or "127.0.0.1")
    port = int(plan.get("port") or 33418)
    base_url = f"http://{host}:{port}"
    old_pid = int(plan.get("old_pid") or 0)
    prev_head = str(plan["prev_head"])
    prev_branch = str(plan.get("prev_branch") or "")
    rollback_ref = str(plan.get("rollback_ref") or f"refs/jaeger/self-repair-rollback/{repair_id}")
    target_branch = str(plan.get("target_branch") or f"jaeger/repair/{repair_id}")
    commit_range = str(plan["commit_range"])
    drain_timeout_s = float(plan.get("drain_timeout_s", 20.0))
    boot_timeout_s = float(plan.get("boot_timeout_s", 30.0))
    soak_s = float(plan.get("stability_soak_s", 2.0))
    receipt_path = state_dir / "self_repair" / f"{repair_id}.receipt.json"

    lock_path = state_dir / "run" / "self_repair.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fh = lock_path.open("a+", encoding="utf-8")
    local_changes = None
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        receipt = {
            "repair_id": repair_id,
            "status": "aborted_lock_busy",
            "session_id": plan.get("session_id") or "",
            "prev_head": prev_head,
            "active_head": prev_head,
            "delivered": False,
            "elapsed_s": round(time.monotonic() - started, 2),
        }
        _deliver_receipt(base_url, state_dir, port, receipt_path, receipt)
        lock_fh.close()
        return receipt

    try:
        drain = _drain_gateway(base_url, state_dir, port, timeout_s=drain_timeout_s)
        touched = changed_paths(repo, commit_range)
        overlap_error = dirty_overlap_error(repo, touched)
        if overlap_error:
            dirty = _git(repo, "status", "--porcelain")
            receipt = {
                "repair_id": repair_id,
                "status": "aborted_dirty_repo",
                "session_id": plan.get("session_id") or "",
                "prev_head": prev_head,
                "active_head": prev_head,
                "detail": (overlap_error + " " + dirty.stdout.strip())[:400],
                "drain": drain,
                "delivered": False,
                "elapsed_s": round(time.monotonic() - started, 2),
            }
            _deliver_receipt(base_url, state_dir, port, receipt_path, receipt)
            return receipt

        local_changes = snapshot_local_changes(repo)
        _git(repo, "update-ref", rollback_ref, prev_head)
        if not bool(plan.get("apply_in_place", False)) and target_branch and target_branch != prev_branch:
            co = _git(repo, "checkout", "-B", target_branch, prev_head)
            if co.returncode != 0:
                receipt = {
                    "repair_id": repair_id,
                    "status": "aborted_branch_checkout",
                    "session_id": plan.get("session_id") or "",
                    "prev_head": prev_head,
                    "active_head": prev_head,
                    "detail": co.stderr.strip()[:400],
                    "delivered": False,
                    "elapsed_s": round(time.monotonic() - started, 2),
                }
                _deliver_receipt(base_url, state_dir, port, receipt_path, receipt)
                return receipt

        with StagedIndexLift(repo):
            cp = _git(repo, "cherry-pick", commit_range, timeout=60.0)
            if cp.returncode != 0:
                _git(repo, "cherry-pick", "--abort")
        if cp.returncode != 0:
            _rollback_repo(repo, prev_branch, rollback_ref, prev_head)
            restore_local_changes(repo, local_changes)
            local_changes.cleanup()
            receipt = {
                "repair_id": repair_id,
                "status": "aborted_cherry_pick_conflict",
                "session_id": plan.get("session_id") or "",
                "prev_head": prev_head,
                "active_head": prev_head,
                "detail": (cp.stderr or cp.stdout).strip()[:600],
                "delivered": False,
                "elapsed_s": round(time.monotonic() - started, 2),
            }
            _deliver_receipt(base_url, state_dir, port, receipt_path, receipt)
            return receipt

        target_head = _git(repo, "rev-parse", "HEAD").stdout.strip()
        _spawn_gateway(plan, old_pid=old_pid)
        probe = _probe_health(
            base_url,
            state_dir,
            port,
            old_pid=old_pid,
            timeout_s=boot_timeout_s,
            soak_s=soak_s,
        )
        if probe["ok"]:
            receipt = {
                "repair_id": repair_id,
                "status": "applied",
                "session_id": plan.get("session_id") or "",
                "reason": plan.get("reason") or "",
                "prev_head": prev_head,
                "target_head": target_head,
                "active_head": target_head,
                "active_branch": target_branch if not plan.get("apply_in_place") else prev_branch,
                "old_pid": old_pid,
                "new_pid": probe["pid"],
                "drain": drain,
                "verification": plan.get("verification") or {},
                "delivered": False,
                "elapsed_s": round(time.monotonic() - started, 2),
            }
            _deliver_receipt(base_url, state_dir, port, receipt_path, receipt)
            return receipt

        # Boot or stability soak failed -> automatic rollback!
        log_tail = _tail_log(state_dir / "logs" / "gateway.log")
        broken_pid = int(probe.get("pid") or 0)
        if broken_pid > 0 and broken_pid != old_pid:
            _stop_old_pid(broken_pid, timeout_s=5.0)
        rolled = _rollback_repo(repo, prev_branch, rollback_ref, prev_head)
        restore_local_changes(repo, local_changes)
        _spawn_gateway(plan, old_pid=broken_pid or old_pid)
        rb_probe = _probe_health(
            base_url,
            state_dir,
            port,
            old_pid=broken_pid,
            timeout_s=boot_timeout_s,
            soak_s=min(1.0, soak_s),
        )
        active_head = _git(repo, "rev-parse", "HEAD").stdout.strip()
        receipt = {
            "repair_id": repair_id,
            "status": "rolled_back" if (rolled and rb_probe["ok"]) else "rollback_failed",
            "session_id": plan.get("session_id") or "",
            "reason": plan.get("reason") or "",
            "prev_head": prev_head,
            "target_head": target_head,
            "active_head": active_head,
            "old_pid": old_pid,
            "new_pid": rb_probe["pid"],
            "rollback_verified": bool(rolled and rb_probe["ok"]),
            "failed_probe": probe.get("probes"),
            "log_tail": log_tail,
            "delivered": False,
            "elapsed_s": round(time.monotonic() - started, 2),
        }
        _deliver_receipt(base_url, state_dir, port, receipt_path, receipt)
        return receipt
    finally:
        if local_changes is not None:
            local_changes.cleanup()
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            logger.debug("Could not unlock self_repair.lock", exc_info=True)
        lock_fh.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JaegerAI rollback-safe self-repair watchdog")
    parser.add_argument("--plan", required=True, help="Path to self-repair plan JSON")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    receipt = execute_repair_plan(Path(args.plan))
    return 0 if receipt.get("status") == "applied" else 1


if __name__ == "__main__":
    raise SystemExit(main())

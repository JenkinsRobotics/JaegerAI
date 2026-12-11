"""Gateway self-health audit/repair and safe preflighted self-restart."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

from ..store import MAIN_CHAT_SESSION_ID
from .mcp_registry_service import reload_mcp_servers
from .model_catalog_service import runtime_info
from .runtime_config_helpers import probe_git_commit
from .session_lifecycle import reset_session_context


def restart_argv() -> list[str]:
    """Reconstruct a valid Python restart command even when launched via `-m jaeger_ai`."""
    argv0 = str(sys.argv[0] or "") if sys.argv else ""
    norm = argv0.replace("\\", "/")
    if norm.endswith("/jaeger_ai/__main__.py") or norm == "jaeger_ai/__main__.py":
        return [sys.executable, "-B", "-m", "jaeger_ai", *sys.argv[1:]]
    if sys.argv:
        return [sys.executable, "-B", *sys.argv]
    return [sys.executable, "-B", "-m", "jaeger_ai", "start"]


def launchd_gateway_plist(rt: Any) -> Path | None:
    if sys.platform != "darwin" or rt.portable_core:
        return None
    cand = rt.state_dir / "launchd" / "com.jenkinsrobotics.jaeger-gateway.plist"
    try:
        return cand if cand.is_file() else None
    except OSError:
        return None


def gateway_restart(
    rt: Any, *, reason: str = "owner_requested", dry_run: bool = False, delay_s: float = 1.2
) -> dict[str, Any]:
    """Safely restart the Gateway after verifying Python syntax/imports and checkpointing SQLite WAL."""
    if rt.portable_core:
        return {
            "ok": False,
            "preflight_ok": False,
            "error": "Self-restart is disabled in Jaeger Core; restart manually from your terminal.",
        }
    if rt.governor.snapshot().get("estop_active"):
        raise RuntimeError("Gateway restart is blocked while E-Stop is active.")

    preflight = subprocess.run(
        [sys.executable, "-B", "-c", "import jaeger_gateway, jaeger_tools, jaeger_loop; print('ok')"],
        cwd=str(rt.workspace) if rt.workspace.is_dir() else None,
        env={**os.environ},
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    if preflight.returncode != 0:
        err = (preflight.stderr or preflight.stdout or "import preflight failed").strip()
        return {
            "ok": False,
            "preflight_ok": False,
            "restarting": False,
            "error": f"Pre-flight check failed; refusing to restart into broken code: {err[:400]}",
        }

    for db in (rt.store, rt.memory):
        conn_fn = getattr(db, "_connect", None)
        if callable(conn_fn):
            try:
                with conn_fn() as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:  # noqa: BLE001
                pass

    plist_path = launchd_gateway_plist(rt)
    restart_mode = "launchd_stack_restart" if plist_path is not None else "execv"
    argv = (
        [sys.executable, "-B", "-m", "jaeger_ai", "stack", "restart", "gateway", "--json"]
        if plist_path is not None
        else restart_argv()
    )

    if dry_run:
        return {
            "ok": True,
            "preflight_ok": True,
            "restarting": False,
            "dry_run": True,
            "reason": reason,
            "mode": restart_mode,
            "pid": os.getpid(),
            "argv": argv,
        }

    clamped_delay = max(0.3, min(float(delay_s or 1.2), 10.0))

    def _wait_for_active_runs_then_restart() -> None:
        deadline = time.monotonic() + 45.0
        while time.monotonic() < deadline:
            try:
                busy = any(
                    bool(rt.coordinator.queue_state(sid).get("active"))
                    for sid in list(rt.coordinator._active_requests.keys())  # noqa: SLF001
                )
            except Exception:  # noqa: BLE001
                busy = False
            if not busy:
                break
            time.sleep(0.25)
        time.sleep(max(0.4, min(clamped_delay, 2.0)))
        if plist_path is not None:
            env = dict(os.environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env.setdefault("JAEGER_STATE_DIR", str(rt.state_dir))
            subprocess.Popen(  # noqa: S603
                [sys.executable, "-B", "-m", "jaeger_ai", "stack", "restart", "gateway"],
                cwd=str(rt.workspace) if rt.workspace.is_dir() else None,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        else:
            try:
                os.execv(sys.executable, argv)
            except Exception:  # noqa: BLE001
                os._exit(0)

    threading.Thread(
        target=_wait_for_active_runs_then_restart,
        name="jaeger-self-restart",
        daemon=True,
    ).start()

    return {
        "ok": True,
        "preflight_ok": True,
        "restarting": True,
        "deferred_until_turn_complete": True,
        "mode": restart_mode,
        "delay_s": clamped_delay,
        "reason": reason,
        "pid": os.getpid(),
        "message": (
            "Pre-flight passed and SQLite WAL checkpointed; Gateway restart is armed and will "
            "run cleanly as soon as your final reply finishes streaming. Send your final reply now."
        ),
    }


def self_health(
    rt: Any,
    *,
    action: str = "diagnose",
    restart_if_stale: bool = False,
    reset_chat: bool = False,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Inspect and optionally self-heal Jaeger's runtime, tool exposure, SQLite health, and launchd state."""
    act = (action or "diagnose").strip().lower()
    if act not in ("diagnose", "repair", "maintain", "restart"):
        raise ValueError("action must be one of: diagnose, repair, maintain, restart")

    def _audit() -> dict[str, Any]:
        all_tools = list(rt.tools.list_tools(limit=sys.maxsize))
        visible_tools = list(rt.tools.list_tools())
        visible_names = {str(t.get("name") or "") for t in visible_tools}
        hidden_count = max(0, len(all_tools) - len(visible_tools))

        source_root = getattr(rt, "_runtime_source_root", None)
        head_commit = probe_git_commit(source_root) if source_root else None
        boot_commit = rt._boot_git_commit
        code_stale = bool(boot_commit and head_commit and boot_commit != head_commit)

        store_health = rt.store.health_check()
        mem_ok = True
        mem_integrity = "ok"
        mem_wal_bytes = 0
        try:
            with rt.memory._connect() as conn:  # noqa: SLF001
                qc = conn.execute("PRAGMA quick_check").fetchone()
                mem_integrity = str(qc[0]) if qc else "unknown"
                mem_ok = mem_integrity == "ok"
            mem_db = getattr(rt.memory, "db_path", None)
            if mem_db is not None:
                wal_p = Path(f"{mem_db}-wal")
                mem_wal_bytes = wal_p.stat().st_size if wal_p.exists() else 0
        except Exception as exc:  # noqa: BLE001
            mem_ok = False
            mem_integrity = f"error: {exc}"

        ctx_stats = rt.store.count_messages_since_reset(MAIN_CHAT_SESSION_ID)
        gov = rt.governor.snapshot()
        rt_inf = runtime_info(rt)
        ollama_ok = bool(((rt_inf.get("checks") or {}).get("ollama") or {}).get("ok", True))

        launchd_info: dict[str, Any] = {"configured": False, "managed": None, "webui_host": os.environ.get("JAEGER_WEBUI_HOST") or ""}
        plist_path = launchd_gateway_plist(rt)
        if plist_path is not None:
            launchd_info["configured"] = True
            try:
                domain = f"gui/{os.getuid()}"
                proc = subprocess.run(
                    ["/bin/launchctl", "print", f"{domain}/com.jenkinsrobotics.jaeger-gateway"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    check=False,
                )
                if proc.returncode == 0 and f"pid = {os.getpid()}" in proc.stdout:
                    launchd_info["managed"] = True
                else:
                    launchd_info["managed"] = False
            except Exception:  # noqa: BLE001
                launchd_info["managed"] = None

        issues: list[dict[str, str]] = []
        if hidden_count > 0:
            issues.append({
                "code": "tools_truncated",
                "severity": "error",
                "summary": f"{hidden_count} of {len(all_tools)} registered tools are hidden from the model.",
                "recommended_action": "Ensure ToolRegistry.list_tools() returns all available tools without truncating.",
            })
        if code_stale:
            issues.append({
                "code": "gateway_code_stale",
                "severity": "warning",
                "summary": f"Running commit {(boot_commit or '')[:9]} differs from repo HEAD {(head_commit or '')[:9]}.",
                "recommended_action": "Call self_health(action='repair', restart_if_stale=True) or gateway_restart.",
            })
        if launchd_info.get("configured") and launchd_info.get("managed") is False:
            issues.append({
                "code": "gateway_unmanaged",
                "severity": "warning",
                "summary": "Gateway is running outside launchd (unmanaged), so plist network/LAN settings may be missing.",
                "recommended_action": "Call gateway_restart or run `./jaeger stack restart gateway` to restore launchd management.",
            })
        if not store_health.get("ok"):
            issues.append({
                "code": "gateway_db_integrity",
                "severity": "error",
                "summary": f"Gateway SQLite quick_check reported: {store_health.get('integrity')}",
                "recommended_action": "Run self_health(action='repair') to checkpoint WAL and inspect DB.",
            })
        if not mem_ok:
            issues.append({
                "code": "memory_db_integrity",
                "severity": "error",
                "summary": f"Memory SQLite quick_check reported: {mem_integrity}",
                "recommended_action": "Run self_health(action='repair') to checkpoint WAL and inspect DB.",
            })
        if store_health.get("claimed_jobs", 0) > 0:
            issues.append({
                "code": "stuck_claimed_jobs",
                "severity": "warning",
                "summary": f"{store_health['claimed_jobs']} scheduled job(s) are in 'claimed' state.",
                "recommended_action": "Run self_health(action='repair') to reconcile stuck jobs.",
            })
        if not ollama_ok:
            issues.append({
                "code": "ollama_unreachable",
                "severity": "error",
                "summary": "Local Ollama daemon is unreachable on 127.0.0.1:11434.",
                "recommended_action": "Start Ollama or check model routing.",
            })
        if ctx_stats["active_context_messages"] >= 80:
            issues.append({
                "code": "long_chat_context",
                "severity": "info",
                "summary": f"Main chat has {ctx_stats['active_context_messages']} active messages since last reset.",
                "recommended_action": "Run /reset or session_reset if old chat context is confusing replies (memory is preserved).",
            })

        healthy = not any(i["severity"] in ("error", "warning") for i in issues)
        return {
            "ok": True,
            "healthy": healthy,
            "pid": os.getpid(),
            "uptime_s": round(time.time() - rt._started_at, 1),
            "git": {
                "boot_commit": boot_commit,
                "head_commit": head_commit,
                "code_stale": code_stale,
            },
            "tools": {
                "registered_count": len(all_tools),
                "model_visible_count": len(visible_tools),
                "hidden_count": hidden_count,
                "has_shell": "shell" in visible_names,
                "has_remote_exec": "remote_exec" in visible_names,
                "has_gateway_restart": "gateway_restart" in visible_names,
            },
            "execution": {
                "autonomy_mode": rt._autonomy_mode.value,
                "elevated": rt._elevated_mode,
                "sandbox": rt.sandbox.name,
                "estop_active": bool(gov.get("estop_active")),
            },
            "storage": {
                "gateway_db": store_health,
                "memory_db": {"ok": mem_ok, "integrity": mem_integrity, "wal_bytes": mem_wal_bytes},
            },
            "context": ctx_stats,
            "launchd": launchd_info,
            "ollama_ok": ollama_ok,
            "issues": issues,
        }

    before = _audit()
    if act == "diagnose":
        return before

    if rt.governor.snapshot().get("estop_active"):
        raise RuntimeError("Self-health repair/restart is blocked while E-Stop is active.")

    actions_taken: list[str] = []

    for label, db in (("gateway_db", rt.store), ("memory_db", rt.memory)):
        conn_fn = getattr(db, "_connect", None)
        if callable(conn_fn):
            try:
                with conn_fn() as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                actions_taken.append(f"wal_checkpoint:{label}")
            except Exception as exc:  # noqa: BLE001
                actions_taken.append(f"wal_checkpoint_failed:{label}:{exc}")

    reconciled_jobs = rt.store.reconcile_claimed_jobs(
        completion_checker=rt._verify_workspace_completion, boot=False,
        on_delivery=lambda delivery: rt.hub.publish_scheduled_result(**delivery),
    )
    if reconciled_jobs:
        actions_taken.append(f"reconciled_claimed_jobs:{len(reconciled_jobs)}")
    reconciled_reqs = rt.store.reconcile_stale_requests(max_age_s=600.0)
    if reconciled_reqs:
        actions_taken.append(f"reconciled_stale_requests:{len(reconciled_reqs)}")

    for spec in list(getattr(rt.tools, "_tools", {}).values()):
        try:
            spec.is_available(refresh=True)
        except Exception:  # noqa: BLE001
            pass
    actions_taken.append("refreshed_tool_availability")

    try:
        mcp_health = rt.mcp.list_servers_health()
        if any(not s.get("healthy", True) for s in mcp_health):
            reload_mcp_servers(rt)
            actions_taken.append("reloaded_degraded_mcp_servers")
    except Exception:  # noqa: BLE001
        pass

    reset_result: dict[str, Any] | None = None
    if reset_chat:
        reset_result = reset_session_context(
            rt,
            session_id or MAIN_CHAT_SESSION_ID,
            reason="self_health_repair",
        )
        actions_taken.append(f"reset_chat_context:{reset_result['session_id']}")

    restart_result: dict[str, Any] | None = None
    needs_restart = (
        act == "restart"
        or (
            restart_if_stale
            and (
                before["git"]["code_stale"]
                or (before["launchd"].get("configured") and before["launchd"].get("managed") is False)
            )
        )
    )
    if needs_restart:
        restart_result = gateway_restart(rt, reason="self_health_repair")
        actions_taken.append(
            "gateway_restart_scheduled" if restart_result.get("restarting") else "gateway_restart_blocked"
        )

    after = _audit()
    return {
        "ok": True,
        "action": act,
        "healthy": after["healthy"],
        "actions_taken": actions_taken,
        "before_issues": before["issues"],
        "after_issues": after["issues"],
        "reset": reset_result,
        "restart": restart_result,
        "report": after,
    }

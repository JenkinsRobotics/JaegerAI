"""Gateway self-health audit/repair and safe preflighted self-restart."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

from ..store import resolve_dispatch_session_id
from .mcp_registry_service import reload_mcp_servers
from .runtime_config_helpers import probe_git_commit
from .session_lifecycle import reset_session_context

logger = logging.getLogger(__name__)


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
    candidates = (
        rt.state_dir / "launchd" / "com.jenkinsrobotics.jaeger-gateway.plist",
        Path.home() / "Library" / "LaunchAgents" / "com.jenkinsrobotics.jaeger-gateway.plist",
    )
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            logger.debug("Suppressed exception", exc_info=True)
            continue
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

    for db in (rt.store, rt.memory, getattr(rt, "task_board", None), getattr(rt, "learning", None)):
        conn_fn = getattr(db, "_connect", None)
        if callable(conn_fn):
            try:
                with conn_fn() as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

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
                logger.debug("Handled exception", exc_info=True)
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
                rt.close()
            except Exception:  # noqa: BLE001
                logger.debug("Runtime close before execv ignored error", exc_info=True)
            try:
                os.execv(sys.executable, argv)
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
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


def _collect_extended_runtime_diagnostics(
    rt: Any,
    issues: list[dict[str, str]],
) -> tuple[dict[str, Any], dict[str, float], list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect subsystem health, active provider cooldowns, routine incidents, and recent turn failures."""
    log = logging.getLogger(__name__)
    subsystems_status: dict[str, Any] = {}
    sup = getattr(rt, "subsystem_supervisor", None)
    if sup is not None and hasattr(sup, "detailed_status"):
        try:
            subsystems_status = dict(sup.detailed_status() or {})
            for sub_name, sub_info in subsystems_status.items():
                if isinstance(sub_info, dict) and sub_info.get("state") in ("crashed", "degraded", "failed"):
                    issues.append({
                        "code": f"subsystem_{sub_name}_{sub_info['state']}",
                        "severity": "warning",
                        "summary": f"Subsystem '{sub_name}' is {sub_info['state']}: {sub_info.get('last_error') or 'check logs'}",
                        "recommended_action": "Run self_health(action='repair') or inspect subsystem diagnostics.",
                    })
        except (OSError, RuntimeError, ValueError, TypeError):
            log.debug("Subsystem status probe skipped in self_health", exc_info=True)
            subsystems_status = {}

    now_ts = time.time()
    provider_cooldowns: dict[str, float] = {}
    raw_rests = getattr(rt, "provider_rests", None)
    if isinstance(raw_rests, dict):
        for prov, rest_val in list(raw_rests.items()):
            until = (
                float(rest_val.get("until") or 0.0)
                if isinstance(rest_val, dict)
                else (float(rest_val) if isinstance(rest_val, (int, float)) else 0.0)
            )
            if until > now_ts:
                provider_cooldowns[str(prov)] = round(until - now_ts, 1)

    open_incidents: list[dict[str, Any]] = []
    if hasattr(rt.store, "list_routine_incidents"):
        try:
            for inc in rt.store.list_routine_incidents(resolve_dispatch_session_id(rt)) or []:
                if isinstance(inc, dict):
                    open_incidents.append({
                        "incident_id": inc.get("incident_id"),
                        "routine_key": inc.get("routine_key"),
                        "failure_type": inc.get("failure_type"),
                        "occurrences": inc.get("occurrences"),
                        "error": str(inc.get("error") or "")[:200],
                    })
        except (OSError, RuntimeError, ValueError, TypeError):
            log.debug("Routine incidents probe skipped in self_health", exc_info=True)
            open_incidents = []
    if open_incidents:
        issues.append({
            "code": "open_routine_incidents",
            "severity": "info",
            "summary": f"{len(open_incidents)} scheduled routine incident(s) are currently open.",
            "recommended_action": "Inspect routine incidents or call manage_scheduled_job(action='resume_series', series_id=...).",
        })

    recent_turn_failures: list[dict[str, Any]] = []
    raw_exec = getattr(rt, "_last_turn_execution", None)
    if isinstance(raw_exec, dict):
        for exec_sid, rec in list(raw_exec.items())[:10]:
            if isinstance(rec, dict) and rec.get("failed_attempts"):
                recent_turn_failures.append({
                    "session_id": exec_sid,
                    "actual_model": rec.get("actual_model"),
                    "failed_attempts": list(rec.get("failed_attempts") or [])[:5],
                })
    return subsystems_status, provider_cooldowns, open_incidents, recent_turn_failures


def _omlx_endpoint_answers(base_url: str, *, timeout_s: float = 1.5) -> bool:
    """Return True when the oMLX HTTP server answers, including an HTTP error."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(base_url.rstrip('/') + '/v1/models', method='GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            resp.read(64)
        return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError, TimeoutError):
        logger.debug("Suppressed exception", exc_info=True)
        return False


def _probe_local_model_health() -> dict[str, Any]:
    """Probe oMLX reachability and in-process MLX availability. Does not assume Ollama."""
    omlx_ok = False
    omlx_base_url = ''
    resident_count = 0
    detail = ''
    mlx_ok = False
    try:
        from jaeger_models.local_engine import mlx_available
        from jaeger_models.omlx import (
            ResidencyProbeError,
            list_resident_omlx_models,
            resolve_omlx_base_url,
        )

        mlx_ok = bool(mlx_available())
        omlx_base_url = resolve_omlx_base_url()
        try:
            resident = list_resident_omlx_models(timeout_s=1.5)
        except ResidencyProbeError as exc:
            # oMLX answered but refused or failed the admin residency probe.
            omlx_ok = True
            detail = str(exc)
        else:
            resident_count = len(resident)
            if resident:
                omlx_ok = True
            else:
                # list_resident_omlx_models returns [] both when oMLX is down
                # and when it is up with no loaded models.
                omlx_ok = _omlx_endpoint_answers(omlx_base_url)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Handled exception", exc_info=True)
        detail = str(exc)
    local_model_ok = bool(omlx_ok or mlx_ok)
    return {
        'omlx_ok': omlx_ok,
        'mlx_available': mlx_ok,
        'local_model_ok': local_model_ok,
        'omlx_base_url': omlx_base_url,
        'resident_count': resident_count,
        'detail': detail,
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
            logger.debug("Handled exception", exc_info=True)
            mem_ok = False
            mem_integrity = f"error: {exc}"

        ctx_stats = rt.store.count_messages_since_reset(resolve_dispatch_session_id(rt))
        gov = rt.governor.snapshot()
        local_models = _probe_local_model_health()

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
                logger.debug("Handled exception", exc_info=True)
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
        if not local_models["local_model_ok"]:
            issues.append({"code": "omlx_unreachable", "severity": "error", "summary": "Local oMLX server is unreachable at " + (local_models.get("omlx_base_url") or "the configured oMLX URL") + " and in-process MLX is unavailable.", "recommended_action": "Start oMLX or install mlx-lm, then check model routing."})
        if ctx_stats["active_context_messages"] >= 80:
            issues.append({
                "code": "long_chat_context",
                "severity": "info",
                "summary": f"Main chat has {ctx_stats['active_context_messages']} active messages since last reset.",
                "recommended_action": "Run /reset or session_reset if old chat context is confusing replies (memory is preserved).",
            })

        subsystems_status, provider_cooldowns, open_incidents, recent_turn_failures = (
            _collect_extended_runtime_diagnostics(rt, issues)
        )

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
            "subsystems": subsystems_status,
            "provider_cooldowns": provider_cooldowns,
            "routine_incidents": open_incidents,
            "recent_turn_failures": recent_turn_failures,
            "context": ctx_stats,
            "launchd": launchd_info,
            "omlx_ok": bool(local_models["omlx_ok"]),
            "mlx_available": bool(local_models["mlx_available"]),
            "local_model_ok": bool(local_models["local_model_ok"]),
            "ollama_ok": bool(local_models["local_model_ok"]),  # compatibility alias of local oMLX/MLX health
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
                logger.debug("WAL checkpoint failed for %s", label, exc_info=True)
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
            logger.debug("Suppressed exception", exc_info=True)
    actions_taken.append("refreshed_tool_availability")

    try:
        mcp_health = rt.mcp.list_servers_health()
        if any(not s.get("healthy", True) for s in mcp_health):
            reload_mcp_servers(rt)
            actions_taken.append("reloaded_degraded_mcp_servers")
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)

    reset_result: dict[str, Any] | None = None
    if reset_chat:
        reset_result = reset_session_context(
            rt,
            session_id or resolve_dispatch_session_id(rt),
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

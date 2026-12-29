"""168h stability soak sampling and SystemMonitor memory/thermal pressure handling."""

from __future__ import annotations

import gc
import time
from typing import Any, Mapping

from jaeger_models import unload_resident_local_model

from .turn_model_router import base_model
import logging

logger = logging.getLogger(__name__)


def record_soak_sample(rt: Any, *, min_interval_s: float = 0.0) -> bool:
    """Record one lightweight 168h stability soak sample into embedded SQLite."""
    try:
        now_mono = time.monotonic()
        last_mono = float(getattr(rt, "_last_soak_sample_mono", 0.0) or 0.0)
        if min_interval_s > 0.0 and last_mono > 0.0 and (now_mono - last_mono) < min_interval_s:
            return False
        gov = rt.governor.snapshot()
        db_hc = rt.store.health_check(deep_integrity=False)
        sys_cur: Mapping[str, Any] = {}
        try:
            if getattr(rt, "sysmon", None) is not None:
                sys_snap = rt.sysmon.snapshot_payload(fresh=True)
                if isinstance(sys_snap, Mapping) and isinstance(sys_snap.get("current"), Mapping):
                    sys_cur = sys_snap["current"]
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            sys_cur = {}
        ram_gb = float(
            sys_cur.get("ram_used_gb")
            or gov.get("host_ram_used_gb")
            or gov.get("ram_used_gb")
            or gov.get("used_ram_gb")
            or 0.0
        )
        swap_gb = float(sys_cur.get("swap_used_gb") or gov.get("swap_used_gb") or 0.0)
        calls_24h = 0
        errors_24h = 0
        p50_ms = 0.0
        p95_ms = 0.0
        try:
            cutoff = time.time() - 86400.0
            with rt.model_ledger._lock, rt.model_ledger._connect() as conn:  # noqa: SLF001
                rows = conn.execute(
                    "SELECT latency_ms, http_status FROM model_usage_events WHERE created_at >= ?",
                    (cutoff,),
                ).fetchall()
            calls_24h = len(rows)
            errors_24h = sum(1 for r in rows if int(r["http_status"] or 200) >= 400)
            lats = sorted(float(r["latency_ms"] or 0.0) for r in rows if float(r["latency_ms"] or 0.0) > 0)
            if lats:
                p50_ms = lats[len(lats) // 2]
                p95_ms = lats[min(len(lats) - 1, int(len(lats) * 0.95))]
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        jobs_done = 0
        jobs_failed = 0
        try:
            cutoff = time.time() - 86400.0
            with rt.store._lock, rt.store._connect() as conn:  # noqa: SLF001
                jrows = conn.execute(
                    "SELECT status FROM scheduled_jobs WHERE completed_at >= ?",
                    (cutoff,),
                ).fetchall()
            jobs_done = sum(1 for r in jrows if r["status"] == "done")
            jobs_failed = sum(1 for r in jrows if r["status"] in ("failed", "interrupted"))
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        recorded = rt.soak.record_sample(
            git_commit=str(rt._boot_git_commit or ""),
            uptime_s=max(0.0, time.time() - float(rt._started_at)),
            ram_used_gb=ram_gb,
            swap_gb=swap_gb,
            running_requests=int(db_hc.get("running_requests") or 0),
            queued_requests=int(db_hc.get("queued_requests") or 0),
            claimed_jobs=int(db_hc.get("claimed_jobs") or 0),
            model_calls_24h=calls_24h,
            model_errors_24h=errors_24h,
            p50_latency_ms=p50_ms,
            p95_latency_ms=p95_ms,
            jobs_done_24h=jobs_done,
            jobs_failed_24h=jobs_failed,
            all_green=bool(db_hc.get("ok")),
            min_interval_s=min_interval_s,
        )
        rt._last_soak_sample_mono = time.monotonic()
        return recorded
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
        return False


def soak_report(rt: Any) -> dict[str, Any]:
    record_soak_sample(rt, min_interval_s=0.0)
    return rt.soak.report()


def soak_reset(rt: Any, body: Mapping[str, Any]) -> dict[str, Any]:
    raw_h = body.get("target_hours")
    target_h = float(raw_h) if isinstance(raw_h, (int, float)) and raw_h > 0 else None
    res = rt.soak.reset_window(target_hours=target_h)
    record_soak_sample(rt, min_interval_s=0.0)
    return {**res, "report": rt.soak.report()}


def on_system_sample(rt: Any, snap: Any) -> None:
    try:
        rt.global_bus.publish(
            "system.telemetry",
            {
                "cpu_pct": snap.cpu_pct,
                "gpu_utilization_pct": snap.gpu_utilization_pct,
                "ram_used_pct": snap.ram_used_pct,
                "swap_used_gb": snap.swap_used_gb,
                "thermal_state": snap.thermal_state,
                "pressure_level": snap.pressure_level,
                "vrm_recommended_fps": snap.vrm_recommended_fps,
            },
        )
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)


def on_system_pressure(rt: Any, snap: Any) -> str | None:
    actions: list[str] = []
    if snap.pressure_level in ("high", "critical"):
        rt.governor.set_idle_life_enabled(False)
        actions.append("paused idle autonomy")
    if snap.pressure_level == "critical":
        try:
            unload_resident_local_model()
            actions.append("unloaded resident local model")
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
        try:
            gc.collect()
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
    detail = ", ".join(actions)
    if detail:
        try:
            rt.global_bus.publish(
                "system.pressure",
                {
                    "level": snap.pressure_level,
                    "reasons": list(snap.pressure_reasons),
                    "detail": detail,
                    "vrm_recommended_fps": snap.vrm_recommended_fps,
                },
            )
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
    return detail or None


def system_monitor_info(rt: Any) -> dict[str, Any]:
    payload = rt.sysmon.snapshot_payload()
    gov = rt.governor.snapshot()
    base = base_model(rt)
    active_model = str(getattr(base, "model_id", base.name))
    active_runs = int(gov.get("active_owner_runs") or 0)
    cog = rt.cognition.state.to_dict() if hasattr(rt.cognition, "state") else {}
    thinking_label = "Idle"
    if active_runs > 0:
        thinking_label = f"Thinking ({active_runs} active)"
    elif str(cog.get("mode") or "") in ("acting", "exploring", "thinking"):
        thinking_label = f"Autonomous: {cog.get('mode')}"
    payload["agent_activity"] = {
        "thinking": active_runs > 0,
        "active_runs": active_runs,
        "status_label": thinking_label,
        "active_model": active_model,
        "idle_life_enabled": bool(gov.get("idle_life_enabled", True)),
        "estop_active": bool(gov.get("estop_active", False)),
    }
    return payload


def relieve_system_pressure(rt: Any) -> dict[str, Any]:
    before = rt.sysmon.snapshot_payload(fresh=True)["current"]
    actions: list[str] = []
    rt.governor.set_idle_life_enabled(False)
    actions.append("paused idle background autonomy")
    try:
        unload_resident_local_model()
        actions.append("unloaded resident in-process MLX/GGUF chat model")
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
    gc.collect()
    rt.sysmon.record_action(
        level=str(before.get("pressure_level") or "nominal"),
        action="manual_relief",
        detail="; ".join(actions),
    )
    after_payload = rt.sysmon.snapshot_payload(fresh=True)
    return {
        "ok": True,
        "actions": actions,
        "before": before,
        "after": after_payload["current"],
        "monitor": after_payload,
    }

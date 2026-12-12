"""Recover scheduler receipts through GatewayStore without dispatching a job twice."""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Any

from ..store import _is_complete_result

logger = logging.getLogger(__name__)

# Larger than the unattended approval window. Elapsed time is monotonic so
# laptop clock corrections cannot cancel a healthy worker.
RUN_TIMEOUT_S = 3600.0
ADMISSION_TIMEOUT_S = 60.0
CHECK_INTERVAL_S = 5.0


def settle(rt: Any, job_id: str, **kwargs: Any) -> None:
    """Retry only the atomic claim -> receipt transaction, never the tool itself."""
    for delay in (0.05, 0.2, None):
        try:
            rt.store.settle_scheduled_job(job_id, **kwargs)
            return
        except (sqlite3.OperationalError, OSError):
            if delay is None:
                logger.exception("Settlement deferred to the scheduler for %s", job_id)
                return
            time.sleep(delay)


def check_claims(rt: Any, observed: dict[str, float], now: float) -> None:
    """Bound active waits and recover completed requests whose callback was interrupted."""
    claims = rt.store.list_scheduled_jobs(status="claimed")
    current = {row["job_id"] for row in claims}
    for old in observed.keys() - current:
        del observed[old]
    for job in claims:
        job_id = str(job["job_id"])
        started = observed.setdefault(job_id, now)
        if now - started < CHECK_INTERVAL_S:
            continue
        try:
            _check_claim(rt, job, now - started)
        except (sqlite3.Error, OSError, ValueError):
            logger.warning(
                "Could not inspect scheduled claim %s", job_id, exc_info=True
            )


def _check_claim(rt: Any, job: dict[str, Any], elapsed: float) -> None:
    job_id, run_id = job["job_id"], job["run_id"]
    exec_sid = f"sess_job_{job['series_id'] or job_id}"
    req = rt.store.get_request(run_id) if run_id else None
    if req and req["session_id"] != exec_sid:
        # A result from another conversation is never usable evidence.
        req = None
    if req and req["status"] in {"completed", "failed", "interrupted", "cancelled"}:
        result = dict(req["result"])
        done = req["status"] == "completed" and _is_complete_result(result)
        if not done and not result.get("error"):
            result["error"] = (
                result.get("content") or "The scheduled run did not finish."
            )
        settle(
            rt,
            job_id,
            status="done" if done else "failed",
            result=result,
            completion_checker=rt._verify_workspace_completion,
            on_delivery=lambda delivery: rt.hub.publish_scheduled_result(**delivery),
        )
        return
    if elapsed < (RUN_TIMEOUT_S if req else ADMISSION_TIMEOUT_S):
        return

    # Settle first to fence the start guard of a queued job. A late worker
    # cannot overwrite the receipt, enqueue another occurrence or post twice.
    settle(
        rt,
        job_id,
        status="failed",
        result={
            "ok": False,
            "verdict": "timeout",
            "uncertain": True,
            "run_id": run_id,
            "error": "Scheduled work timed out. The outcome is unknown. Review before retrying.",
        },
        on_delivery=lambda delivery: rt.hub.publish_scheduled_result(**delivery),
    )
    if not run_id or rt.coordinator.cancel_queued(exec_sid, run_id):
        return
    generation = rt.coordinator.active_generation(exec_sid)
    if (
        generation
        and rt.coordinator.queue_state(exec_sid)["active_request_id"] == run_id
    ):
        rt.coordinator.cancel_active(
            exec_sid, reason="Scheduled work timed out.", expected_generation=generation
        )

"""Completion callback for delegated workers: settlement, mirroring, handoff and events (extracted from subagent_delegator)."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any

from .bot_dm_service import append_agent_session, append_bot_dm_message
from .reactive_wake_coordinator import detect_unexecuted_prose_diff

logger = logging.getLogger(__name__)


def _make_delegate_on_done(
    rt: Any,
    *,
    t0: float,
    clean_role: str,
    clean_task: str,
    read_only: bool,
    wait: bool,
    goal_id: str,
    task_title: str,
    target_workspace: Any,
    wt_manager: Any,
    worktree_info: Any,
    origin: Any,
    origin_session: Any,
    handoff_target: Any,
    handoff_id: str,
    spawn_request_id: str,
    can_mirror: Any,
) -> Any:
    """Build the completion callback for a delegated worker (settlement, mirroring, handoff, events)."""

    def _on_done(result: Mapping[str, Any]) -> None:
        from . import subagent_delegator as _delegator

        _update_completed_subagent_meta = _delegator._update_completed_subagent_meta
        _append_worktree_diff_summary = _delegator._append_worktree_diff_summary
        _record_subagent_telemetry_and_dossier = _delegator._record_subagent_telemetry_and_dossier
        _deliver_subagent_handoff = _delegator._deliver_subagent_handoff
        res = dict(result or {})
        aid = str(res.get("agent_id") or "")
        if aid in rt._subagent_meta:
            rt._subagent_meta[aid].pop("inherited_route", None)
        summary = str(res.get("content") or res.get("error") or "").strip()
        status = res["status"]
        evidence = {"verification": res["verification"]} if res.get("verification") else {}
        verdict = str(res.get("verdict") or "complete").strip().lower()
        steps = int(res.get("steps") or 0)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        _update_completed_subagent_meta(
            rt,
            aid,
            res,
            summary=summary,
            status=status,
            verdict=verdict,
            steps=steps,
            target_workspace=target_workspace,
        )
        summary = _append_worktree_diff_summary(wt_manager, worktree_info, target_workspace, summary)
        from .assignment_coordinator import extract_turn_evidence

        ev_check = extract_turn_evidence(res)
        wt_has_changes = bool((worktree_info or {}).get("diff_preview"))
        fake_diff_err = detect_unexecuted_prose_diff(
            summary,
            read_only=bool(read_only),
            mutating_tool_calls=ev_check.mutating_tool_calls,
            worktree_has_changes=wt_has_changes,
        )
        structured_res = res.get("structured_result") if isinstance(res.get("structured_result"), Mapping) else {}
        evidence["tool_counts"] = {
            "ok": ev_check.ok_tool_calls,
            "failed": ev_check.failed_tool_calls,
            "mutating": ev_check.mutating_tool_calls,
        }
        evidence["evidence_verified"] = bool(structured_res.get("evidence_verified", False))
        evidence["verification_status"] = str(
            structured_res.get("verification_status")
            or ("unverified_narrative" if ev_check.ok_tool_calls == 0 else "unverified_tools_only")
        )
        if fake_diff_err:
            evidence["unexecuted_diff_warning"] = True
            evidence["evidence_verified"] = False
            evidence["verification_status"] = "failed"
            status = "failed"
            verdict = "incomplete"
            summary = f"{summary}\n\n> [HARNESS FAILURE] {fake_diff_err}"
            if aid in rt._subagent_meta:
                rt._subagent_meta[aid].update({"status": status, "verdict": verdict, "error": fake_diff_err})
        _record_subagent_telemetry_and_dossier(
            rt,
            aid=aid,
            clean_role=clean_role,
            clean_task=clean_task,
            res=res,
            elapsed_ms=elapsed_ms,
            goal_id=goal_id,
            summary=summary,
        )
        try:
            append_agent_session(
                rt,
                f"@{clean_role}",
                f"[{verdict} · {steps} steps] {task_title}\n\n{summary[:1600]}",
                kind="subagent_done",
                meta={"agent_id": aid, "role": clean_role, "goal_id": goal_id, "verdict": verdict, "steps": steps},
            )
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        if summary and can_mirror():
            try:
                append_bot_dm_message(
                    rt,
                    clean_role,
                    "assistant",
                    summary[:6000],
                    meta={"source": "delegate_task", "agent_id": aid, "goal_id": goal_id, "verdict": verdict, "steps": steps},
                )
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        same_chat = origin is None or origin.matches(rt)
        if not wait and origin_session and same_chat and summary:
            _deliver_subagent_handoff(
                rt,
                origin=origin,
                origin_session=origin_session,
                handoff_target=handoff_target,
                handoff_id=handoff_id,
                clean_role=clean_role,
                verdict=verdict,
                steps=steps,
                task_title=task_title,
                summary=summary,
                status=status,
                evidence=evidence,
                aid=aid,
                goal_id=goal_id,
            )
        done_payload = {
            "agent_id": aid,
            "role": clean_role,
            "goal_id": goal_id,
            "title": task_title,
            "verdict": verdict,
            "steps": steps,
            "summary": summary[:600],
            "status": status,
            **evidence,
            "ts": time.time(),
        }
        # The orchestration bus already bridges the terminal event to the global bus.
        if origin_session and same_chat and rt.hub is not None and (origin is None or origin.matches(rt)):
            try:
                rt.hub.publish(origin_session, f"subagent.{status}", done_payload)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        if not wait and spawn_request_id and same_chat and getattr(rt, "reactive_wake", None) is not None:
            rt.reactive_wake.on_subagent_settled(
                origin_session=origin_session,
                origin=origin,
                spawn_request_id=spawn_request_id,
                agent_id=aid,
                role=clean_role,
                title=task_title,
                status=status,
                verdict=verdict,
                steps=steps,
                summary=summary,
            )

    return _on_done

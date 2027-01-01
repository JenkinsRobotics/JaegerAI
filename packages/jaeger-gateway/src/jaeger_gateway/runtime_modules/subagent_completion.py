"""Completion callback for delegated workers: settlement, mirroring, handoff and events (extracted from subagent_delegator)."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any

from .bot_dm_service import append_agent_session, append_bot_dm_message
from .reactive_wake_coordinator import detect_unexecuted_prose_diff

logger = logging.getLogger(__name__)


def _mirror_group_handoff(rt: Any, *, origin: Any, session_id: str, group_id_at_launch: str,
                          handoff_id: str, role: str, title: str, summary: str,
                          verdict: str, steps: int) -> None:
    """Mirror a completed owner-launched handoff only to its still-active originating group.

    The session handoff remains the durable receipt; the group log is a second,
    idempotent presentation. Never mirror to a different group or a removed agent.
    """
    from ..core_groups_store import CoreGroupStore, is_group_estop_active

    if origin is None or not origin.matches(rt):
        return
    row = rt.store.get_session(session_id)
    meta = row.get("metadata") if isinstance(row, Mapping) else None
    if not isinstance(meta, Mapping) or meta.get("kind") != "group":
        return
    group_id = str(meta.get("group_id") or "").strip()
    if not group_id_at_launch or group_id != group_id_at_launch or is_group_estop_active(
        getattr(rt, "state_dir", None), getattr(rt, "governor", None)
    ):
        return
    groups = CoreGroupStore(rt.store)
    group = groups.get_group(group_id)
    if not group or group["status"] != "active":
        return
    members = {m["member_id"] for m in group["members"] if m.get("kind") == "agent"}
    # The primary coordinator launched the assignment. Do not impersonate the
    # worker, who might have been removed from the group while it was running.
    if "jaeger" not in members:
        return
    text = f"**@{role} handoff ({verdict} · {steps} steps — {title})**\n\n{summary[:3000]}"
    groups.append_message(
        group_id, sender_id="jaeger", sender_kind="agent", content=text,
        idempotency_key=f"worker-handoff:{handoff_id}",
        metadata={"session_id": session_id, "source": "subagent_handoff", "worker_role": role},
    )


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
    origin_group_id: str,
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
        if res.get("execution"):
            evidence["execution"] = res["execution"]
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
        except Exception:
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
            except Exception:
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
            try:
                _mirror_group_handoff(
                    rt, origin=origin, session_id=origin_session, group_id_at_launch=origin_group_id,
                    handoff_id=handoff_id, role=clean_role, title=task_title, summary=summary, verdict=verdict, steps=steps,
                )
            except Exception:
                logger.warning("Group handoff mirror failed for %s", origin_session, exc_info=True)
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
            except Exception:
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

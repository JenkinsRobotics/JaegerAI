"""Subagent delegation, steering, instant autonomous dispatch, and status inspection."""

from __future__ import annotations

import re
import time
from typing import Any, Mapping

from jaeger_contracts import SandboxProfile
from jaeger_tools import WorktreeManager

from ..sse_middleware import _TRUSTED_SUPERVISED_SESSION
from ..store import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID
from .bot_dm_service import append_agent_session, append_bot_dm_message
from .turn_model_router import record_turn_telemetry


def delegate_task(
    rt: Any,
    *,
    task: str,
    role: str = "worker",
    read_only: bool = False,
    wait: bool = False,
    timeout_s: float = 90.0,
    max_steps: int = 28,
    goal_id: str = "",
    title: str = "",
    isolate_worktree: bool = False,
) -> dict[str, Any]:
    if rt.governor.snapshot().get("estop_active"):
        raise RuntimeError("Subagent delegation blocked while E-Stop is active.")
    clean_task = (task or "").strip()
    if not clean_task or len(clean_task) > 12_000:
        raise ValueError("task must be 1-12000 characters")
    clean_role = re.sub(r"[^a-z0-9_-]+", "_", (role or "worker").strip().lower())[:32] or "worker"
    parent_id = AGENT_SESSION_ID
    origin_session = _TRUSTED_SUPERVISED_SESSION.get() or MAIN_CHAT_SESSION_ID
    allow_net = not bool(read_only)
    task_title = title or clean_task.splitlines()[0][:140]
    target_workspace = rt.workspace
    worktree_info: dict[str, Any] | None = None
    wt_manager: WorktreeManager | None = None
    if isolate_worktree and not read_only and (rt.workspace / ".git").exists():
        try:
            wt_manager = WorktreeManager(rt.workspace)
            wt = wt_manager.create(f"{clean_role}-{task_title[:32]}")
            target_workspace = wt.path
            worktree_info = {
                "name": wt.name,
                "branch": wt.branch,
                "path": str(wt.path),
                "base_ref": wt.base_ref,
            }
        except Exception:  # noqa: BLE001
            wt_manager = None
            worktree_info = None
    parent_profile = SandboxProfile(
        workspace=target_workspace,
        allow_network=allow_net,
        read_only_default=bool(read_only),
    )
    requested_profile = SandboxProfile(
        workspace=target_workspace,
        allow_network=allow_net,
        read_only_default=bool(read_only),
    )
    dossier_block = rt.dossiers.render_prompt_block(goal_id) if goal_id else ""
    full_task = f"{dossier_block}\n\n{clean_task}".strip() if dossier_block else clean_task
    t0 = time.monotonic()

    def _on_done(result: Mapping[str, Any]) -> None:
        res = dict(result or {})
        aid = str(res.get("agent_id") or "")
        summary = str(res.get("content") or "").strip()
        verdict = str(res.get("verdict") or "complete").strip().lower()
        steps = int(res.get("steps") or 0)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        wt_diff_text = ""
        if wt_manager is not None and worktree_info is not None:
            try:
                wt_diff_text = wt_manager.diff(worktree_info["name"])[:4000]
                worktree_info["diff_preview"] = wt_diff_text
                if wt_diff_text:
                    summary = (
                        f"{summary}\n\nIsolated worktree `{worktree_info['branch']}` (`{worktree_info['path']}`):\n"
                        f"```diff\n{wt_diff_text[:2000]}\n```"
                    ).strip()
            except Exception:  # noqa: BLE001
                pass
        try:
            bg_model_id = (rt._subagent_meta.get(aid) or {}).get("model_id", clean_role)
            record_turn_telemetry(
                rt,
                model_id=str(bg_model_id),
                prompt=clean_task[:400],
                result=res,
                elapsed_ms=elapsed_ms,
            )
        except Exception:  # noqa: BLE001
            pass
        if goal_id and summary:
            try:
                rt.dossiers.record_run(goal_id, summary=summary[:1200])
            except Exception:  # noqa: BLE001
                pass
        try:
            append_agent_session(
                rt,
                f"@{clean_role}",
                f"[{verdict} · {steps} steps] {task_title}\n\n{summary[:1600]}",
                kind="subagent_done",
                meta={"agent_id": aid, "role": clean_role, "goal_id": goal_id, "verdict": verdict, "steps": steps},
            )
        except Exception:  # noqa: BLE001
            pass
        is_roster_bot = rt.bot_roster.get(clean_role) is not None
        if is_roster_bot and summary:
            try:
                append_bot_dm_message(
                    rt,
                    clean_role,
                    "assistant",
                    summary[:6000],
                    meta={"source": "delegate_task", "agent_id": aid, "goal_id": goal_id, "verdict": verdict, "steps": steps},
                )
            except Exception:  # noqa: BLE001
                pass
        if not wait and origin_session and summary:
            try:
                handoff_text = f"**@{clean_role} handoff ({verdict} · {steps} steps — {task_title})**\n\n{summary[:3000]}"
                rt.store.append_message(
                    origin_session,
                    "assistant",
                    handoff_text,
                    metadata={
                        "source": "subagent_handoff",
                        "agent_id": aid,
                        "role": clean_role,
                        "goal_id": goal_id,
                        "verdict": verdict,
                        "steps": steps,
                    },
                )
            except Exception:  # noqa: BLE001
                pass
        done_payload = {
            "agent_id": aid,
            "role": clean_role,
            "goal_id": goal_id,
            "title": task_title,
            "verdict": verdict,
            "steps": steps,
            "summary": summary[:600],
            "ts": time.time(),
        }
        try:
            rt.global_bus.publish("subagent.completed", done_payload)
        except Exception:  # noqa: BLE001
            pass
        if origin_session and rt.hub is not None:
            try:
                rt.hub.publish(origin_session, "subagent.completed", done_payload)
            except Exception:  # noqa: BLE001
                pass

    agent_id = rt.subagents.spawn(
        full_task,
        role=clean_role,
        parent_profile=parent_profile,
        requested_profile=requested_profile,
        depth=1,
        parent_id=parent_id,
        max_steps=max(4, min(int(max_steps), 40)),
        goal_id=goal_id,
        title=task_title,
        is_autonomous=False,
        on_complete=_on_done,
    )
    rt._subagent_meta[agent_id] = {
        "agent_id": agent_id,
        "role": clean_role,
        "goal_id": goal_id,
        "read_only": bool(read_only),
        "task": clean_task[:240],
        "started_at": time.time(),
        **({"worktree": worktree_info} if worktree_info else {}),
    }
    try:
        append_agent_session(
            rt,
            "chief",
            f"Delegated `{agent_id}` (@{clean_role}, read_only={bool(read_only)}): {task_title}",
            kind="subagent_spawn",
            meta={"agent_id": agent_id, "role": clean_role, "goal_id": goal_id, "read_only": bool(read_only)},
        )
        if rt.bot_roster.get(clean_role) is not None:
            append_bot_dm_message(
                rt,
                clean_role,
                "user",
                f"Delegated from Jaeger: {task_title}\n\n{clean_task[:1200]}",
                meta={"source": "delegate_task", "agent_id": agent_id, "goal_id": goal_id, "read_only": bool(read_only)},
            )
    except Exception:  # noqa: BLE001
        pass
    rt.global_bus.publish(
        "subagent.spawned",
        {"agent_id": agent_id, "role": clean_role, "goal_id": goal_id, "read_only": bool(read_only), "task": clean_task[:120]},
    )
    if not wait:
        return {
            "agent_id": agent_id,
            "role": clean_role,
            "goal_id": goal_id,
            "status": "running",
            "message": f"Background worker {agent_id} spawned. Use message_subagent to steer it or delegate_status to check/receive its updates.",
        }
    res = rt.subagents.await_result(agent_id, timeout=max(1.0, min(float(timeout_s), 180.0)))
    return {
        "agent_id": agent_id,
        "role": clean_role,
        "goal_id": goal_id,
        "status": "completed",
        "verdict": res.get("verdict"),
        "steps": res.get("steps"),
        "content": str(res.get("content") or ""),
    }


def message_subagent(
    rt: Any,
    *,
    agent_id: str,
    message: str,
    kind: str = "steer",
) -> dict[str, Any]:
    """Send a live mid-run steering instruction or abort message to an active subagent."""
    aid = str(agent_id or "").strip()
    if not aid:
        raise ValueError("agent_id is required")
    sender = AGENT_SESSION_ID
    clean_kind = str(kind or "steer").strip().lower()
    if clean_kind not in ("steer", "instruction", "abort"):
        clean_kind = "steer"
    if clean_kind == "abort":
        cancelled = rt.subagents.cancel(aid, reason=message or "Cancelled by Jaeger")
        append_agent_session(rt, "chief", f"Cancelled `{aid}`: {message or 'Stopped'}", kind="abort", meta={"agent_id": aid})
        return {"ok": cancelled, "agent_id": aid, "kind": "abort", "cancelled": cancelled}
    append_agent_session(rt, "chief", f"Steered `{aid}`: {message[:400]}", kind=clean_kind, meta={"agent_id": aid})
    return rt.subagents.send_message(sender, aid, message, kind=clean_kind)


def dispatch_autonomous_work(
    rt: Any,
    *,
    task: str = "",
    goal_id: str = "",
    card_id: str = "",
    priority: int = 1,
    role: str = "autonomous_worker",
) -> dict[str, Any]:
    """Instant 'Go Work' handoff: activate/prioritize a goal or Work Board card and launch immediately."""
    if rt.governor.snapshot().get("estop_active"):
        raise RuntimeError("Autonomous dispatch blocked while E-Stop is active.")
    target_gid = str(goal_id or "").strip()
    resolved_title = str(task or "").strip()
    resolved_domain = "general"

    if card_id and not resolved_title:
        try:
            cols = rt.board.summary()["columns"]
            for col_cards in cols.values():
                for c in col_cards:
                    if str(c.get("card_id") or "") == str(card_id):
                        resolved_title = str(c.get("title") or "").strip()
                        notes = str(c.get("notes") or "").strip()
                        if notes:
                            resolved_title = f"{resolved_title}\nNotes: {notes[:500]}"
                        target_gid = target_gid or f"card:{card_id}"
                        rt.board.move_card(str(card_id), "in_progress")
                        break
        except Exception:  # noqa: BLE001
            pass

    if target_gid and not resolved_title:
        for g in rt.learning.list_goals(status=None):
            if g.goal_id == target_gid:
                resolved_title = g.title
                resolved_domain = g.domain
                rt.learning.upsert_goal(
                    goal_id=g.goal_id,
                    domain=g.domain,
                    title=g.title,
                    status="active",
                    priority=max(1, min(int(priority), 3)),
                    checkpoint={**dict(g.checkpoint or {}), "last_owner_touch_at": time.time()},
                    notes=g.notes,
                )
                break

    if not resolved_title:
        raise ValueError("Provide task, goal_id, or card_id to dispatch autonomous work.")

    if not target_gid:
        g = rt.learning.upsert_goal(
            domain=resolved_domain,
            title=resolved_title.splitlines()[0][:140],
            status="active",
            priority=max(1, min(int(priority), 3)),
            checkpoint={"source": "owner_dispatch", "last_owner_touch_at": time.time()},
            notes=resolved_title[:500],
        )
        target_gid = g.goal_id

    res = delegate_task(
        rt,
        task=(
            f"Immediate autonomous work dispatch for [{target_gid}]:\n{resolved_title}\n\n"
            "Execute concrete, reversible Tier 1/2 work now (code, builds, tests, fleet SSH, downloads, renders, Work Board updates). "
            "Update the dossier with FACT / FAILED / ARTIFACT / NEXT lines and call `report_to_parent` when you hit major milestones."
        ),
        role=role,
        read_only=False,
        wait=False,
        max_steps=28,
        goal_id=target_gid,
        title=resolved_title.splitlines()[0][:140],
    )
    return {"ok": True, "dispatched": True, "goal_id": target_gid, **res}


def delegate_status(
    rt: Any,
    *,
    agent_id: str | None = None,
    wait: bool = False,
    timeout_s: float = 30.0,
    drain_inbox: bool = True,
) -> dict[str, Any]:
    inbox = rt.subagents.drain_messages(AGENT_SESSION_ID) if drain_inbox else []
    if agent_id:
        if wait:
            res = rt.subagents.await_result(agent_id, timeout=max(1.0, min(float(timeout_s), 180.0)))
            return {
                "agent_id": agent_id,
                "status": "completed",
                "verdict": res.get("verdict"),
                "steps": res.get("steps"),
                "content": str(res.get("content") or ""),
                "inbox": inbox,
            }
        rec = rt.subagents.get_agent(agent_id)
        if rec is not None:
            return {**rec, "inbox": inbox}
        fut = rt.subagents._futures.get(agent_id)  # noqa: SLF001
        if fut is None:
            raise KeyError(f"Unknown subagent id: {agent_id!r}")
        if not fut.done():
            return {**rt._subagent_meta.get(agent_id, {"agent_id": agent_id}), "status": "running", "inbox": inbox}
        res = fut.result()
        return {
            **rt._subagent_meta.get(agent_id, {"agent_id": agent_id}),
            "status": "completed",
            "verdict": res.get("verdict"),
            "content": str(res.get("content") or ""),
            "inbox": inbox,
        }
    items = rt.subagents.list_agents(include_completed=True, limit=20)
    return {"subagents": items, "count": len(items), "inbox": inbox}

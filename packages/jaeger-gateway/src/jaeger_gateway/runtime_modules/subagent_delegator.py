"""Subagent delegation, steering, instant autonomous dispatch, and status inspection."""

from __future__ import annotations

import re
import sqlite3
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jaeger_contracts import SandboxProfile
from jaeger_orchestration import SpecialistBot
from jaeger_tools import WorktreeManager

from ..agent_registry import resolve_agent_id, resolve_role_or_agent_id
from ..coordinator import ACTIVE_RUN_CONTEXT
from ..sse_middleware import _TRUSTED_SUPERVISED_SESSION
from ..store import AGENT_SESSION_ID, resolve_dispatch_session_id
from .bot_dm_service import append_agent_session, append_bot_dm_message
from .reactive_wake_coordinator import detect_unexecuted_prose_diff as detect_unexecuted_prose_diff
from .tool_dispatcher import workspace_for_session
from .turn_model_router import BackgroundRoute, record_turn_telemetry
from .worker_context import build_prior_execution_trace, build_session_worker_context
from .subagent_completion import _make_delegate_on_done
from .worker_decisions import owner_origin, workers_in_chat
import logging

logger = logging.getLogger(__name__)


def worker_specialist(
    rt: Any, role: str, *, admission: Mapping[str, Any] | None = None,
) -> SpecialistBot | None:
    """Prefer canonical IDs over display names and reject ambiguous aliases."""
    key = role.strip().lower()
    canonical_key = resolve_agent_id(key)
    resolver = getattr(rt.bot_roster, "resolve", None)
    bot: SpecialistBot | None = None
    if callable(resolver):
        if canonical_key:
            bot = resolver(canonical_key)
        if bot is None and key and key != canonical_key:
            bot = resolver(key)
    else:
        bots = rt.bot_roster.list_bots()
        bot = next((b for b in bots if b.bot_id.lower() == canonical_key), None)
        if bot is None and key != canonical_key:
            bot = next((b for b in bots if b.bot_id.lower() == key), None)
        if bot is None:
            bot = next((b for b in bots if key in {a.lower() for a in getattr(b, "aliases", ())}), None)
        if bot is None:
            matches = [b for b in bots if b.name.lower() == key]
            if len(matches) > 1:
                raise ValueError("Ambiguous specialist name. Use the specialist ID.")
            bot = matches[0] if matches else None
    if bot is None and canonical_key:
        bots = rt.bot_roster.list_bots()
        bot = next((b for b in bots if resolve_agent_id(b.bot_id) == canonical_key), None)
    if bot is None and key:
        role_canon = resolve_role_or_agent_id(key)
        if role_canon != canonical_key:
            bots = rt.bot_roster.list_bots()
            bot = next((b for b in bots if resolve_role_or_agent_id(b.bot_id) == role_canon), None)
        if bot is None:
            from .assignment_coordinator import enabled_specialist

            bot = enabled_specialist(rt, key)
        if bot is None and (canonical_key.startswith("profile-") or key.startswith("profile-")):
            from .bot_dm_service import resolve_specialist_bot

            bot = resolve_specialist_bot(rt, canonical_key or key)
    if bot is not None and not bot.enabled:
        raise ValueError(f"Specialist {bot.bot_id} is disabled.")
    if admission:
        if "specialist_binding" in admission and admission["specialist_binding"] != specialist_binding(bot):
            raise ValueError("Specialist or model selection changed before launch. Dispatch again.")
        if admission.get("assignment_id") and (bot is None or bot.bot_id != role):
            raise ValueError("Assigned specialist changed before launch.")
    return bot


def specialist_binding(bot: SpecialistBot | None) -> tuple[str, float, str] | None:
    """Bind the selected provider and roster generation across the thread handoff."""
    return (bot.bot_id, bot.created_at, bot.model_override) if bot else None


def capture_worker_route(
    rt: Any, bot: SpecialistBot | None, *, is_autonomous: bool = False,
) -> dict[str, Any]:
    """Capture once before spawn. Keep this binding private to the worker handoff."""
    if bot is not None and not bot.enabled:
        raise ValueError(f"Specialist {bot.bot_id} is disabled.")
    pinned = bot is not None and bot.model_override.strip()
    return {
        "specialist_binding": specialist_binding(bot),
        "inherited_route": None if pinned else BackgroundRoute.capture(rt, is_autonomous=is_autonomous),
    }


def _worker_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """Use the orchestrator's settled state for both awaited and polled results."""
    return {
        "status": result["status"],
        "verdict": result.get("verdict"),
        "steps": result.get("steps"),
        "content": str(result.get("content") or ""),
        **{key: result[key] for key in ("verification", "error", "contract", "execution") if result.get(key)},
    }


def _update_completed_subagent_meta(
    rt: Any,
    aid: str,
    res: Mapping[str, Any],
    *,
    summary: str,
    status: str,
    verdict: str,
    steps: int,
    target_workspace: Path,
) -> None:
    if aid not in rt._subagent_meta:
        return
    prior_msgs = build_prior_execution_trace(res.get("messages") or [])
    rt._subagent_meta[aid].update({
        "final_summary": summary[:3500],
        "verdict": verdict,
        "steps": steps,
        "status": status,
        "prior_transcript": prior_msgs,
        "workspace_path": str(target_workspace),
    })

def _append_worktree_diff_summary(
    wt_manager: WorktreeManager | None,
    worktree_info: dict[str, Any] | None,
    target_workspace: Path,
    summary: str,
) -> str:
    if wt_manager is None or worktree_info is None:
        return summary
    try:
        changes = wt_manager.diff(target_workspace, max_chars=4000)
        wt_diff_text = (changes["status"] + "\n" + changes["diff"]).strip()[:4000]
        worktree_info["diff_preview"] = wt_diff_text
        if wt_diff_text:
            return (
                f"{summary}\n\nIsolated worktree `{worktree_info['branch']}` (`{worktree_info['path']}`):\n"
                f"```diff\n{wt_diff_text[:2000]}\n```"
            ).strip()
        return (
            f"{summary}\n\nIsolated worktree `{worktree_info['branch']}` (`{worktree_info['path']}`): "
            "**0 files changed** (no uncommitted or committed edits detected)."
        ).strip()
    except (RuntimeError, OSError) as exc:
        worktree_info["diff_error"] = str(exc)
    return summary


def _deliver_subagent_handoff(
    rt: Any,
    *,
    origin: Any,
    origin_session: str,
    handoff_target: tuple[float, str] | None,
    handoff_id: str,
    clean_role: str,
    verdict: str,
    steps: int,
    task_title: str,
    summary: str,
    status: str,
    evidence: Mapping[str, Any],
    aid: str,
    goal_id: str,
) -> None:
    if handoff_target is None:
        raise RuntimeError("The worker's original chat is unavailable.")
    handoff_text = f"**@{clean_role} handoff ({verdict} · {steps} steps — {task_title})**\n\n{summary[:3000]}"
    metadata = {
        "source": "subagent_handoff", "handoff_id": handoff_id, "status": status, **evidence,
        "agent_id": aid, "role": clean_role, "goal_id": goal_id, "verdict": verdict, "steps": steps,
    }
    for attempt in range(2):
        if attempt and origin is not None and not origin.matches(rt):
            raise RuntimeError("The worker's original project changed.")
        try:
            rt.store.append_message(
                origin_session, "assistant", handoff_text, metadata=metadata, handoff_target=handoff_target,
            )
            break
        except sqlite3.OperationalError:
            if attempt:
                raise
            time.sleep(0.05)
    # Mirror handoff into CoreGroupStore + live hub when originating from a group chat.
    try:
        sess_row = rt.store.get_session(origin_session) if hasattr(rt.store, "get_session") else None
        sess_meta = (sess_row or {}).get("metadata") if isinstance(sess_row, Mapping) else None
        group_id = str((sess_meta or {}).get("group_id") or "").strip() if isinstance(sess_meta, Mapping) else ""
        if group_id:
            from ..core_groups_store import CoreGroupStore

            CoreGroupStore(rt.store).append_message(
                group_id,
                sender_id=clean_role,
                content=handoff_text,
                sender_kind="agent",
                hop_count=1,
                idempotency_key=f"handoff:{handoff_id}",
                metadata={"session_id": origin_session, "sender_name": f"@{clean_role}", "handoff_id": handoff_id, "agent_id": aid},
                is_relay=False,
            )
            hub = getattr(rt, "hub", None)
            if hub is not None and callable(getattr(hub, "publish", None)):
                hub.publish(origin_session, "text.delta", {"delta": f"\n\n---\n\n{handoff_text}"})
    except Exception:
        logger.debug("Group handoff mirror skipped for %s", origin_session, exc_info=True)


def _resolve_delegate_workspace(
    rt: Any,
    *,
    supervised: str | None,
    clean_role: str,
    task_title: str,
    isolate_worktree: bool,
    resume_worktree: Path | None,
    explicit_workspace: str | Path | None = None,
) -> tuple[Path, Path, dict[str, Any] | None, WorktreeManager | None]:
    if explicit_workspace is not None and str(explicit_workspace).strip():
        cand = Path(str(explicit_workspace).strip()).expanduser().resolve()
        home = Path.home().resolve()
        if cand == home or cand == cand.parent or not cand.is_dir():
            raise ValueError("Subagent workspace must be an existing project folder (not home directory or root).")
        restricted = {".ssh", ".aws", ".gnupg", ".kube", ".jaeger"}
        if any(p.lower() in restricted for p in cand.parts):
            raise ValueError("Subagent workspace cannot target restricted credential folders.")
        base_project = cand
    else:
        base_project = workspace_for_session(rt, supervised, require_bound=True) if supervised else rt.workspace
    target_workspace = (
        resume_worktree.resolve()
        if (resume_worktree is not None and resume_worktree.is_dir())
        else base_project
    )
    worktree_info: dict[str, Any] | None = None
    wt_manager: WorktreeManager | None = None
    if isolate_worktree:
        if not (target_workspace / ".git").exists():
            raise RuntimeError("Isolated worktree requires a Git repository root as the workspace")
        try:
            wt_manager = WorktreeManager()
            wt = wt_manager.create(target_workspace, task_name=f"{clean_role}-{task_title[:32]}")
        except (RuntimeError, OSError) as exc:
            raise RuntimeError(f"Could not create isolated worktree: {exc}") from exc
        target_workspace = Path(wt.path)
        worktree_info = wt.to_dict()
    if not target_workspace.is_dir():
        raise RuntimeError("Delegate workspace is unavailable")
    return base_project, target_workspace, worktree_info, wt_manager


def _resolve_card_dispatch_target(rt: Any, card_id: str, target_gid: str) -> tuple[str, str]:
    clean_cid = str(card_id).strip()
    if clean_cid.startswith("tb_") and hasattr(rt, "task_board"):
        tb_item = rt.task_board.get(clean_cid)
        if tb_item is not None:
            return f"{tb_item.title}\n{tb_item.brief}".strip(), target_gid or tb_item.goal_id or tb_item.item_id
    try:
        for col_cards in rt.board.summary()["columns"].values():
            for c in col_cards:
                if str(c.get("card_id") or "") == clean_cid:
                    title = str(c.get("title") or "").strip()
                    notes = str(c.get("notes") or "").strip()
                    if notes:
                        title = f"{title}\nNotes: {notes[:500]}"
                    rt.board.move_card(clean_cid, "in_progress")
                    return title, target_gid or f"card:{clean_cid}"
    except Exception:
        logger.debug("Could not resolve board card %s for dispatch", clean_cid, exc_info=True)
    return "", target_gid


def _record_subagent_telemetry_and_dossier(
    rt: Any,
    *,
    aid: str,
    clean_role: str,
    clean_task: str,
    res: Mapping[str, Any],
    elapsed_ms: int,
    goal_id: str,
    summary: str,
) -> None:
    try:
        bg_model_id = (rt._subagent_meta.get(aid) or {}).get("model_id", clean_role)
        record_turn_telemetry(
            rt,
            reason="delegation", automatic=True,
            model_id=str(bg_model_id),
            prompt=clean_task[:400],
            result=res,
            elapsed_ms=elapsed_ms,
        )
    except Exception:
        logger.debug("Could not record subagent turn telemetry", exc_info=True)
    if goal_id and summary:
        try:
            rt.dossiers.record_run(goal_id, summary=summary[:1200])
        except Exception:
            logger.debug("Could not record subagent dossier run", exc_info=True)


def delegate_task(
    rt: Any,
    *,
    task: str,
    role: str = "",
    profile_id: str = "",
    _resume_profile: Mapping[str, Any] | None = None,
    _default_role: str = "worker",
    read_only: bool = False,
    wait: bool = False,
    timeout_s: float = 90.0,
    max_steps: int = 28,
    goal_id: str = "",
    title: str = "",
    workspace: str | Path | None = None,
    isolate_worktree: bool = False,
    resume_worktree: Path | None = None,
    deliverables: list[str] | tuple[str, ...] | None = None,
    output_schema: Mapping[str, Any] | None = None,
    tool_scope: list[str] | tuple[str, ...] | None = None,
    batch: list[Mapping[str, Any]] | None = None,
    parent_agent_id: str = "",
) -> dict[str, Any]:
    if rt.governor.snapshot().get("estop_active"):
        raise RuntimeError("Subagent delegation blocked while E-Stop is active.")
    clean_task = (task or "").strip()
    if not clean_task or len(clean_task) > 12_000:
        raise ValueError("task must be 1-12000 characters")
    from . import delegation_contract as contract, planner_pair
    tool_scope = contract.scope(tool_scope)
    contract.requirements(deliverables, output_schema)
    if batch is not None and batch != []:
        from functools import partial
        return contract.dispatch_batch(
            partial(delegate_task, rt), batch, task=clean_task, role=role, profile_id=profile_id,
            read_only=read_only, max_steps=max_steps, goal_id=goal_id, workspace=workspace,
            isolate_worktree=isolate_worktree, tool_scope=tool_scope, deliverables=deliverables,
            output_schema=output_schema, parent_agent_id=parent_agent_id)
    requested = (role or "").strip().lower()
    method = _resume_profile
    if profile_id:
        from ..work_profiles import resolve_profile
        method = resolve_profile(rt.state_dir, profile_id)
    if method and requested:
        raise ValueError("Choose a temporary profile or a roster role, not both.")
    bot = worker_specialist(rt, requested) if requested else None
    clean_role = bot.bot_id if bot else re.sub(r"[^a-z0-9_-]+", "_", requested or _default_role)[:32]
    route = capture_worker_route(rt, bot)
    binding = route["specialist_binding"]

    def _can_mirror() -> bool:
        if binding is None:
            return False
        current = rt.bot_roster.get(clean_role)
        return bool(current and current.enabled and specialist_binding(current) == binding)

    parent_id = AGENT_SESSION_ID
    supervised = _TRUSTED_SUPERVISED_SESSION.get()
    active_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    spawn_request_id = str(active_ctx.get("request_id") or "")
    origin_session = supervised or resolve_dispatch_session_id(rt)
    pair = planner_pair.admitted_pair(rt, supervised, active_ctx, bot)
    from .worker_reviews import review_anchor
    destination = rt.store.get_session(origin_session) if not wait else None
    anchor = review_anchor(rt, origin_session) if destination and spawn_request_id else None
    handoff_target = (destination["created_at"], destination["workspace"]) if destination else None
    handoff_id = uuid.uuid4().hex
    allow_net = not bool(read_only)
    task_title = title or clean_task.splitlines()[0][:140]
    if method and not _resume_profile:
        task_title = f"{method['name']} v{method['version']} · {task_title}"[:140]
    project, target_workspace, worktree_info, wt_manager = _resolve_delegate_workspace(
        rt,
        supervised=supervised,
        clean_role=clean_role,
        task_title=task_title,
        isolate_worktree=isolate_worktree,
        resume_worktree=resume_worktree,
        explicit_workspace=workspace,
    )
    origin = owner_origin(rt, supervised, project, target_workspace) if supervised else None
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
    origin_history = ""
    if origin_session and not clean_task.startswith("Resuming prior subagent "):
        origin_history = build_session_worker_context(
            getattr(rt, "store", None),
            origin_session,
            current_task=clean_task,
            drop_last=False,
            fetch_limit=60,
            max_total_chars=4_500,
            recent_count=12,
        )
    task_parts = [p for p in (
        dossier_block,
        (f"Working method only; no added authority or changes to the assignment:\n{method['instructions']}\nEnd working method." if method else ""),
        f"[Origin Thread Context]:\n{origin_history}" if origin_history else "",
        clean_task,
    ) if p]
    full_task = contract.describe("\n\n".join(task_parts), deliverables, output_schema)
    t0 = time.monotonic()

    _on_done = _make_delegate_on_done(
        rt,
        t0=t0,
        clean_role=clean_role,
        clean_task=clean_task,
        read_only=read_only,
        wait=wait,
        goal_id=goal_id,
        task_title=task_title,
        target_workspace=target_workspace,
        wt_manager=wt_manager,
        worktree_info=worktree_info,
        origin=origin,
        origin_session=origin_session,
        origin_group_id=(
            str((destination.get("metadata") or {}).get("group_id") or "").strip()
            if destination and (destination.get("metadata") or {}).get("kind") == "group"
            else ""
        ),
        handoff_target=handoff_target,
        handoff_id=handoff_id,
        spawn_request_id=spawn_request_id,
        can_mirror=_can_mirror,
    )

    execution_meta: dict[str, Any] = {}

    def _on_start(agent_id: str) -> None:
        nonlocal execution_meta
        # Install metadata before the thread can resolve its model or finish.
        rt._subagent_meta[agent_id] = execution_meta = {
            "pair": pair,
            "agent_id": agent_id,
            "role": clean_role,
            "goal_id": goal_id,
            "read_only": bool(read_only),
            "origin_session": origin_session,
            "owner_origin": origin,
            "spawn_request_id": spawn_request_id,
            "review_anchor": anchor,
            "planner_model": (active_ctx.get("active_model_info") or {}).get("model_id", ""),
            **route,
            "implicit_role": not requested,
            **({"work_profile": dict(method)} if method else {}),
            "task": clean_task[:240],
            "full_task": clean_task[:3500],
            "workspace_path": str(target_workspace),
            "started_at": time.time(),
            "deliverables": list(deliverables or ()),
            "tool_scope": tool_scope,
            "output_schema": dict(output_schema) if isinstance(output_schema, Mapping) else None,
            "parent_agent_id": parent_agent_id or parent_id,
            "batch_size": len(batch) if batch else 0,
            **({"worktree": worktree_info} if worktree_info else {}),
        }
        if spawn_request_id and origin_session:
            mailbox = rt.coordinator.get_active_mailbox(origin_session)
            if mailbox and mailbox.has_abort():
                execution_meta["parent_stopped"] = True
                rt.subagents.cancel(agent_id, reason="Parent request stopped")

    agent_id = rt.subagents.spawn(
        full_task,
        user_request=clean_task,
        role=clean_role,
        parent_profile=parent_profile,
        requested_profile=requested_profile,
        depth=1,
        parent_id=parent_id,
        max_steps=max(4, min(int(max_steps), 40)),
        goal_id=goal_id,
        title=task_title,
        is_autonomous=False,
        validate_result=lambda result: planner_pair.validate_worker(result, execution_meta, target_workspace, deliverables, output_schema),
        on_start=_on_start,
        on_complete=_on_done,
    )
    try:
        append_agent_session(
            rt, "chief", f"Delegated `{agent_id}` (@{clean_role}, read_only={bool(read_only)}): {task_title}",
            kind="subagent_spawn", meta={"agent_id": agent_id, "role": clean_role, "goal_id": goal_id, "read_only": bool(read_only)},
        )
        if _can_mirror():
            append_bot_dm_message(
                rt, clean_role, "user", f"Delegated from Jaeger: {task_title}\n\n{clean_task[:1200]}",
                meta={"source": "delegate_task", "agent_id": agent_id, "goal_id": goal_id, "read_only": bool(read_only)},
            )
    except Exception:
        logger.debug("Could not log subagent spawn mirror", exc_info=True)
    rt.global_bus.publish(
        "subagent.spawned",
        {"agent_id": agent_id, "role": clean_role, "goal_id": goal_id, "read_only": bool(read_only), "task": clean_task[:120]},
    )
    if not wait:
        return {
            "agent_id": agent_id, "role": clean_role, "goal_id": goal_id, "status": "running",
            **({"worktree": dict(worktree_info)} if worktree_info else {}),
            "message": (
                f"Background worker {agent_id} accepted the assignment. Its report will appear in this chat. "
                "Finish any independent work, give a brief status and end your turn. "
                "Do not poll or repeat the assignment. Use message_subagent for corrections."
            ),
        }
    res = rt.subagents.await_result(agent_id, timeout=max(1.0, min(float(timeout_s), 180.0)))
    return {
        "agent_id": agent_id, "role": clean_role, "goal_id": goal_id, **_worker_result(res),
        **({"worktree": dict(worktree_info)} if worktree_info else {}),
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
    clean_kind = str(kind or "steer").strip().lower()
    if clean_kind == "resume":
        return resume_subagent(rt, agent_id=aid, prompt=message)
    if clean_kind not in ("steer", "instruction", "abort"):
        raise ValueError("Unknown worker message kind")
    abort = clean_kind == "abort"
    if not isinstance(message, str) or len(message) > 4000 or (not abort and not message.strip()):
        raise ValueError("Invalid worker message")
    visible = workers_in_chat(rt, _TRUSTED_SUPERVISED_SESSION.get())
    worker = rt.subagents.get_agent(aid) if visible is None or aid in visible else None
    if worker is None:
        return {"ok": False, "error": "Worker is no longer available."}
    result = rt.subagents.control_live(
        aid, started_at=worker["started_at"], control_revision=worker.get("control_revision", 0),
        kind="abort" if abort else "steer", message=message.strip(),
    )
    if not result["ok"]:
        return result
    action = "Requested stop for" if abort else "Sent a correction to"
    append_agent_session(rt, "chief", f"{action} `{aid}`", kind=clean_kind, meta={"agent_id": aid})
    return {**result, "agent_id": aid, "kind": clean_kind, "delivered_live": True, "cancelled": abort}


def stop_subagent(
    rt: Any,
    *,
    agent_id: str,
    reason: str = "",
) -> dict[str, Any]:
    """Request an immediate stop for a running subagent."""
    aid = str(agent_id or "").strip()
    if not aid:
        raise ValueError("agent_id is required")
    if not isinstance(reason, str) or len(reason) > 4000:
        raise ValueError("Invalid stop reason")
    visible = workers_in_chat(rt, _TRUSTED_SUPERVISED_SESSION.get())
    worker = rt.subagents.get_agent(aid) if visible is None or aid in visible else None
    if worker is None:
        return {"ok": False, "error": "Subagent not found.", "not_found": True}
    if worker.get("status") != "running":
        return {
            "ok": False,
            "error": "Subagent is not running.",
            "status": worker.get("status"),
            "conflict": True,
        }
    res = message_subagent(rt, agent_id=aid, message=reason.strip(), kind="abort")
    if not res.get("ok"):
        return {**res, "conflict": True}
    return {**res, "stopped": True}


def resume_subagent(
    rt: Any,
    *,
    agent_id: str,
    prompt: str,
    max_steps: int = 20,
) -> dict[str, Any]:
    """Resume a finished or stopped subagent with a follow-up instruction."""
    if rt.governor.snapshot().get("estop_active"):
        raise RuntimeError("Subagent resume blocked while E-Stop is active.")
    aid = str(agent_id or "").strip()
    if not aid:
        raise ValueError("agent_id is required")
    if not isinstance(prompt, str):
        raise ValueError("prompt must be a string")
    clean_prompt = prompt.strip()
    if not clean_prompt or len(clean_prompt) > 8000:
        raise ValueError("prompt must be 1-8000 characters")
    visible = workers_in_chat(rt, _TRUSTED_SUPERVISED_SESSION.get())
    worker = rt.subagents.get_agent(aid) if visible is None or aid in visible else None
    if worker is None:
        return {"ok": False, "error": "Subagent not found.", "not_found": True}
    if worker.get("status") == "running":
        return {
            "ok": False,
            "error": "Subagent is still running; steer or stop it first.",
            "status": "running",
            "conflict": True,
        }
    meta = rt._subagent_meta.get(aid) or {}
    role = str(meta.get("role") or worker.get("role") or "worker")
    goal_id = str(meta.get("goal_id") or "")
    read_only = bool(meta.get("read_only", False))
    prior_title = str(worker.get("title") or "").strip()
    prior_status = str(worker.get("status") or meta.get("status") or "completed")
    prior_task = str(meta.get("full_task") or meta.get("task") or worker.get("task") or "").strip()
    prior_summary = str(meta.get("final_summary") or worker.get("summary") or worker.get("error") or "").strip()
    prior_transcript = list(meta.get("prior_transcript") or [])
    wt_info = meta.get("worktree") if isinstance(meta.get("worktree"), Mapping) else None
    wt_path_str = str((wt_info or {}).get("path") or meta.get("workspace_path") or "").strip()
    resume_wt = Path(wt_path_str) if wt_path_str and Path(wt_path_str).is_dir() else None

    resume_title = f"Resume: {prior_title}"[:140] if prior_title else clean_prompt.splitlines()[0][:140]
    sections: list[str] = [
        f"Resuming prior subagent {aid} (@{role}, prior status: {prior_status}"
        + (f", prior task: {prior_title}" if prior_title else "")
        + ")."
    ]
    if prior_task:
        sections.append(f"Original assignment:\n{prior_task[:2400]}")
    if prior_transcript:
        sections.append("Prior worker execution trace:\n" + "\n".join(prior_transcript)[:5500])
    if prior_summary:
        sections.append(f"Prior worker output / handoff summary:\n{prior_summary[:3000]}")
    if resume_wt is not None:
        sections.append(f"Preserved working directory: {resume_wt}")
    sections.append(f"Follow-up instruction:\n{clean_prompt}")
    resume_task = "\n\n".join(sections)[:11_800]
    res = delegate_task(
        rt,
        task=resume_task,
        role="" if meta.get("implicit_role") else role,
        _resume_profile=meta.get("work_profile"),
        deliverables=meta.get("deliverables"), tool_scope=meta.get("tool_scope"),
        output_schema=meta.get("output_schema"),
        read_only=read_only,
        wait=False,
        max_steps=max(4, min(int(max_steps), 40)),
        goal_id=goal_id,
        title=resume_title,
        resume_worktree=resume_wt,
    )
    new_aid = str(res.get("agent_id") or "")
    if new_aid and new_aid in rt._subagent_meta:
        rt._subagent_meta[new_aid]["resumed_from"] = aid
        if wt_info:
            rt._subagent_meta[new_aid]["worktree"] = dict(wt_info)
    return {
        "ok": True,
        "resumed": True,
        "resumed_from": aid,
        "preserved_context": bool(prior_summary or prior_transcript or prior_task),
        **res,
    }


def dispatch_autonomous_work(
    rt: Any,
    *,
    task: str = "",
    goal_id: str = "",
    card_id: str = "",
    priority: int = 1,
    role: str = "",
) -> dict[str, Any]:
    """Instant 'Go Work' handoff: activate/prioritize a goal or Work Board card and launch immediately."""
    if rt.governor.snapshot().get("estop_active"):
        raise RuntimeError("Autonomous dispatch blocked while E-Stop is active.")
    if role and role.strip():
        worker_specialist(rt, role)
    target_gid = str(goal_id or "").strip()
    resolved_title = str(task or "").strip()
    resolved_domain = "general"

    if card_id and not resolved_title:
        resolved_title, target_gid = _resolve_card_dispatch_target(rt, card_id, target_gid)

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
        _default_role="autonomous_worker",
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
    visible = workers_in_chat(rt, _TRUSTED_SUPERVISED_SESSION.get())
    if agent_id and visible is not None and agent_id not in visible:
        return {"ok": False, "error": "Worker is no longer available.", "inbox": []}
    inbox = rt.subagents.drain_messages(AGENT_SESSION_ID, senders=visible) if drain_inbox else []
    if agent_id:
        if wait:
            res = rt.subagents.await_result(agent_id, timeout=max(1.0, min(float(timeout_s), 180.0)))
            return {"agent_id": agent_id, **_worker_result(res), "inbox": inbox}
        rec = rt.subagents.get_agent(agent_id)
        if rec is not None:
            return {**rec, "inbox": inbox}
        fut = rt.subagents._futures.get(agent_id)
        if fut is None:
            raise KeyError(f"Unknown subagent id: {agent_id!r}")
        meta = dict(rt._subagent_meta.get(agent_id, {"agent_id": agent_id}))
        meta.pop("owner_origin", None)
        meta.pop("specialist_binding", None)
        meta.pop("inherited_route", None)
        meta.pop("implicit_role", None)
        if not fut.done():
            return {**meta, "status": "running", "inbox": inbox}
        res = fut.result()
        return {
            **meta,
            **_worker_result(res),
            "inbox": inbox,
        }
    if visible is None:
        items = rt.subagents.list_agents(include_completed=True, limit=20)
    else:
        scoped = [worker for aid in visible if (worker := rt.subagents.get_agent(aid))]
        items = sorted(scoped, key=lambda worker: worker["started_at"], reverse=True)[:20]
    return {"subagents": items, "count": len(items), "inbox": inbox}

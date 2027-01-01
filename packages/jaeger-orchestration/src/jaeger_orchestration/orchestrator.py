"""Standalone multi-agent orchestration implementing OrchestrationPort.

Synthesizes:
- openai-codex (`control/spawn.rs`, `control/mailbox.rs`):
  strict permission-profile intersection on spawn (children NEVER exceed parent
  sandbox authority) + durable eviction-safe agent mailboxes.
- opencode (`subagent-job.ts`, `subagent-depth.ts`) & hermes-agent (`subagent_lifecycle.py`, `cron/scheduler.py`):
  depth-capped background subagents with push-based completion delivery onto EventBusPort
  and tick-based cron scheduling.
- ag2 (`network/hub/arbiter.py`): inline HubArbiter policy gate before mailbox write.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import sqlite3
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jaeger_contracts import EventBusPort, ExecutionLoopPort, SandboxProfile

from .delegation import (
    DelegationContext,
    DelegationRequest,
    DelegationResult,
    ToolBudget,
)
from .step_run_links import link_run_to_step, unlink_run_from_step

_BARE_INTENT_CLAUSE_RE = re.compile(
    r"^(?:(?:i(?:['’]ll| will)|let me|i am going to|i['’]m going to)\s+)"
    r"(?:start by|first|now|begin by|go ahead and|audit|inspect|check|investigate|trace|review|examine|locate|look into|read|run|fix|report back|summarize|verify)\b",
    re.IGNORECASE,
)
_SUBSTANTIVE_FINDING_RE = re.compile(
    r"(```|\b(?:but|however|already|proves?|proven|found|finding|verdict|confirmed|failed|passed|blocked|root cause|error:|traceback|line \d+|lines \d+)\b)",
    re.IGNORECASE,
)


def _is_bare_intent_promise(text: str) -> bool:
    """Return True when a 1-step, zero-tool reply only promises future inspection with no findings."""
    raw = str(text or "").strip()
    if not raw or len(raw) > 480 or _SUBSTANTIVE_FINDING_RE.search(raw):
        return False
    cleaned = re.sub(r"[*_`]+", "", raw).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", cleaned) if s.strip()]
    if not sentences or len(sentences) > 3:
        return False
    return all(_BARE_INTENT_CLAUSE_RE.match(s) is not None for s in sentences)


def _sanitized_trace(exc: Exception):
    """Preserve call sites while excluding exception values, arguments and causes."""
    sites = [
        f"{Path(frame.f_code.co_filename).name}:{line} in {frame.f_code.co_name}"
        for frame, line in traceback.walk_tb(exc.__traceback__)
    ]
    # A raw traceback includes source lines and full local paths, even with a sanitized exception.
    return RuntimeError, RuntimeError(f"{type(exc).__name__} at {' -> '.join(sites[-10:])}"), None


def intersect_sandbox_profiles(parent: SandboxProfile, requested: SandboxProfile | None) -> SandboxProfile:
    """Intersect child sandbox with parent so a child can NEVER widen authority (codex invariant)."""
    if requested is None:
        return parent

    p_ws = parent.workspace.expanduser().resolve(strict=False)
    c_ws = requested.workspace.expanduser().resolve(strict=False)
    # Child workspace must stay inside parent workspace (else clamp to parent workspace)
    effective_ws = c_ws if (c_ws == p_ws or p_ws in c_ws.parents) else p_ws

    p_writable = {p.expanduser().resolve(strict=False) for p in (parent.workspace, *parent.writable_roots)}
    c_writable = [
        r for r in (p.expanduser().resolve(strict=False) for p in requested.writable_roots)
        if any(r == pw or pw in r.parents for pw in p_writable)
    ]

    return SandboxProfile(
        workspace=effective_ws,
        writable_roots=tuple(dict.fromkeys(c_writable)),
        read_only_subpaths=tuple(dict.fromkeys((*parent.read_only_subpaths, *requested.read_only_subpaths))),
        denied_read_paths=tuple(dict.fromkeys((*parent.denied_read_paths, *requested.denied_read_paths))),
        denied_write_paths=tuple(dict.fromkeys((*parent.denied_write_paths, *requested.denied_write_paths))),
        allow_network=bool(parent.allow_network and requested.allow_network),
        allow_tmp_writes=bool(parent.allow_tmp_writes and requested.allow_tmp_writes),
        read_only_default=bool(parent.read_only_default or requested.read_only_default),
    )


ArbiterFn = Callable[[str, str, Mapping[str, Any]], bool]


class DurableMailbox:
    """SQLite eviction-safe inter-agent mailbox with inline HubArbiter gate (codex + ag2)."""

    def __init__(self, state_dir: Path, *, arbiter: ArbiterFn | None = None) -> None:
        self._dir = state_dir.expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "mailboxes.sqlite3"
        self._arbiter = arbiter
        with closing(sqlite3.connect(str(self._db))) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """CREATE TABLE IF NOT EXISTS mail (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    delivered INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                )"""
            )

    def send(self, sender: str, recipient: str, payload: Mapping[str, Any]) -> int:
        if self._arbiter is not None and not self._arbiter(sender, recipient, payload):
            raise PermissionError(f"HubArbiter denied mail from {sender!r} to {recipient!r}")
        with closing(sqlite3.connect(str(self._db))) as conn, conn:
            cur = conn.execute(
                "INSERT INTO mail(sender, recipient, payload_json, created_at) VALUES (?, ?, ?, ?)",
                (sender, recipient, json.dumps(dict(payload), default=str), time.time()),
            )
            return int(cur.lastrowid or 0)

    def drain(self, recipient: str, *, senders: frozenset[str] | None = None) -> list[dict[str, Any]]:
        """Claim matching unread messages once without consuming other conversations' mail."""
        if senders is not None and not senders:
            return []
        with closing(sqlite3.connect(str(self._db))) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id, sender, payload_json, created_at FROM mail WHERE recipient = ? AND delivered = 0 ORDER BY id ASC",
                (recipient,),
            ).fetchall()
            if senders is not None:
                rows = [row for row in rows if row[1] in senders]
            if rows:
                ids = [(r[0],) for r in rows]
                conn.executemany("UPDATE mail SET delivered = 1 WHERE id = ?", ids)
        return [
            {"id": r[0], "sender": r[1], "payload": json.loads(r[2]), "created_at": r[3]}
            for r in rows
        ]

    def peek(self, recipient: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(str(self._db))) as conn:
            rows = conn.execute(
                "SELECT id, sender, payload_json, delivered, created_at FROM mail WHERE recipient = ? ORDER BY id DESC LIMIT ?",
                (recipient, max(1, int(limit))),
            ).fetchall()
        return [
            {
                "id": r[0],
                "sender": r[1],
                "payload": json.loads(r[2]),
                "delivered": bool(r[3]),
                "created_at": r[4],
            }
            for r in reversed(rows)
        ]

    def history(self, agent_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(str(self._db))) as conn:
            rows = conn.execute(
                "SELECT id, sender, recipient, payload_json, delivered, created_at FROM mail "
                "WHERE sender = ? OR recipient = ? ORDER BY id DESC LIMIT ?",
                (agent_id, agent_id, max(1, int(limit))),
            ).fetchall()
        return [
            {
                "id": r[0],
                "sender": r[1],
                "recipient": r[2],
                "payload": json.loads(r[3]),
                "delivered": bool(r[4]),
                "created_at": r[5],
            }
            for r in reversed(rows)
        ]


LoopFactory = Callable[[str, str, SandboxProfile | None], ExecutionLoopPort]


class _StoppedBeforeLaunch(Exception):
    """Internal signal for a queued worker that lost its execution slot."""


class SubagentOrchestrator:
    """Depth-capped background subagent runner with live two-way messaging & push completion delivery."""

    def __init__(
        self,
        *,
        loop_factory: LoopFactory,
        events: EventBusPort | None = None,
        mailbox: DurableMailbox | None = None,
        mailbox_factory: Callable[[], Any] | None = None,
        max_depth: int = 3,
        max_workers: int = 4,
        history_limit: int = 128,
        on_retire: Callable[[str], None] | None = None,
        name: str = "jaeger_orchestration",
    ) -> None:
        self._name = name
        self._loop_factory = loop_factory
        self._events = events
        self._mailbox = mailbox
        self._mailbox_factory = mailbox_factory
        self._max_depth = max(1, int(max_depth))
        self._history_limit = max(1, int(history_limit))
        self._on_retire = on_retire
        self._settled: list[str] = []
        self._pool = ThreadPoolExecutor(max_workers=max(1, int(max_workers)))
        self._lock = threading.Lock()
        self._futures: dict[str, Future[Mapping[str, Any]]] = {}
        self._profiles: dict[str, SandboxProfile | None] = {}
        self._agents: dict[str, dict[str, Any]] = {}
        self._live_mailboxes: dict[str, Any] = {}
        self._delegation_results: dict[str, DelegationResult] = {}

    @property
    def name(self) -> str:
        return self._name

    def effective_profile(self, agent_id: str) -> SandboxProfile | None:
        return self._profiles.get(agent_id)

    def spawn(
        self,
        task: str,
        *,
        role: str,
        parent_profile: SandboxProfile | None = None,
        requested_profile: SandboxProfile | None = None,
        depth: int = 1,
        parent_id: str = "coordinator",
        max_steps: int = 24,
        goal_id: str = "",
        title: str = "",
        is_autonomous: bool = False,
        user_request: str | None = None,
        plan_id: str = "",
        step_id: str = "",
        budget: ToolBudget | None = None,
        context: DelegationContext | None = None,
        run_link_board: Any | None = None,
        validate_result: Callable[[dict[str, Any]], None] | None = None,
        on_start: Callable[[str], None] | None = None,
        on_complete: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> str:
        if depth > self._max_depth:
            raise RecursionError(f"Subagent depth {depth} exceeds max_depth={self._max_depth}")

        child_id = f"sub_{role}_{uuid.uuid4().hex[:8]}"
        effective = (
            intersect_sandbox_profiles(parent_profile, requested_profile)
            if parent_profile is not None
            else requested_profile
        )
        self._profiles[child_id] = effective
        live_mb = self._mailbox_factory() if self._mailbox_factory is not None else None
        now = time.time()
        clean_title = " ".join(str(title or "").split()).strip()[:160]
        if not clean_title:
            first_line = str(task or "").strip().splitlines()[0] if str(task or "").strip() else role
            clean_title = first_line[:160]
        with self._lock:
            self._agents[child_id] = {
                "agent_id": child_id,
                "role": role,
                "title": clean_title,
                "task": str(task or "")[:300],
                "parent_id": parent_id,
                "goal_id": goal_id,
                "plan_id": plan_id or (context.plan_id if context is not None else ""),
                "step_id": step_id or (context.step_id if context is not None else ""),
                "is_autonomous": bool(is_autonomous),
                "status": "running",
                "started_at": now,
                "execution_started_at": None,
                "finished_at": None,
                "steps": 0,
                "verdict": "",
                "summary": "",
                "error": "",
            }
            if live_mb is not None:
                self._live_mailboxes[child_id] = live_mb

        def _run() -> Mapping[str, Any]:
            try:
                with self._lock:
                    rec = self._agents[child_id]
                    if rec["status"] == "cancelled" or (live_mb and getattr(live_mb, "has_abort", lambda: False)()):
                        raise _StoppedBeforeLaunch()
                    rec["execution_started_at"] = time.time()
                factory_sig = inspect.signature(self._loop_factory)
                if "is_autonomous" in factory_sig.parameters:
                    loop = self._loop_factory(child_id, role, effective, is_autonomous=is_autonomous)  # type: ignore[call-arg]
                else:
                    loop = self._loop_factory(child_id, role, effective)
                run_sig = inspect.signature(loop.run_turn)
                run_kwargs: dict[str, Any] = {}
                if "user_request" in run_sig.parameters and user_request is not None:
                    run_kwargs["user_request"] = user_request
                is_ro = bool(getattr(effective, "read_only_default", False))
                steps_val = max(1, int(max_steps))
                default_tools = max(24, min(steps_val * 2, 48)) if is_ro else max(48, min(steps_val * 3, 120))
                eff_budget = (budget or ToolBudget(max_steps=steps_val, max_tool_calls=default_tools)).bounded(
                    is_read_only=is_ro,
                )
                eff_context = context or DelegationContext(
                    task=task,
                    role=role,
                    parent_id=parent_id,
                    goal_id=goal_id,
                    plan_id=plan_id,
                    step_id=step_id,
                    depth=depth,
                )
                run_kwargs.update(eff_budget.to_run_kwargs(run_sig))
                if "allowed_tools" in run_sig.parameters and eff_context.allowed_tools:
                    run_kwargs["allowed_tools"] = eff_context.allowed_tools
                if "denied_tools" in run_sig.parameters and eff_context.denied_tools:
                    run_kwargs["denied_tools"] = eff_context.denied_tools
                if "mailbox" in run_sig.parameters and live_mb is not None:
                    run_kwargs["mailbox"] = live_mb
                if "allow_continue_after_verify" in run_sig.parameters and not getattr(effective, "read_only_default", False):
                    run_kwargs["allow_continue_after_verify"] = True
                prompt_text = eff_context.build_isolated_prompt() if context is not None else task
                from jaeger_loop.check_binding import CheckBinding, active_check

                binding = CheckBinding(child_id, getattr(effective, "workspace", None))
                token = active_check.set(binding)
                try:
                    with self._lock:
                        if rec["status"] == "cancelled" or (live_mb and getattr(live_mb, "has_abort", lambda: False)()):
                            raise _StoppedBeforeLaunch()
                    result = dict(loop.run_turn(prompt_text, **run_kwargs))
                finally:
                    active_check.reset(token)
                result["agent_id"] = child_id
                if validate_result:
                    validate_result(result)
                trusted_check = binding.validate()
                result["role"] = role
                result["goal_id"] = goal_id
                verdict = str(result.get("verdict") or "").lower()
                # Reject a bare promise before recording or publishing a successful settlement.
                if (
                    verdict in {"", "complete", "completed"}
                    and result.get("ok") is not False
                    and result.get("steps") == 1
                    and not result.get("tool_calls")
                    and _is_bare_intent_promise(str(result.get("content") or ""))
                ):
                    verdict = "incomplete"
                    result.update(ok=False, verdict=verdict, error="Worker returned only intent without tool execution.")
                failed = result.get("ok") is False or verdict in {
                    "incomplete", "error", "failed", "budget_exhausted", "loop_halted", "interrupted",
                }
                status = "failed" if failed else "completed"
                with self._lock:
                    rec = self._agents[child_id]
                    if rec["status"] == "cancelled" or verdict == "cancelled":
                        status = "cancelled"
                        result.update(ok=False, verdict="cancelled")
                    result["status"] = rec["status"] = status
                    rec["finished_at"] = time.time()
                    rec["steps"] = int(result.get("steps") or 0)
                    rec["verdict"] = str(result.get("verdict") or "")
                    rec["summary"] = str(result.get("content") or "")[:600]
                    rec["error"] = str(result.get("error") or "")[:240]
                    if result.get("execution"):
                        rec["execution"] = result["execution"]
                    if result.get("verification"):
                        rec["verification"] = result["verification"]
                    structured = DelegationResult.from_raw_result(
                        result,
                        agent_id=child_id,
                        context=eff_context,
                        trusted_check=trusted_check,
                        budget=eff_budget,
                        elapsed_s=max(0.0, (rec["finished_at"] or time.time()) - now),
                    )
                    self._delegation_results[child_id] = structured
                    rec["structured_result"] = structured.to_dict()
                    result["structured_result"] = structured.to_dict()
                if run_link_board is not None and eff_context.step_id:
                    unlink_run_from_step(run_link_board, child_id, final_status=status)
                self._deliver(child_id, parent_id, on_complete, result)
                return result
            except Exception as exc:
                err_res = {
                    "agent_id": child_id,
                    "role": role,
                    "goal_id": goal_id,
                    "verdict": "error",
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}",
                    "content": "",
                }
                with self._lock:
                    rec = self._agents.get(child_id)
                    if rec is not None:
                        if (isinstance(exc, _StoppedBeforeLaunch) or rec["status"] == "cancelled"
                                or (live_mb and getattr(live_mb, "has_abort", lambda: False)())):
                            err_res.update(status="cancelled", verdict="cancelled", error="", ok=False)
                        rec["status"] = err_res["status"]
                        rec["finished_at"] = time.time()
                        rec["verdict"] = err_res["verdict"]
                        rec["error"] = err_res["error"][:240]
                if run_link_board is not None and (step_id or (context.step_id if context is not None else "")):
                    unlink_run_from_step(run_link_board, child_id, final_status=err_res["status"])
                self._deliver(child_id, parent_id, on_complete, err_res)
                if err_res["status"] == "cancelled":
                    return err_res
                raise
            finally:
                with self._lock:
                    self._live_mailboxes.pop(child_id, None)

        eff_plan = plan_id or (context.plan_id if context is not None else "")
        eff_step = step_id or (context.step_id if context is not None else "")
        try:
            if run_link_board is not None and eff_step:
                link_run_to_step(
                    run_link_board,
                    run_id=child_id,
                    plan_id=eff_plan,
                    step_id=eff_step,
                    agent=role,
                    kind="subagent",
                    status="running",
                )
            if on_start is not None:
                on_start(child_id)
            with self._lock:
                future = self._futures[child_id] = self._pool.submit(_run)
            # Immediate callbacks may run synchronously. Never register inside the lock.
            future.add_done_callback(lambda _: self._retire_history(child_id))
        except Exception:
            with self._lock:
                self._agents.pop(child_id, None)
                self._profiles.pop(child_id, None)
                self._live_mailboxes.pop(child_id, None)
            raise
        return child_id

    def _deliver(self, child_id: str, parent_id: str, on_complete, result: dict[str, Any]) -> None:
        """Record each failed channel without rewriting or retrying settled work."""
        result.pop("delivery_failures", None)
        status = result["status"]
        record = self.get_agent(child_id) or {}
        deliveries: list[tuple[str, Callable[[], Any]]] = []
        if self._mailbox is not None:
            kind = "background_result" if status == "completed" else "background_error"
            deliveries.append(("mailbox", lambda: self._mailbox.send(
                child_id, parent_id, {"kind": kind, "result": result},
            )))
        if self._events is not None:
            event = {key: record.get(key) for key in ("agent_id", "role", "goal_id", "verdict", "steps", "title", "summary")}
            event["ts"] = record["finished_at"]
            deliveries.append(("events", lambda: self._events.publish(
                f"subagent.{status}", event, session_id=parent_id,
            )))
        if on_complete is not None:
            deliveries.append(("callback", lambda: on_complete(dict(result))))
        for channel, deliver in deliveries:
            try:
                deliver()
            except Exception as exc:
                result.setdefault("delivery_failures", []).append(channel)
                with self._lock:
                    self._agents[child_id]["delivery_failures"] = list(result["delivery_failures"])
                logging.getLogger(__name__).warning(
                    "Worker result delivery failed on %s", channel, exc_info=_sanitized_trace(exc)
                )

    def _retire_history(self, completed: str) -> None:
        """Bound completed runs only after delivery and callbacks have finished."""
        with self._lock:
            self._settled.append(completed)
            if len(self._settled) <= self._history_limit:
                return
            old = self._settled.pop(0)
            self._agents.pop(old, None)
            self._profiles.pop(old, None)
            self._delegation_results.pop(old, None)
            self._futures.pop(old, None)
        if self._on_retire:
            self._on_retire(old)

    def delegate(
        self,
        request: DelegationRequest,
        *,
        parent_profile: SandboxProfile | None = None,
        requested_profile: SandboxProfile | None = None,
        run_link_board: Any | None = None,
        validate_result: Callable[[dict[str, Any]], None] | None = None,
        on_start: Callable[[str], None] | None = None,
        on_complete: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> str:
        """Spawn a sub-agent using an explicit isolated DelegationContext and ToolBudget."""
        ctx = request.context
        return self.spawn(
            ctx.task,
            role=ctx.role,
            parent_profile=parent_profile,
            requested_profile=requested_profile,
            depth=ctx.depth,
            parent_id=ctx.parent_id,
            max_steps=request.budget.max_steps,
            goal_id=ctx.goal_id,
            title=request.title,
            is_autonomous=request.is_autonomous,
            user_request=request.user_request,
            plan_id=ctx.plan_id,
            step_id=ctx.step_id,
            budget=request.budget,
            context=ctx,
            validate_result=validate_result,
            run_link_board=run_link_board,
            on_start=on_start,
            on_complete=on_complete,
        )

    def get_delegation_result(self, agent_id: str) -> DelegationResult | None:
        """Return the structured DelegationResult for a settled sub-agent, if available."""
        with self._lock:
            return self._delegation_results.get(agent_id)

    def send_message(
        self,
        sender: str,
        recipient: str,
        message: str,
        *,
        kind: str = "steer",
    ) -> dict[str, Any]:
        """Deliver a message to a live or durable subagent/parent inbox (mid-run steering supported)."""
        clean_msg = str(message or "").strip()
        if not clean_msg:
            raise ValueError("message is required")
        mail_id = 0
        if self._mailbox is not None:
            mail_id = self._mailbox.send(sender, recipient, {"kind": kind, "message": clean_msg})
        delivered_live = False
        with self._lock:
            live_mb = self._live_mailboxes.get(recipient)
        if live_mb is not None:
            if kind == "abort":
                if hasattr(live_mb, "abort"):
                    live_mb.abort(clean_msg)
                    delivered_live = True
                elif hasattr(live_mb, "post_abort"):
                    live_mb.post_abort(clean_msg)
                    delivered_live = True
            else:
                if hasattr(live_mb, "steer"):
                    live_mb.steer(f"[Message from {sender}]: {clean_msg}", sender=sender)
                    delivered_live = True
                elif hasattr(live_mb, "post_steer"):
                    live_mb.post_steer(f"[Message from {sender}]: {clean_msg}")
                    delivered_live = True
        if self._events is not None:
            self._events.publish(
                "subagent.message",
                {
                    "mail_id": mail_id,
                    "sender": sender,
                    "recipient": recipient,
                    "kind": kind,
                    "delivered_live": delivered_live,
                    "preview": clean_msg[:180],
                },
                session_id=recipient,
            )
        return {
            "ok": True,
            "mail_id": mail_id,
            "sender": sender,
            "recipient": recipient,
            "kind": kind,
            "delivered_live": delivered_live,
        }

    def steer_live(self, recipient: str, message: str, *, on_applied: Callable[[], None]) -> bool:
        """No durable fallback: a finished worker must not receive a stale steering command."""
        with self._lock:
            worker = self._agents.get(recipient)
            mailbox = self._live_mailboxes.get(recipient)
            if not worker or worker["status"] != "running" or not hasattr(mailbox, "steer"):
                return False
            mailbox.steer(message, sender="owner", on_applied=on_applied)
            return True

    def control_live(
        self, recipient: str, *, started_at: float, control_revision: int, kind: str, message: str
    ) -> dict[str, Any]:
        """Compare the displayed run and revision before delivering to its live mailbox."""
        conflict = {"ok": False, "error": "This worker changed. Review the latest activity."}
        next_revision = control_revision + 1

        def applied() -> None:
            with self._lock:
                if (self._agents.get(recipient) is worker and worker["status"] == "running"
                        and worker.get("control_revision") == next_revision):
                    worker["control_state"] = "applied"

        with self._lock:
            worker = self._agents.get(recipient)
            mailbox = self._live_mailboxes.get(recipient)
            if (not worker or worker["status"] != "running" or worker["started_at"] != started_at
                    or worker.get("control_revision", 0) != control_revision or mailbox is None):
                return conflict
            if kind == "abort" and hasattr(mailbox, "abort"):
                mailbox.abort("Stopped by owner")
                worker["status"] = "cancelled"
                state = "stop_requested"
            elif (kind == "steer" and message.strip() and hasattr(mailbox, "steer")
                  and worker.get("control_state") != "pending"):
                mailbox.steer(message, sender="owner", on_applied=applied)
                state = "pending"
            else:
                return conflict
            worker.update(control_revision=next_revision, control_state=state)
            return {"ok": True, "state": state, "control_revision": next_revision}

    def drain_messages(
        self, recipient: str, *, senders: frozenset[str] | None = None,
    ) -> list[dict[str, Any]]:
        if self._mailbox is None:
            return []
        if senders is None:
            return self._mailbox.drain(recipient)
        return self._mailbox.drain(recipient, senders=senders)

    def cancel(self, agent_id: str, *, reason: str = "Cancelled by coordinator") -> bool:
        with self._lock:
            rec = self._agents.get(agent_id)
            live_mb = self._live_mailboxes.get(agent_id)
            if rec is None or rec["status"] != "running":
                return False
            rec["status"] = "cancelled"
        if live_mb is not None:
            if hasattr(live_mb, "abort"):
                live_mb.abort(reason)
                return True
            if hasattr(live_mb, "post_abort"):
                live_mb.post_abort(reason)
                return True
        return True

    def get_agent(self, agent_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._agents.get(agent_id)
            return dict(rec) if rec is not None else None

    def active_count(self) -> int:
        """Include stopping workers until their loop actually exits."""
        with self._lock:
            return sum(record["finished_at"] is None for record in self._agents.values())

    def list_agents(self, *, include_completed: bool = True, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            items = [dict(v) for v in self._agents.values()]
        items.sort(key=lambda a: float(a.get("started_at") or 0.0), reverse=True)
        active = [a for a in items if a.get("finished_at") is None]
        if not include_completed:
            return [a for a in active if a["status"] == "running"]
        return active + [a for a in items if a.get("finished_at") is not None][:max(1, int(limit))]

    def result_ready(self, agent_id: str) -> bool:
        """The final result can be read without waiting for the handoff callback."""
        with self._lock:
            future = self._futures.get(agent_id)
            return future is not None and future.done()

    def await_result(self, agent_id: str, *, timeout: float = 30.0) -> Mapping[str, Any]:
        with self._lock:
            fut = self._futures.get(agent_id)
        if fut is None:
            raise KeyError(f"Unknown subagent id: {agent_id!r}")
        return fut.result(timeout=timeout)

    def close(self) -> None:
        self._pool.shutdown(wait=True)


@dataclass
class CronJob:
    job_id: str
    interval_s: float
    fn: Callable[[], Any]
    last_run: float = 0.0
    runs: int = 0
    errors: int = 0


class CronScheduler:
    """Deterministic tick-driven recurring job scheduler (hermes-agent pattern)."""

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._jobs: dict[str, CronJob] = {}

    def register(self, job_id: str, interval_s: float, fn: Callable[[], Any]) -> None:
        self._jobs[job_id] = CronJob(job_id=job_id, interval_s=max(0.01, interval_s), fn=fn)

    def tick(self) -> list[str]:
        now = self._clock()
        fired: list[str] = []
        for job in self._jobs.values():
            if job.last_run == 0.0 or (now - job.last_run) >= job.interval_s:
                job.last_run = now
                try:
                    job.fn()
                    job.runs += 1
                    fired.append(job.job_id)
                except Exception as exc:
                    job.errors += 1
                    logging.getLogger(__name__).warning("Scheduled callback failed", exc_info=_sanitized_trace(exc))
        return fired

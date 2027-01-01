"""Orchestration, Delegation, Work Plans, Task Board DAG, Check-backs & Scheduled Jobs tool pack."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..sse_middleware import _TRUSTED_SUPERVISED_SESSION, _TURN_WORKERS
from . import ToolRegFn
from ..runtime_modules.project_plan_tools import (
    project_board_list,
    project_board_update,
    propose_project_work_plan,
)


def _dispatch_wait(args: Mapping[str, Any]) -> dict[str, Any]:
    """Legacy registry callers can join. Chat dispatch, including nested calls, returns immediately."""
    if _TRUSTED_SUPERVISED_SESSION.get() is not None:
        return {"wait": False}
    return {"wait": bool(args.get("wait", False)), "timeout_s": float(args.get("timeout_s") or 90.0)}


def _remember_dispatch(result: dict[str, Any]) -> dict[str, Any]:
    """Record actual admitted IDs, never the model's proposed arguments."""
    workers = _TURN_WORKERS.get()
    if workers is not None:
        workers.update(result.get("agent_ids", ()))
    if workers is not None and result.get("agent_id"):
        workers.add(str(result["agent_id"]))
    return result


def _worker_status(runtime: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    """OpenMausBot's delegatedThisTurn guard, with immediate joins for settled workers."""
    agent_id = str(args["agent_id"]) if args.get("agent_id") else None
    wait = bool(agent_id and args.get("wait", False))
    if wait and agent_id in (_TURN_WORKERS.get() or ()) and not runtime.subagents.result_ready(agent_id):
        # Recheck chat and project visibility without consuming anyone's inbox.
        snapshot = runtime._delegate_status(agent_id=agent_id, wait=False, drain_inbox=False)
        if snapshot.get("ok") is False:
            return snapshot
        return {
            **snapshot,
            "wait_deferred": True,
            "message": (
                "You assigned this worker this turn. Finish your response now. "
                "Its report will arrive in this chat automatically."
            ),
        }
    return runtime._delegate_status(
        agent_id=agent_id,
        wait=wait,
        timeout_s=float(args.get("timeout_s") or 30.0),
        drain_inbox=bool(args.get("drain_inbox", True)),
    )


def register_orchestration_schedule_tools(runtime: Any, reg: ToolRegFn) -> None:
    reg(
        "delegate_task",
        "Assign one background task to a specialist or generic worker. Returns immediately with a worker ID. "
        "Handle simple requests directly. Delegate for parallel work, focused expertise or independent checks. Prefer native workers. "
        "Only assign to Tier 2/3 runners (hermes, codex, antigravity) when explicitly requested by the owner or as quota fallback. "
        "Acknowledge the handoff and let the worker finish. Use message_subagent for corrections.",
        {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Self-contained assignment with inputs and the expected result."},
                "profile_id": {"type": "string", "description": "Optional method for a temporary worker instead of role: research, planning, writing, creative, technical, review or an owner-provided custom ID. No additional access."},
                "role": {
                    "type": "string",
                    "description": "Use the exact specialist ID from the roster when named. Omit for a generic worker.",
                },
                "read_only": {"type": "boolean", "default": False},
                "max_steps": {"type": "integer", "default": 28},
                "goal_id": {"type": "string", "default": ""},
                "workspace": {
                    "type": "string",
                    "default": "",
                    "description": "Optional folder path to confine this subagent to (must be an existing project folder, not ~ or /).",
                },
                "isolate_worktree": {
                    "type": "boolean",
                    "default": False,
                    "description": "Run this subagent inside an isolated git worktree branch and attach its unified diff upon completion.",
                },
                "deliverables": {"type": "array", "items": {"type": "string"}, "description": "Required nonempty workspace-relative file paths, up to four."},
                "output_schema": {"type": "object", "description": "Optional JSON Schema for structured Worker output."},
                "tool_scope": {"type": "array", "items": {"type": "string"}, "description": "Explicit allowlist of tools the Worker may use."},
                "batch": {"type": "array", "items": {"type": "object"}, "description": "One to four concurrent briefs with distinct task fields. Shared scope limits every worker."},
            },
            "required": ["task"],
        },
        lambda args: _remember_dispatch(runtime._delegate_task(
            task=str(args["task"]),
            **({"profile_id": str(args["profile_id"])} if args.get("profile_id") else {}),
            role=str(args.get("role") or ""),
            read_only=bool(args.get("read_only", False)),
            **_dispatch_wait(args),
            max_steps=int(args.get("max_steps") or 28),
            goal_id=str(args.get("goal_id") or ""),
            **({"workspace": str(args["workspace"])} if str(args.get("workspace") or "").strip() else {}),
            isolate_worktree=bool(args.get("isolate_worktree", False)),
            deliverables=args.get("deliverables"),
            output_schema=args.get("output_schema"),
            tool_scope=args.get("tool_scope"),
            batch=args.get("batch"),
        )),
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "delegate_status",
        "Inspect live/completed subagent workers (including autonomous workers) and receive their unread inbox reports.",
        {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "drain_inbox": {"type": "boolean", "default": True},
            },
        },
        lambda args: _worker_status(runtime, args),
        read_only=True,
        source="jaeger-orchestration",
    )
    reg(
        "message_subagent",
        "Send a live mid-run steering instruction, abort command, or stateful follow-up `resume` instruction to a background subagent worker.",
        {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string", "description": "Target subagent ID from delegate_task or delegate_status."},
                "message": {"type": "string", "description": "Instruction, course correction, or follow-up prompt when resuming a finished worker."},
                "kind": {"type": "string", "enum": ["steer", "instruction", "abort", "resume"], "default": "steer"},
            },
            "required": ["agent_id"],
        },
        lambda args: runtime._message_subagent(
            agent_id=str(args["agent_id"]),
            message=str(args.get("message") or ""),
            kind=str(args.get("kind") or "steer"),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "dispatch_autonomous_work",
        "Immediately hand off a goal, Work Board card, or task to a live background specialist worker with persistent Goal Dossier (zero cooldown wait).",
        {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Concrete task description if creating/launching directly."},
                "goal_id": {"type": "string", "description": "Existing persistent goal_id to prioritize and run now."},
                "card_id": {"type": "string", "description": "Existing Work Board card_id to move in_progress and run now."},
                "priority": {"type": "integer", "default": 1},
                "role": {"type": "string", "default": "autonomous_worker"},
            },
        },
        lambda args: _remember_dispatch(runtime._dispatch_autonomous_work(
            task=str(args.get("task") or ""),
            goal_id=str(args.get("goal_id") or ""),
            card_id=str(args.get("card_id") or ""),
            priority=int(args.get("priority") or 1),
            role=str(args.get("role") or ""),
        )),
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "coordinate_bots",
        "Chief-of-Staff coordination tool: assign concrete work to one or more named specialists (coder, ops, researcher, creator, or custom) non-blocking, steer an active specialist live mid-turn, or answer a parked question. Returns immediately; results arrive automatically when finished.",
        {
            "type": "object",
            "properties": {
                "bot_ids": {"type": "array", "items": {"type": "string"}, "description": "Specialist bot_id(s) such as ['ops'], ['coder', 'researcher']."},
                "message": {"type": "string", "description": "Self-contained brief, live steering instruction, or answer."},
                "reason": {"type": "string", "description": "Short 3-8 word task title."},
                "reply": {"type": "string", "enum": ["resume", "poll", "none"], "default": "resume"},
                "consult": {"type": "boolean", "default": False, "description": "If true, read-only consultation (advise without editing)."},
                "answer_assignment_id": {"type": "string", "description": "Optional assignment_id to answer a parked needs_input question."},
                "rework": {"type": "boolean", "default": False},
            },
            "required": ["message"],
        },
        lambda args: runtime._coordinate_bots(
            bot_ids=args.get("bot_ids") or [],
            message=str(args["message"]),
            reason=str(args.get("reason") or ""),
            reply=str(args.get("reply") or "resume"),
            consult=bool(args.get("consult", False)),
            answer_assignment_id=str(args.get("answer_assignment_id") or ""),
            rework=bool(args.get("rework", False)),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "assignment_status",
        "Read-only status of active and recent specialist assignments (never blocks).",
        {
            "type": "object",
            "properties": {
                "assignment_id": {"type": "string", "description": "Optional specific assignment_id to inspect with full event trail."},
            },
        },
        lambda args: runtime._assignment_status(assignment_id=str(args.get("assignment_id") or "")),
        read_only=True,
        source="jaeger-orchestration",
    )
    reg(
        "propose_work_plan",
        "Save a source-linked proposal in Assignments & autonomy for review. Requested work may auto-run under Owner Autonomy unless review_only is true. "
        "Every step must have a brief and artifact. Optional checks compare JSON fields to known acceptance values.",
        {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["requested", "inferred"]},
            "review_only": {"type": "boolean", "description": "Save without auto-approval or queueing."},
            "title": {"type": "string"}, "reason": {"type": "string"}, "project_id": {"type": "string"}, "owner": {"type": "string"}, "plan_key": {"type": "string"},
            "items": {"type": "array", "minItems": 1, "maxItems": 15, "items": {
                "type": "object", "properties": {
                    "key": {"type": "string"}, "title": {"type": "string"}, "brief": {"type": "string"},
                    "needs": {"type": "array", "items": {"type": "string"}},
                    "for_bot": {"type": "string"}, "priority": {"type": "integer"},
                    "completion": {"type": "object", "properties": {
                        "artifacts": {"type": "array", "items": {"type": "string"}},
                        "checks": {"type": "array", "items": {"type": "object", "properties": {
                            "path": {"type": "string"}, "pointer": {"type": "string"}, "equals": {},
                        }, "required": ["path", "pointer", "equals"]}},
                    }, "required": ["artifacts"]},
                }, "required": ["key", "title", "brief", "completion"],
            }},
        }, "required": ["kind", "title", "reason", "items"]},
        lambda args: propose_project_work_plan(runtime, args),
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "task_board_add",
        "Split a multi-step goal into 1..15 concrete Task Board items with optional `needs` DAG dependencies and `for_bot` specialist routing. Immediately wakes the event-driven dispatcher.",
        {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string", "description": "Optional short key so later items in this batch can list it in `needs`."},
                            "title": {"type": "string"},
                            "brief": {"type": "string"},
                            "needs": {"type": "array", "items": {"type": "string"}},
                            "for_bot": {"type": "string", "description": "Optional specialist bot_id (coder, ops, researcher, creator)."},
                            "priority": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                            "goal_id": {"type": "string"},
                            "completion": {
                                "type": "object",
                                "properties": {
                                    "artifacts": {"type": "array", "items": {"type": "string"}},
                                    "checks": {"type": "array", "items": {"type": "object", "properties": {
                                        "path": {"type": "string"}, "pointer": {"type": "string"}, "equals": {},
                                    }, "required": ["path", "pointer", "equals"]}},
                                },
                                "required": ["artifacts"],
                            },
                        },
                        "required": ["title"],
                    },
                }
            },
            "required": ["items"],
        },
        lambda args: runtime._task_board_add(items=list(args.get("items") or [])),
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "task_board_list",
        "List open and recent DAG Task Board items with plain-English status (Up next, Working, Check back, Needs you, Done, Stopped).",
        {
            "type": "object",
            "properties": {
                "state": {"type": "string", "description": "Optional filter: waiting, ready, working, needs_person, done, failed, cancelled."},
                "project_id": {"type": "string", "description": "Optional project_id to include multi-step project plan summary and scoped continuation audit."},
            },
        },
        lambda args: project_board_list(runtime, state=str(args.get("state") or ""), project_id=str(args.get("project_id") or "")),
        read_only=True,
        source="jaeger-orchestration",
    )
    reg(
        "task_board_update",
        "Update an active Task Board item: `done` (request result verification at turn end), `later` (check back in N minutes while freeing the worker), `ask` (park on owner question), `failed`, `release`, or `cancel`.",
        {
            "type": "object",
            "properties": {
                "item_id": {"type": "string"},
                "move": {"type": "string", "enum": ["done", "failed", "ask", "later", "release", "cancel", "reopen", "verify_step", "resume_project", "plan_run", "plan_pause", "plan_resume", "plan_cancel", "plan_dismiss"]},
                "text": {"type": "string", "description": "Verified result, question for owner, check-back note, or failure reason."},
                "minutes": {"type": "number", "description": "For move='later': minutes until automatic wake (0.5 to 1440)."},
                "project_id": {"type": "string", "description": "Required for project plan moves (verify_step, resume_project, plan_*)."},
                "plan_id": {"type": "string", "description": "Required for plan_run, plan_pause, plan_resume, plan_cancel, plan_dismiss."},
            },
            "required": ["move"],
        },
        lambda args: project_board_update(
            runtime,
            item_id=str(args.get("item_id") or ""),
            move=str(args["move"]),
            text=str(args.get("text") or ""),
            minutes=float(args["minutes"]) if args.get("minutes") is not None else None,
            project_id=str(args.get("project_id") or ""),
            plan_id=str(args.get("plan_id") or ""),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )

    def _schedule_check_back_tool(args: Mapping[str, Any]) -> dict[str, Any]:
        try:
            from jaeger_tools.registry import current_tool_session

            raw_sid = str(args.get("session_id") or "").strip()
            active_sid = raw_sid or str(current_tool_session() or "").strip()
            dispatch_sid = str(getattr(getattr(runtime, "store", None), "dispatch_id", "") or "sess_jaeger_chat")
            if not active_sid or active_sid in ("default", "sess_jaeger_chat") or active_sid.startswith(("sess_subagent_", "sub_")):
                active_sid = dispatch_sid
            cb = runtime.check_backs.schedule(
                when=str(args["when"]),
                note=str(args["note"]),
                session_id=active_sid,
                if_condition=str(args.get("if_condition") or ""),
                goal_id=str(args.get("goal_id") or ""),
                dedupe_key=str(args.get("dedupe_key") or ""),
                assignee=str(args.get("assignee") or ""),
                made_progress=bool(args.get("made_progress", False)),
            )
            return {
                "ok": True,
                "check_back": cb.to_dict(),
                "yield_turn": True,
                "next_step": (
                    "Check-back scheduled. Stop calling polling tools now, briefly report what is running "
                    "and when you will follow up, and return control to the user."
                ),
            }
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    reg(
        "check_back",
        "Schedule a lightweight one-shot delayed check-back (e.g. 'in 10 minutes', 'in 2 hours', 'tomorrow 9am') for long renders, builds, or replies without spinning an LLM loop. Always pass goal_id/dedupe_key when polling a goal or job, and pass assignee to pin the right specialist.",
        {
            "type": "object",
            "properties": {
                "when": {"type": "string", "description": "Natural time like 'in 10 minutes', 'in 2 hours', 'tomorrow 9am', or ISO timestamp."},
                "note": {"type": "string", "description": "Exact thing/job/command to check when due."},
                "if_condition": {"type": "string", "description": "Optional condition."},
                "goal_id": {"type": "string", "description": "Optional parent goal_id so pausing/completing the goal auto-cancels this check-back."},
                "dedupe_key": {"type": "string", "description": "Optional stable target key (e.g. 'comfyui:8188:smoke') to collapse repeated polls."},
                "assignee": {"type": "string", "description": "Optional specialist agent_id (e.g. 'systems_principal', 'reliability_auditor') to handle this check-back instead of keyword guessing."},
                "made_progress": {"type": "boolean", "default": False, "description": "Set true ONLY when this cycle produced verified progress (new commit, passing test, or resolved blocker) to reset the no-progress stall cap."},
            },
            "required": ["when", "note"],
        },
        _schedule_check_back_tool,
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "list_check_backs",
        "List pending scheduled check-backs.",
        {"type": "object", "properties": {}},
        lambda _args: {"ok": True, "check_backs": [c.to_dict() for c in runtime.check_backs.list_items(status="pending")]},
        read_only=True,
        source="jaeger-orchestration",
    )
    reg(
        "cancel_check_back",
        "Cancel a pending check-back by check_id.",
        {"type": "object", "properties": {"check_id": {"type": "string"}}, "required": ["check_id"]},
        lambda args: {"ok": runtime.check_backs.cancel(str(args["check_id"])), "check_id": str(args["check_id"])},
        read_only=False,
        source="jaeger-orchestration",
    )
    def _list_workers_payload(_args: Mapping[str, Any]) -> dict[str, Any]:
        from ..agent_registry import sort_workers_by_priority, worker_priority_tier

        ordered = sort_workers_by_priority(runtime.bot_roster.list_bots())
        workers = []
        for b in ordered:
            tier, label = worker_priority_tier(b)
            workers.append({
                **b.to_dict(),
                "priority_tier": tier,
                "tier_label": label,
                "busy": not runtime._is_specialist_free(b.bot_id),
            })
        return {
            "ok": True,
            "priority_policy": "Tier 1 native agents first (built-in/custom on configured providers); Tier 2/3 runners only for explicit request or provider-quota fallback.",
            "workers": workers,
        }

    reg(
        "list_workers",
        "List all specialist agents and runners ordered by delegation priority (Tier 1 native agents first, Tier 2-3 runners as overflow/fallback) with live busy/free status.",
        {"type": "object", "properties": {}},
        _list_workers_payload,
        read_only=True,
        source="jaeger-orchestration",
    )
    reg(
        "create_worker",
        "Add or update a named specialist subagent on Jaeger's roster (e.g. local_qwen4, codex, gemini) with optional model_override or ACP backend.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Human display name (e.g. 'Local Qwen4')."},
                "specialty": {"type": "string", "description": "Short 1-line specialty description."},
                "instructions": {"type": "string", "description": "Focused role instructions."},
                "bot_id": {"type": "string", "description": "Optional slug id."},
                "model_override": {"type": "string", "description": "Optional pinned model ID (e.g. 'omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp' or 'ollama:qwen3.5:9b')."},
                "backend": {"type": "string", "enum": ["jaeger_loop", "acp"], "description": "Execution backend ('jaeger_loop' or external 'acp')."},
                "acp_agent": {"type": "string", "description": "ACP CLI agent id when backend='acp' (e.g. 'gemini' or 'codex')."},
                "use_worktree": {"type": "boolean", "description": "Whether ACP runs in an isolated git worktree."},
            },
            "required": ["name", "specialty"],
        },
        lambda args: {
            "ok": True,
            "worker": runtime.bot_roster.upsert(
                bot_id=str(args.get("bot_id") or ""),
                name=str(args["name"]),
                specialty=str(args["specialty"]),
                instructions=str(args.get("instructions") or ""),
                model_override=str(args.get("model_override") or "") if "model_override" in args else None,
                backend=args.get("backend") if "backend" in args else None,
                acp_agent=args.get("acp_agent") if "acp_agent" in args else None,
                use_worktree=args.get("use_worktree") if "use_worktree" in args else None,
            ).to_dict(),
        },
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "propose_scheduled_job",
        "Schedule a one-shot (delay_seconds or due_at), repeating interval_s, or 5-field cron_expr background job. Activates immediately in full_access mode; creates owner approval in sandboxed modes.",
        {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Instruction to execute when the job fires"},
                "delay_seconds": {"type": "number", "description": "Run once after N seconds from now (e.g. 5, 60)"},
                "due_at": {"type": "number", "description": "Optional explicit Unix epoch timestamp"},
                "interval_s": {"type": "number", "description": "Optional repeat interval in seconds"},
                "completion": {
                    "type": "object",
                    "properties": {
                        "artifacts": {"type": "array", "items": {"type": "string"}},
                        "checks": {"type": "array", "items": {"type": "object", "properties": {
                            "path": {"type": "string"}, "pointer": {"type": "string"}, "equals": {},
                        }, "required": ["path", "pointer", "equals"]}},
                    },
                    "required": ["artifacts"],
                    "description": "Expected workspace-relative files and optional JSON pointer checks when the task promises a deliverable.",
                },
                "missed_runs": {"type": "object", "properties": {
                    "mode": {"type": "string", "enum": ["run_once", "skip", "catch_up"]},
                    "grace_seconds": {"type": "number"}, "max_runs": {"type": "integer"},
                }, "required": ["mode"], "description": "Optional behavior for overdue fires. Bounded catch-up requires cron."},
                "cron_expr": {"type": "string", "description": "Optional 5-field cron expression (e.g. '*/15 * * * *' or '0 9 * * 1')"},
                "script": {
                    "type": "object",
                    "properties": {
                        "argv": {"type": "array", "items": {"type": "string"}, "description": "Command argv list (no shell=True) run with 0 LLM tokens"},
                        "wake_on": {"type": "string", "enum": ["always", "nonzero", "changed", "nonempty"], "default": "nonzero"},
                        "timeout_s": {"type": "number", "default": 15},
                        "escalate_prompt": {"type": "string", "description": "Optional LLM follow-up task if triggered; omit for 0-token verbatim report"},
                    },
                    "required": ["argv"],
                    "description": "Optional zero-token script-only check executed without burning LLM tokens until wake_on triggers.",
                },
            },
            "required": ["prompt"],
        },
        lambda args: runtime._propose_scheduled_job(
            prompt=args["prompt"],
            due_at=args.get("due_at"),
            delay_seconds=args.get("delay_seconds"),
            interval_s=args.get("interval_s"),
            cron_expr=args.get("cron_expr"),
            completion=args.get("completion"),
            missed_runs=args.get("missed_runs"),
            script=args.get("script"),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    reg(
        "list_scheduled_jobs",
        "List scheduled jobs for this session. Read-only.",
        {
            "type": "object",
            "properties": {"status": {"type": "string"}},
        },
        lambda args: runtime._list_scheduled_jobs(status=args.get("status")),
        read_only=True,
        source="jaeger-gateway",
    )
    reg(
        "manage_scheduled_job",
        "Cancel a pending job or pause/resume/cancel a recurring job series.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["cancel_job", "pause_series", "resume_series", "cancel_series"]},
                "job_id": {"type": "string"},
                "series_id": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: runtime._manage_scheduled_job(
            action=str(args["action"]),
            job_id=args.get("job_id"),
            series_id=args.get("series_id"),
        ),
        read_only=False,
        source="jaeger-gateway",
    )

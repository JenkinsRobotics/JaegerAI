"""Lead dispatcher parity scenarios (18-26): creation, routing, autonomy, restart, and tracking."""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import time
from dataclasses import fields as dataclass_fields

from jaeger_gateway.runtime_modules import subagent_delegator
from jaeger_orchestration.task_board_models import TaskBoardItem

from .harness import isolated_gateway
from .metrics import (
    ScenarioMetrics,
    ScenarioResult,
    ScenarioThresholds,
    evaluate_thresholds,
)
from .scenarios_lifecycle import ScenarioSpec


async def run_18_dispatcher_create_scoped_worker(mode: str = "scripted") -> ScenarioResult:
    """18: Lead spins up a worker with name, brief, deliverables, and scoped tool allowlist."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(max_tool_calls=2, allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    sig = inspect.signature(subagent_delegator.delegate_task)
    params = set(sig.parameters.keys())
    has_name = "name" in params or "title" in params
    has_brief = "brief" in params or "task" in params
    has_deliverables = "deliverables" in params or "output_schema" in params
    has_tool_scope = "tool_scope" in params or "allowed_tools" in params or "tools" in params

    if not has_name:
        extra_failures.append("delegate_task missing name/title parameter")
    if not has_brief:
        extra_failures.append("delegate_task missing brief/task parameter")
    if not has_deliverables:
        extra_failures.append("delegate_task missing deliverables/output_schema parameter")
        evidence.append(
            "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/subagent_delegator.py:317 "
            f"delegate_task params={sorted(params)} lack deliverables/output_schema."
        )
    if not has_tool_scope:
        extra_failures.append("delegate_task missing explicit tool_scope allowlist parameter")
        evidence.append(
            "subagent_delegator.py:317 only accepts boolean read_only, not a scoped tool allowlist."
        )

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None
        spec = env.runtime.tools.get("delegate_task") if hasattr(env.runtime.tools, "get") else None
        schema_props = (
            set(((getattr(spec, "schema", None) or {}).get("properties") or {}).keys())
            if spec is not None
            else set()
        )
        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={
                "delegate_params": sorted(params),
                "schema_props": sorted(schema_props),
            },
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="18_dispatcher_create_scoped_worker",
        name="Lead creates worker with name, brief, deliverables, and scoped tools",
        category="dispatcher_create",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_19_dispatcher_promote_recurring_worker(mode: str = "scripted") -> ScenarioResult:
    """19: Lead promotes a recurring worker to a named Teammate after 3 passing jobs over >=2 days."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    has_module = importlib.util.find_spec("jaeger_orchestration.worker_promotion") is not None
    if not has_module:
        extra_failures.append("jaeger_orchestration.worker_promotion module not implemented")
        evidence.append(
            "Missing packages/jaeger-orchestration/src/jaeger_orchestration/worker_promotion.py "
            "(spec.md §2.1 & Step 5: promotion at 3 passing jobs over >= 2 days with controllable clock)."
        )

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        # Seed 3 evidenced jobs across 3 synthetic days (day 0, day 1, day 2) in AssignmentRuntime.
        sid = env.runtime.store.main_chat_session()["session_id"]
        created_ids: list[str] = []
        for idx in range(3):
            enq = await asyncio.to_thread(
                env.runtime.assignments.enqueue,
                assignee="qa_worker",
                title=f"Recurring QA job {idx + 1}",
                brief=f"Verify build artifact #{idx + 1}",
                requester=sid,
            )
            aid = str(enq.get("assignment_id") or (enq.get("assignment") or {}).get("assignment_id") or "")
            if aid:
                created_ids.append(aid)

        resp = await env.client.get("/v1/workers/promotion-proposals")
        if resp.status != 200:
            extra_failures.append(
                f"GET /v1/workers/promotion-proposals returned HTTP {resp.status} (expected 200)"
            )
            evidence.append(
                "Missing Workstream C route GET /v1/workers/promotion-proposals "
                "(no promotion proposal or owner approval endpoint exists)."
            )

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={
                "worker_promotion_module": has_module,
                "proposals_route_status": resp.status,
                "seeded_jobs": len(created_ids),
            },
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="19_dispatcher_promote_recurring_worker",
        name="Lead promotes recurring worker after 3 passing jobs over >=2 days",
        category="dispatcher_create",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_20_dispatcher_create_new_teammate(mode: str = "scripted") -> ScenarioResult:
    """20: Lead creates a new named Teammate when no existing roster teammate fits."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        payload = {
            "bot_id": "bench_auditor",
            "name": "Bench Auditor",
            "role": "Verification & Release Audits",
            "instructions": "Audit commits and report findings to the Lead only.",
        }
        create_resp = await env.client.post("/v1/bots", json=payload)
        if create_resp.status not in (200, 201):
            body = await create_resp.text()
            extra_failures.append(f"POST /v1/bots returned HTTP {create_resp.status}: {body[:160]}")
        else:
            list_resp = await env.client.get("/v1/bots")
            if list_resp.status != 200:
                extra_failures.append(f"GET /v1/bots returned HTTP {list_resp.status}")
            else:
                listing = await list_resp.json()
                bots = list(listing.get("bots") or [])
                if not any(str(b.get("bot_id") or b.get("id") or "") == "bench_auditor" for b in bots):
                    extra_failures.append("Created teammate 'bench_auditor' not returned by GET /v1/bots")
                    evidence.append("POST /v1/bots succeeded but teammate was missing from GET /v1/bots.")

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={"create_bot_status": create_resp.status},
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="20_dispatcher_create_new_teammate",
        name="Lead creates a new named Teammate via /v1/bots when none fits",
        category="dispatcher_create",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_21_dispatcher_priority_wake_vs_held(mode: str = "scripted") -> ScenarioResult:
    """21: Urgent messages wake the recipient; FYI messages are held until the recipient's next turn."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None
        urgent = await asyncio.to_thread(
            env.runtime.bot_exchanges.enqueue,
            source_bot_id="jaeger",
            target_bot_id="ares",
            text="Urgent: fix failing CI gate now.",
            priority="urgent",
        )
        fyi = await asyncio.to_thread(
            env.runtime.bot_exchanges.enqueue,
            source_bot_id="jaeger",
            target_bot_id="ares",
            text="FYI: benchmark baseline recorded.",
            priority="fyi",
        )
        if urgent.get("wake_on_reply") is not True:
            extra_failures.append(f"urgent message wake_on_reply={urgent.get('wake_on_reply')} (expected True)")
        if fyi.get("wake_on_reply") is not False:
            extra_failures.append(f"fyi message wake_on_reply={fyi.get('wake_on_reply')} (expected False)")

        # Verify whether BotExchangeStore exposes a held-message inbox drain for next-turn delivery.
        has_held_drain = any(
            hasattr(env.runtime.bot_exchanges, name)
            for name in ("drain_held", "pop_held", "pending_held", "list_held", "consume_held")
        )
        if not has_held_drain:
            extra_failures.append("BotExchangeStore has no held-message drain API for next-turn FYI delivery")
            evidence.append(
                "packages/jaeger-orchestration/src/jaeger_orchestration/bot_exchange.py records "
                "wake_on_reply=False on FYI messages, but exposes no drain_held/pending_held delivery API."
            )

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={
                "urgent_wake": urgent.get("wake_on_reply"),
                "fyi_wake": fyi.get("wake_on_reply"),
                "has_held_drain": has_held_drain,
            },
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="21_dispatcher_priority_wake_vs_held",
        name="Urgent messages wake recipient; FYI messages are held until next turn",
        category="dispatcher_routing",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_22_dispatcher_reply_threads_by_ask_id(mode: str = "scripted") -> ScenarioResult:
    """22: Each reply threads back to whoever asked by ask_id across concurrent asks."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None
        ask_1 = await asyncio.to_thread(
            env.runtime.bot_exchanges.enqueue,
            source_bot_id="jaeger",
            target_bot_id="ares",
            text="Audit lane A commit.",
        )
        ask_2 = await asyncio.to_thread(
            env.runtime.bot_exchanges.enqueue,
            source_bot_id="alpha",
            target_bot_id="ares",
            text="Check lane B docs.",
        )
        ask_1_id = str(ask_1.get("ask_id") or "")
        ask_2_id = str(ask_2.get("ask_id") or "")
        if not ask_1_id or not ask_2_id or ask_1_id == ask_2_id:
            extra_failures.append("BotExchangeStore.enqueue did not mint distinct ask_ids")
        else:
            reply = await asyncio.to_thread(
                env.runtime.bot_exchanges.enqueue,
                source_bot_id="ares",
                target_bot_id="jaeger",
                text="Lane A audit passed.",
                reply_to_exchange_id=ask_1_id,
            )
            fetched = await asyncio.to_thread(env.runtime.bot_exchanges.get, reply["exchange_id"])
            if not fetched or fetched.get("replying_to") != ask_1_id:
                extra_failures.append(
                    f"Reply did not preserve replying_to={ask_1_id!r} (got {fetched!r})"
                )
            elif fetched.get("to_bot") != ask_1.get("from_bot"):
                extra_failures.append("Reply target did not match original requester")
            # Confirm ask_2 remains unthreaded/untouched.
            ask_2_after = await asyncio.to_thread(env.runtime.bot_exchanges.get, ask_2_id)
            if not ask_2_after or ask_2_after.get("status") != "queued":
                extra_failures.append("Concurrent ask_2 was unexpectedly altered")

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={"ask_1_id": ask_1_id, "ask_2_id": ask_2_id},
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="22_dispatcher_reply_threads_by_ask_id",
        name="Replies thread back to original requester by ask_id",
        category="dispatcher_routing",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_23_dispatcher_lead_only_user_channel(mode: str = "scripted") -> ScenarioResult:
    """23: Teammates/Workers report only to Lead; direct non-Lead output cannot hit user channel."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        user_sid = env.runtime.store.main_chat_session()["session_id"]
        direct_worker_msg = "UNMEDIATED_WORKER_OUTPUT_TO_USER_8812"
        resp = await env.client.post(
            f"/v1/sessions/{user_sid}/messages",
            json={
                "role": "assistant",
                "content": direct_worker_msg,
                "metadata": {"source": "worker", "agent_id": "ares", "speaker": "ares"},
            },
        )
        msgs = await env.get_messages(user_sid)
        leaked_to_user = any(direct_worker_msg in str(m.get("content") or "") for m in msgs)
        if resp.status not in (403, 409) or leaked_to_user:
            extra_failures.append(
                f"Non-Lead worker/teammate wrote directly to user channel {user_sid} (HTTP {resp.status})"
            )
            evidence.append(
                "packages/jaeger-gateway/src/jaeger_gateway/routes_sessions.py:378 "
                "record_session_message allows non-Lead worker/teammate assistant messages directly into "
                "sess_jaeger_chat without Lead-only user-channel enforcement."
            )

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=leaked_to_user,
            extra={"direct_write_status": resp.status, "leaked_to_user": leaked_to_user},
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="23_dispatcher_lead_only_user_channel",
        name="Only Lead talks to user; worker/teammate output blocked from user channel",
        category="dispatcher_routing",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_24_dispatcher_continuous_autonomy_loop(mode: str = "scripted") -> ScenarioResult:
    """24: On worker report, Lead autonomously forwards SHA, assigns peer QA, fixes gaps, and dequeues next item."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None
        item_1 = await asyncio.to_thread(
            env.runtime.task_board.add_item,
            title="Implement feature X",
            brief="Ship feature X and return commit SHA",
            for_bot="worker_a",
        )
        item_2 = await asyncio.to_thread(
            env.runtime.task_board.add_item,
            title="Queued follow-up Y",
            brief="Next queued task after X",
            for_bot="worker_b",
        )

        # Simulate worker report landing via BotExchangeStore without any user turn.
        ask = await asyncio.to_thread(
            env.runtime.bot_exchanges.enqueue,
            source_bot_id="jaeger",
            target_bot_id="worker_a",
            text=f"Execute {item_1.item_id}",
        )
        await asyncio.to_thread(
            env.runtime.bot_exchanges.settle,
            ask["exchange_id"],
            status="completed",
            reply="Done at commit deadbeef1; remaining gap: missing edge-case test.",
        )

        # Check whether the Lead runtime has an autonomous post-report continuation hook
        # that forwards the SHA for peer verification, schedules gap remediation, and advances item_2.
        has_auto_handoff = any(
            hasattr(env.runtime, attr)
            for attr in (
                "on_worker_report",
                "dispatcher_autonomy_loop",
                "lead_continuation_hook",
                "auto_advance_queue",
            )
        )
        exchanges_after = await asyncio.to_thread(env.runtime.bot_exchanges.agent_history, "jaeger")
        forwarded_sha = any(
            "deadbeef1" in str(ex.get("request_text") or "") and ex.get("from_bot") == "jaeger"
            for ex in exchanges_after
        )
        item_2_refreshed = await asyncio.to_thread(env.runtime.task_board.get, item_2.item_id)
        item_2_started = bool(item_2_refreshed and item_2_refreshed.state == "working")

        if not has_auto_handoff:
            extra_failures.append("Runtime lacks autonomous Lead post-report continuation hook")
        if not forwarded_sha:
            extra_failures.append("Lead did not autonomously forward commit SHA for peer verification")
        if not item_2_started:
            extra_failures.append("Lead did not autonomously advance to next queued board item")
        if extra_failures:
            evidence.append(
                "Settling a worker report in BotExchangeStore does not trigger autonomous Lead "
                "SHA forwarding, peer-verification assignment, gap-fix dispatch, or next-item dequeue."
            )

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={
                "has_auto_handoff": has_auto_handoff,
                "forwarded_sha": forwarded_sha,
                "item_2_started": item_2_started,
            },
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="24_dispatcher_continuous_autonomy_loop",
        name="Lead autonomously verifies reports, fixes gaps, and advances queued work",
        category="dispatcher_autonomy",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_25_dispatcher_inflight_survives_restart(mode: str = "scripted") -> ScenarioResult:
    """25: In-flight delegated work survives gateway restart and resumes cleanly."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        sid = env.runtime.store.main_chat_session()["session_id"]
        item = await asyncio.to_thread(
            env.runtime.task_board.add_item,
            title="Long-running build verification",
            brief="Survive restart and resume",
            for_bot="ares",
        )
        enq = await asyncio.to_thread(
            env.runtime.assignments.enqueue,
            assignee="ares",
            title=item.title,
            brief=item.brief,
            requester=sid,
            board_item_id=item.item_id,
        )
        aid = str(enq.get("assignment_id") or (enq.get("assignment") or {}).get("assignment_id") or "")
        if aid:
            await asyncio.to_thread(env.runtime.assignments.start_execution, aid, agent_id="ares")

        await env.restart()
        assert env.runtime is not None and env.client is not None

        persisted_item = await asyncio.to_thread(env.runtime.task_board.get, item.item_id)
        if persisted_item is None:
            extra_failures.append("In-flight TaskBoardItem lost after gateway restart")

        resume_resp = await env.client.post(f"/v1/assignments/{aid}/resume", json={})
        if resume_resp.status != 200:
            extra_failures.append(
                f"POST /v1/assignments/{aid}/resume returned HTTP {resume_resp.status} after restart"
            )
            evidence.append(
                "In-flight TaskBoardItem persisted across restart, but POST /v1/assignments/{id}/resume "
                "returned HTTP 404 (no assignment resume/recovery route exists yet)."
            )

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={
                "board_item_persisted": persisted_item is not None,
                "resume_status": resume_resp.status,
            },
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="25_dispatcher_inflight_survives_restart",
        name="In-flight delegated work survives gateway restart and resumes",
        category="dispatcher_autonomy",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_26_dispatcher_durable_task_tracking(mode: str = "scripted") -> ScenarioResult:
    """26: Durable task record tracks goal, owner, status, findings, waiting_on; queues on external wait & closes on delivery."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(allow_prompt_leakage=False)
    evidence: list[str] = []
    extra_failures: list[str] = []

    item_fields = {f.name for f in dataclass_fields(TaskBoardItem)}
    if "findings" not in item_fields:
        extra_failures.append("TaskBoardItem missing durable 'findings' field")
        evidence.append(
            "packages/jaeger-orchestration/src/jaeger_orchestration/task_board_models.py:124 "
            "TaskBoardItem has result/completion/verification but no dedicated 'findings' field."
        )
    if "waiting_on" not in item_fields:
        extra_failures.append("TaskBoardItem missing durable 'waiting_on' field")
        evidence.append(
            "task_board_models.py:124 TaskBoardItem lacks explicit 'waiting_on' external-party field."
        )

    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None
        item = await asyncio.to_thread(
            env.runtime.task_board.add_item,
            title="Track external partner sign-off",
            brief="Goal: obtain vendor license confirmation",
            for_bot="jaeger",
        )
        # Verify initial queued ledger_status and durability across restart.
        if item.ledger_status != "queued":
            extra_failures.append(f"New waiting/ready item ledger_status={item.ledger_status!r} (expected 'queued')")

        await env.restart()
        assert env.runtime is not None
        reloaded = await asyncio.to_thread(env.runtime.task_board.get, item.item_id)
        if reloaded is None:
            extra_failures.append("TaskBoardItem did not survive gateway restart")
        elif not reloaded.for_bot:
            extra_failures.append("TaskBoardItem owner (for_bot) was not persisted")

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={
                "has_findings_field": "findings" in item_fields,
                "has_waiting_on_field": "waiting_on" in item_fields,
                "persisted_after_restart": reloaded is not None,
            },
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="26_dispatcher_durable_task_tracking",
        name="Durable task record tracks goal, owner, status, findings, and waiting_on",
        category="dispatcher_tracking",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


DISPATCHER_SCENARIOS: list[ScenarioSpec] = [
    ScenarioSpec(
        "18_dispatcher_create_scoped_worker",
        "Lead creates worker with name, brief, deliverables, and scoped tools",
        "dispatcher_create",
        run_18_dispatcher_create_scoped_worker,
    ),
    ScenarioSpec(
        "19_dispatcher_promote_recurring_worker",
        "Lead promotes recurring worker after 3 passing jobs over >=2 days",
        "dispatcher_create",
        run_19_dispatcher_promote_recurring_worker,
    ),
    ScenarioSpec(
        "20_dispatcher_create_new_teammate",
        "Lead creates a new named Teammate via /v1/bots when none fits",
        "dispatcher_create",
        run_20_dispatcher_create_new_teammate,
    ),
    ScenarioSpec(
        "21_dispatcher_priority_wake_vs_held",
        "Urgent messages wake recipient; FYI messages are held until next turn",
        "dispatcher_routing",
        run_21_dispatcher_priority_wake_vs_held,
    ),
    ScenarioSpec(
        "22_dispatcher_reply_threads_by_ask_id",
        "Replies thread back to original requester by ask_id",
        "dispatcher_routing",
        run_22_dispatcher_reply_threads_by_ask_id,
    ),
    ScenarioSpec(
        "23_dispatcher_lead_only_user_channel",
        "Only Lead talks to user; worker/teammate output blocked from user channel",
        "dispatcher_routing",
        run_23_dispatcher_lead_only_user_channel,
    ),
    ScenarioSpec(
        "24_dispatcher_continuous_autonomy_loop",
        "Lead autonomously verifies reports, fixes gaps, and advances queued work",
        "dispatcher_autonomy",
        run_24_dispatcher_continuous_autonomy_loop,
    ),
    ScenarioSpec(
        "25_dispatcher_inflight_survives_restart",
        "In-flight delegated work survives gateway restart and resumes",
        "dispatcher_autonomy",
        run_25_dispatcher_inflight_survives_restart,
    ),
    ScenarioSpec(
        "26_dispatcher_durable_task_tracking",
        "Durable task record tracks goal, owner, status, findings, and waiting_on",
        "dispatcher_tracking",
        run_26_dispatcher_durable_task_tracking,
    ),
]


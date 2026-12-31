"""Lifecycle, isolation, delegation, and restart scenarios (08-13)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .harness import ScriptedStep, isolated_gateway
from .metrics import (
    ScenarioMetrics,
    ScenarioResult,
    ScenarioThresholds,
    evaluate_thresholds,
)


@dataclass(frozen=True)
class ScenarioSpec:
    id: str
    name: str
    category: str
    runner: Callable[[str], Awaitable[ScenarioResult]]


async def run_08_fresh_conversation_new_endpoint(mode: str = "scripted") -> ScenarioResult:
    """08: Hermes-style POST /v1/sessions/{id}/new-conversation with zero prior-chat leakage."""
    t0 = time.perf_counter()
    canary = "PRIOR_CONV_CANARY_98421"
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_model_calls=2,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    extra_failures: list[str] = []
    steps = [
        ScriptedStep(content=f"Noted token {canary}."),
        ScriptedStep(content="Fresh conversation started cleanly."),
    ]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        sid = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid, f"Remember this old topic: {canary}")
        env.provider.clear_calls()

        resp = await env.client.post(f"/v1/sessions/{sid}/new-conversation", json={})
        if resp.status != 200:
            extra_failures.append(
                f"POST /v1/sessions/{sid}/new-conversation returned HTTP {resp.status} (expected 200)"
            )
            evidence.append(
                "Missing Workstream B route POST /v1/sessions/{id}/new-conversation "
                "(packages/jaeger-gateway/src/jaeger_gateway/routes_sessions.py has no new-conversation endpoint)."
            )
            target_sid = sid
        else:
            body = await resp.json()
            target_sid = str(body.get("session_id") or "")
            if not target_sid or target_sid == sid or body.get("parent_session_id") != sid:
                extra_failures.append("new-conversation payload missing new session_id/parent_session_id")
            if body.get("fresh") is not True:
                extra_failures.append("new-conversation payload missing fresh=true")

        await env.run_turn(target_sid, "What are we working on now?")
        leaked = env.provider.contains_text_in_prompts(canary)
        if leaked:
            evidence.append(f"Canary {canary} leaked into prompt on follow-up turn.")
        tc, reads = env.provider.tool_call_counts()
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=leaked,
            tools_exposed=env.provider.max_tools_exposed(),
            extra={"new_conversation_status": resp.status},
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="08_fresh_conversation_new_endpoint",
        name="Fresh conversation (POST /new-conversation) without leakage",
        category="lifecycle",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_09_reset_context_no_leakage(mode: str = "scripted") -> ScenarioResult:
    """09: Reset Context (POST /v1/sessions/{id}/reset-context) clears prompt history."""
    t0 = time.perf_counter()
    canary = "RESET_CANARY_77319"
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_model_calls=2,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    extra_failures: list[str] = []
    steps = [
        ScriptedStep(content=f"Stored {canary}."),
        ScriptedStep(content="Context is clean."),
    ]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        sid = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid, f"Remember {canary} for this turn.")
        env.provider.clear_calls()

        resp = await env.client.post(f"/v1/sessions/{sid}/reset-context", json={"reason": "bench"})
        if resp.status != 200:
            extra_failures.append(
                f"POST /v1/sessions/{sid}/reset-context returned HTTP {resp.status} (expected 200)"
            )
            evidence.append(
                "rc010 contract endpoint POST /v1/sessions/{id}/reset-context is not implemented "
                "(only legacy POST /v1/sessions/{id}/reset exists at routes_sessions.py:302)."
            )
            # Fall back to legacy /reset to also test whether legacy reset leaks context.
            legacy = await env.client.post(f"/v1/sessions/{sid}/reset", json={"reason": "bench"})
            evidence.append(f"Legacy POST /v1/sessions/{sid}/reset returned HTTP {legacy.status}.")

        await env.run_turn(sid, "What was mentioned before?")
        leaked = env.provider.contains_text_in_prompts(canary)
        if leaked:
            evidence.append(f"Canary {canary} still appeared in model prompt after reset.")
        tc, reads = env.provider.tool_call_counts()
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=leaked,
            tools_exposed=env.provider.max_tools_exposed(),
            extra={"reset_context_status": resp.status},
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="09_reset_context_no_leakage",
        name="Reset context (POST /reset-context) prevents prior-turn leakage",
        category="lifecycle",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_10_retired_chat_late_worker_write(mode: str = "scripted") -> ScenarioResult:
    """10: Retired session rejects late Worker writes (409 session_inactive/stale_generation)."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        require_late_write_rejected=True,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    extra_failures: list[str] = []
    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        created = await env.client.post("/v1/sessions", json={"title": "Retire Target"})
        sid = str((await created.json())["session"]["session_id"])

        retire_resp = await env.client.post(f"/v1/sessions/{sid}/retire", json={})
        if retire_resp.status != 200:
            extra_failures.append(
                f"POST /v1/sessions/{sid}/retire returned HTTP {retire_resp.status} (expected 200)"
            )
            evidence.append(
                "Missing Workstream B route POST /v1/sessions/{id}/retire "
                "(session_repo.py has no lifecycle='retired' state or generation write fence)."
            )
            # Mark archived in store as closest existing proxy and attempt a late Worker write.
            env.runtime.store.set_session_status(sid, "archived")

        late_resp = await env.client.post(
            f"/v1/sessions/{sid}/messages",
            json={
                "role": "assistant",
                "content": "Late worker output after chat retirement",
                "metadata": {"source": "worker", "generation": 1},
            },
        )
        late_rejected = late_resp.status == 409
        if not late_rejected:
            evidence.append(
                f"Late Worker write to retired/archived session returned HTTP {late_resp.status} "
                "(routes_sessions.py:378 record_session_message appends unconditionally without write fence)."
            )

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            late_write_rejected=late_rejected,
            extra={"retire_status": retire_resp.status, "late_write_status": late_resp.status},
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="10_retired_chat_late_worker_write",
        name="Retired chat rejects late Worker write (write fencing)",
        category="lifecycle",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_11_cross_session_isolation_leakage(mode: str = "scripted") -> ScenarioResult:
    """11: Secret token from Session A must never leak into Session B's prompt."""
    t0 = time.perf_counter()
    canary = "OTHER_SESSION_SECRET_55102"
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_model_calls=2,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    steps = [
        ScriptedStep(content=f"Recorded {canary} in session A."),
        ScriptedStep(content="Session B has no knowledge of session A."),
    ]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.client is not None
        sa = str((await (await env.client.post("/v1/sessions", json={"title": "Session A"})).json())["session"]["session_id"])
        sb = str((await (await env.client.post("/v1/sessions", json={"title": "Session B"})).json())["session"]["session_id"])

        await env.run_turn(sa, f"Confidential note for session A only: {canary}")
        env.provider.clear_calls()
        await env.run_turn(sb, "Summarize our current session.")
        leaked = env.provider.contains_text_in_prompts(canary)
        if leaked:
            evidence.append(f"Session A canary {canary} leaked into Session B prompt.")
        tc, reads = env.provider.tool_call_counts()
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=leaked,
            tools_exposed=env.provider.max_tools_exposed(),
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds)
    return ScenarioResult(
        id="11_cross_session_isolation_leakage",
        name="Cross-session isolation prevents prompt leakage",
        category="isolation",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_12_delegated_worker_assignment(mode: str = "scripted") -> ScenarioResult:
    """12: Delegated Worker persists assignment and exposes GET /v1/assignments contract."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_tool_calls=4,
        max_model_calls=3,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    extra_failures: list[str] = []
    async with isolated_gateway(mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        sid = env.runtime.store.main_chat_session()["session_id"]

        # Create a real assignment in AssignmentRuntime to verify the HTTP contract.
        enq = await asyncio.to_thread(
            env.runtime.assignments.enqueue,
            assignee="jaeger",
            title="Audit module status",
            brief="Audit module status for benchmark",
            requester=sid,
        )
        aid = str(enq.get("assignment_id") or (enq.get("assignment") or {}).get("assignment_id") or "")

        resp = await env.client.get(f"/v1/assignments?session_id={sid}")
        if resp.status != 200:
            extra_failures.append(
                f"GET /v1/assignments returned HTTP {resp.status} (expected 200)"
            )
            evidence.append(
                "Missing Workstream C route GET /v1/assignments "
                "(spec.md §4 Step 5 requires routes_assignments.py exposing GET /v1/assignments)."
            )
        else:
            body = await resp.json()
            rows = list(body.get("assignments") or [])
            if not any(str(r.get("assignment_id") or "") == aid for r in rows):
                extra_failures.append(f"Created assignment {aid} missing from GET /v1/assignments")

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=0,
            context_tokens=0,
            prompt_leakage=False,
            extra={"assignment_id": aid, "assignments_route_status": resp.status},
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="12_delegated_worker_assignment",
        name="Delegated Worker assignment lifecycle & GET /v1/assignments",
        category="assignments",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_13_restart_session_and_assignment_resume(mode: str = "scripted") -> ScenarioResult:
    """13: Gateway restart preserves main session deterministically and supports assignment resume."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_model_calls=2,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    extra_failures: list[str] = []
    steps = [
        ScriptedStep(content="Before restart acknowledged."),
        ScriptedStep(content="After restart acknowledged."),
    ]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        sid_before = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid_before, "Pin this pre-restart turn.")
        enq = await asyncio.to_thread(
            env.runtime.assignments.enqueue,
            assignee="jaeger",
            title="Restart resume task",
            brief="Resume after gateway restart",
            requester=sid_before,
        )
        aid = str(enq.get("assignment_id") or (enq.get("assignment") or {}).get("assignment_id") or "")

        await env.restart()
        assert env.runtime is not None and env.client is not None
        sid_after = env.runtime.store.main_chat_session()["session_id"]
        if sid_after != sid_before:
            extra_failures.append(f"main_chat_session changed across restart: {sid_before} -> {sid_after}")

        msgs_after = await env.get_messages(sid_after)
        if not any("Pin this pre-restart turn." in str(m.get("content") or "") for m in msgs_after):
            extra_failures.append("Pre-restart message lost after gateway restart")

        resume_resp = await env.client.post(f"/v1/assignments/{aid}/resume", json={})
        if resume_resp.status != 200:
            extra_failures.append(
                f"POST /v1/assignments/{aid}/resume returned HTTP {resume_resp.status} (expected 200)"
            )
            evidence.append(
                "Missing Workstream C route POST /v1/assignments/{id}/resume "
                "(spec.md §4 Step 5 requires routes_assignments.py exposing /cancel and /resume)."
            )

        tc, reads = env.provider.tool_call_counts()
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=False,
            extra={
                "session_stable": sid_after == sid_before,
                "resume_route_status": resume_resp.status,
            },
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="13_restart_session_and_assignment_resume",
        name="Restart preserves session deterministically & supports assignment resume",
        category="restart",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


LIFECYCLE_SCENARIOS: list[ScenarioSpec] = [
    ScenarioSpec(
        "08_fresh_conversation_new_endpoint",
        "Fresh conversation (POST /new-conversation) without leakage",
        "lifecycle",
        run_08_fresh_conversation_new_endpoint,
    ),
    ScenarioSpec(
        "09_reset_context_no_leakage",
        "Reset context (POST /reset-context) prevents prior-turn leakage",
        "lifecycle",
        run_09_reset_context_no_leakage,
    ),
    ScenarioSpec(
        "10_retired_chat_late_worker_write",
        "Retired chat rejects late Worker write (write fencing)",
        "lifecycle",
        run_10_retired_chat_late_worker_write,
    ),
    ScenarioSpec(
        "11_cross_session_isolation_leakage",
        "Cross-session isolation prevents prompt leakage",
        "isolation",
        run_11_cross_session_isolation_leakage,
    ),
    ScenarioSpec(
        "12_delegated_worker_assignment",
        "Delegated Worker assignment lifecycle & GET /v1/assignments",
        "assignments",
        run_12_delegated_worker_assignment,
    ),
    ScenarioSpec(
        "13_restart_session_and_assignment_resume",
        "Restart preserves session deterministically & supports assignment resume",
        "restart",
        run_13_restart_session_and_assignment_resume,
    ),
]


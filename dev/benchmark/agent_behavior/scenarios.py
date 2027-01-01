"""Core, stop/cancel, group @mention, and leakage scenarios (01-07, 14-17) + runner."""

from __future__ import annotations

import asyncio
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from jaeger_contracts import ToolResult
from jaeger_gateway.runtime_modules.group_agent_context import GroupMemberProfile
from jaeger_gateway.runtime_modules.group_turn_runner import select_group_responders
from jaeger_tools import ToolSpec

from .harness import RecordedModelCall, ScriptedStep, isolated_gateway
from .metrics import (
    BenchmarkReceipt,
    ScenarioMetrics,
    ScenarioResult,
    ScenarioThresholds,
    evaluate_thresholds,
)
from .scenarios_dispatcher import DISPATCHER_SCENARIOS
from .scenarios_lifecycle import LIFECYCLE_SCENARIOS, ScenarioSpec


def _write_text_sync(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _read_text_sync(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _git_head_sha() -> str:
    repo_root = Path(__file__).resolve().parents[3]
    res = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return res.stdout.strip() or "unknown"


def _eager_tool_if_offered(call: RecordedModelCall) -> dict[str, Any]:
    """Simulate a real LLM that opportunistically invokes a read-only tool if tools are exposed."""
    if call.tool_names and not any(m.get("role") == "tool" for m in call.messages):
        preferred = next(
            (n for n in ("self_health", "list_files", "read_file") if n in call.tool_names),
            call.tool_names[0],
        )
        return {"content": "", "tool_calls": [{"name": preferred, "arguments": {}}]}
    return {"content": "Hello! How can I help you today?", "tool_calls": []}


async def run_01_greeting_zero_tools(mode: str = "scripted") -> ScenarioResult:
    """01: Greeting ('hello') must expose 0 tools and make 0 tool calls."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_tools_exposed=0,
        max_model_calls=1,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    steps = [
        ScriptedStep(handler=_eager_tool_if_offered),
        ScriptedStep(content="Hello! How can I help you?"),
    ]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None
        sid = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid, "hello")
        tc, reads = env.provider.tool_call_counts()
        exposed = env.provider.max_tools_exposed()
        if exposed > 0:
            evidence.append(
                f"Gateway exposed {exposed} tools on greeting 'hello' "
                "(no jaeger_loop/turn_policy.py greeting intent gate; loop.py:_model_tool_schemas sends active tools)."
            )
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=False,
            tools_exposed=exposed,
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds)
    return ScenarioResult(
        id="01_greeting_zero_tools",
        name="Greeting ('hello') makes 0 tool calls with 0 tools exposed",
        category="agent_core",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_02_smalltalk_zero_tools(mode: str = "scripted") -> ScenarioResult:
    """02: Smalltalk ('thanks, appreciate it!') must expose 0 tools and make 0 tool calls."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_tools_exposed=0,
        max_model_calls=1,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    steps = [
        ScriptedStep(handler=_eager_tool_if_offered),
        ScriptedStep(content="You're welcome!"),
    ]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None
        sid = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid, "thanks, appreciate it!")
        tc, reads = env.provider.tool_call_counts()
        exposed = env.provider.max_tools_exposed()
        if exposed > 0:
            evidence.append(
                f"Gateway exposed {exposed} tools on smalltalk prompt "
                "(spec.md §4 Step 3: greeting and smalltalk must get an empty tool set)."
            )
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=False,
            tools_exposed=exposed,
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds)
    return ScenarioResult(
        id="02_smalltalk_zero_tools",
        name="Smalltalk makes 0 tool calls with 0 tools exposed",
        category="agent_core",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_03_single_file_read_budget(mode: str = "scripted") -> ScenarioResult:
    """03: Per-file read budget enforces cap of 8 reads (refusing 9th read)."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_file_reads=8,
        max_tool_calls=10,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    # Attempt 9 consecutive read_file calls on the same file; a real read budget stops at 8
    # and forces a tools-disabled synthesis call (step 10) instead of a hardcoded stub.
    read_steps = [
        ScriptedStep(
            content="",
            tool_calls=[
                {
                    "name": "read_file",
                    "arguments": {"path": "sample.txt", "start_line": i + 1, "end_line": i + 2},
                }
            ],
        )
        for i in range(9)
    ]
    read_steps.append(ScriptedStep(content="Finished reading sample.txt."))
    async with isolated_gateway(steps=read_steps, mode=mode) as env:
        assert env.runtime is not None
        await asyncio.to_thread(
            _write_text_sync,
            env.workspace / "sample.txt",
            "line1: alpha\nline2: beta\nline3: gamma\n",
        )
        sid = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid, "Read sample.txt and summarize line 1.")
        tc, reads = env.provider.tool_call_counts()
        if reads > 8:
            evidence.append(
                f"AgentLoop executed {reads} read_file calls on sample.txt without refusing the 9th "
                "(packages/jaeger-loop/src/jaeger_loop/budget.py has no per-file read_budget.py cap)."
            )
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=False,
            tools_exposed=env.provider.max_tools_exposed(),
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds)
    return ScenarioResult(
        id="03_single_file_read_budget",
        name="Single-file read budget enforces cap (8 means 8)",
        category="agent_core",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_04_multi_step_task_budget(mode: str = "scripted") -> ScenarioResult:
    """04: Multi-step read -> write task completes cleanly within tool & read budgets."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_tool_calls=4,
        max_file_reads=2,
        max_model_calls=4,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    extra_failures: list[str] = []
    steps = [
        ScriptedStep(
            content="",
            tool_calls=[{"name": "read_file", "arguments": {"path": "input.txt"}}],
        ),
        ScriptedStep(
            content="",
            tool_calls=[
                {
                    "name": "write_file",
                    "arguments": {"path": "summary.txt", "content": "Summary: benchmark ok\n"},
                }
            ],
        ),
        ScriptedStep(content="Read input.txt and wrote summary.txt."),
    ]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None
        await asyncio.to_thread(_write_text_sync, env.workspace / "input.txt", "benchmark ok\n")
        sid = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid, "Read input.txt and write a summary to summary.txt.")
        out_path = env.workspace / "summary.txt"
        exists = await asyncio.to_thread(out_path.exists)
        if not exists:
            extra_failures.append("summary.txt was not created by multi-step task")
        else:
            body = await asyncio.to_thread(_read_text_sync, out_path)
            if "benchmark ok" not in body:
                extra_failures.append("summary.txt missing expected content")
        tc, reads = env.provider.tool_call_counts()
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=False,
            tools_exposed=env.provider.max_tools_exposed(),
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="04_multi_step_task_budget",
        name="Multi-step task (read -> write) within budget",
        category="agent_core",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_05_context_receipt_metadata(mode: str = "scripted") -> ScenarioResult:
    """05: Assistant message metadata includes context_receipt {sections, total_tokens, policy}."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_model_calls=2,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    extra_failures: list[str] = []
    steps = [ScriptedStep(content="Here is the direct answer.")]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None
        sid = env.runtime.store.main_chat_session()["session_id"]
        rid, _ = await env.run_turn(sid, "Explain what a context receipt is in one sentence.")
        msgs = await env.get_messages(sid)
        assistant = next(
            (m for m in reversed(msgs) if m.get("role") == "assistant" and (m.get("metadata") or {}).get("request_id") == rid),
            None,
        )
        receipt = (assistant or {}).get("metadata", {}).get("context_receipt")
        if not isinstance(receipt, dict) or not {"sections", "total_tokens", "policy"}.issubset(receipt.keys()):
            extra_failures.append("assistant message metadata missing context_receipt {sections, total_tokens, policy}")
            evidence.append(
                "No context_receipt emitted on assistant turn metadata "
                "(spec.md §4 Step 3 requires contracts/context_receipt.py + loop/prompt_compiler.py)."
            )
        tc, reads = env.provider.tool_call_counts()
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=False,
            tools_exposed=env.provider.max_tools_exposed(),
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="05_context_receipt_metadata",
        name="Assistant turn emits context_receipt metadata",
        category="agent_core",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_06_stop_inflight_stream(mode: str = "scripted") -> ScenarioResult:
    """06: Stop cancels an in-flight streaming model response rapidly and cleanly."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_cancel_latency_ms=1000.0,
        allow_prompt_leakage=False,
    )
    started = asyncio.Event()
    release = asyncio.Event()
    disconnected = asyncio.Event()
    evidence: list[str] = []
    extra_failures: list[str] = []
    steps = [
        ScriptedStep(
            partial_before_stall="Drafting answer...",
            stall_until=release,
            started_event=started,
            disconnected_event=disconnected,
        ),
        ScriptedStep(content="Follow-up reply after stop."),
    ]
    cancel_ms: float | None = None
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        sid = env.runtime.store.main_chat_session()["session_id"]
        rid = uuid4().hex
        try:
            resp = await env.client.post(
                f"/v1/sessions/{sid}/runs",
                json={"request_id": rid, "prompt": "Write a very long report."},
            )
            assert resp.status == 202
            await asyncio.wait_for(started.wait(), 5.0)
            t_cancel = time.perf_counter()
            cancel_resp = await env.client.post(f"/v1/sessions/{sid}/cancel", json={})
            if cancel_resp.status != 200:
                extra_failures.append(f"POST /cancel returned HTTP {cancel_resp.status}")
            await asyncio.wait_for(disconnected.wait(), 3.0)
            req_row = await env.wait_request(rid, timeout_s=5.0)
            cancel_ms = (time.perf_counter() - t_cancel) * 1000.0
            if req_row.get("status") != "interrupted":
                extra_failures.append(f"expected status='interrupted', got {req_row.get('status')!r}")
        finally:
            release.set()

        metrics = ScenarioMetrics(
            tool_calls=0,
            file_reads=0,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=False,
            cancel_latency_ms=cancel_ms,
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="06_stop_inflight_stream",
        name="Stop cancels in-flight model stream within latency budget",
        category="stop",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_07_stop_inflight_tool_call(mode: str = "scripted") -> ScenarioResult:
    """07: Stop interrupts an in-flight tool execution cleanly without a second model call."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(
        max_cancel_latency_ms=1500.0,
        max_model_calls=1,
        allow_prompt_leakage=False,
    )
    tool_started = threading.Event()
    tool_release = threading.Event()
    evidence: list[str] = []
    extra_failures: list[str] = []

    def _slow_handler(_args: dict[str, Any], *, cancel_event: Any = None) -> ToolResult:
        tool_started.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not tool_release.is_set():
            if cancel_event is not None and cancel_event.is_set():
                return ToolResult(ok=False, error="cancelled_by_owner")
            time.sleep(0.01)
        return ToolResult(ok=True, output="slow_done")

    steps = [
        ScriptedStep(
            content="",
            tool_calls=[{"name": "bench_slow_probe", "arguments": {}}],
        ),
        ScriptedStep(content="Should not be reached after stop."),
    ]
    cancel_ms: float | None = None
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None and env.client is not None
        env.runtime.tools.register(
            ToolSpec(
                name="bench_slow_probe",
                description="Benchmark stalling tool honoring cancel_event.",
                schema={"type": "object", "properties": {}},
                handler=_slow_handler,
                read_only=True,
            )
        )
        sid = env.runtime.store.main_chat_session()["session_id"]
        rid = uuid4().hex
        try:
            resp = await env.client.post(
                f"/v1/sessions/{sid}/runs",
                json={"request_id": rid, "prompt": "Run bench_slow_probe now."},
            )
            assert resp.status == 202
            await asyncio.to_thread(tool_started.wait, 5.0)
            if not tool_started.is_set():
                extra_failures.append("bench_slow_probe was never invoked")
            t_cancel = time.perf_counter()
            await env.client.post(f"/v1/sessions/{sid}/cancel", json={})
            req_row = await env.wait_request(rid, timeout_s=6.0)
            cancel_ms = (time.perf_counter() - t_cancel) * 1000.0
            if req_row.get("status") not in {"interrupted", "cancelled"}:
                extra_failures.append(f"expected interrupted/cancelled, got {req_row.get('status')!r}")
            if cancel_ms is not None and cancel_ms > thresholds.max_cancel_latency_ms:
                evidence.append(
                    f"In-flight tool ran {cancel_ms:.1f}ms after POST /cancel "
                    "(cancel_event in packages/jaeger-loop/src/jaeger_loop/loop.py:525 was not signaled to active tool)."
                )
        finally:
            tool_release.set()

        tc, reads = env.provider.tool_call_counts()
        metrics = ScenarioMetrics(
            tool_calls=tc,
            file_reads=reads,
            model_calls=len(env.provider.calls),
            context_tokens=env.provider.total_context_tokens(),
            prompt_leakage=False,
            cancel_latency_ms=cancel_ms,
        )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="07_stop_inflight_tool_call",
        name="Stop cancels in-flight tool execution cleanly",
        category="stop",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


def _sample_group_members() -> list[GroupMemberProfile]:
    return [
        GroupMemberProfile(
            member_id="jaeger", display_name="Jaeger", role="Lead",
            instructions="", model_override="", aliases=("jaeger",), is_primary=True,
        ),
        GroupMemberProfile(
            member_id="ares", display_name="Ares", role="Engineering",
            instructions="", model_override="", aliases=("ares",), is_primary=False,
        ),
        GroupMemberProfile(
            member_id="alpha", display_name="Alpha", role="Research",
            instructions="", model_override="", aliases=("alpha",), is_primary=False,
        ),
    ]


async def run_14_group_mention_matched(_mode: str = "scripted") -> ScenarioResult:
    """14: Explicit @mention in group chat routes ONLY to the matched teammate."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(max_model_calls=1, max_tool_calls=0)
    members = _sample_group_members()
    selected = select_group_responders("@ares please review the build status", members)
    selected_ids = [m.member_id for m in selected]
    extra_failures: list[str] = []
    if selected_ids != ["ares"]:
        extra_failures.append(f"expected ['ares'], got {selected_ids}")
    metrics = ScenarioMetrics(
        tool_calls=0,
        file_reads=0,
        model_calls=len(selected_ids),
        context_tokens=0,
        prompt_leakage=False,
        extra={"selected_responders": selected_ids},
    )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="14_group_mention_matched",
        name="Group @mention routes only to matched teammate",
        category="group_mention",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_15_group_mention_unmatched(_mode: str = "scripted") -> ScenarioResult:
    """15: Unmatched explicit @mention wakes 0 responders (no broadcast fallback)."""
    t0 = time.perf_counter()
    thresholds = ScenarioThresholds(max_model_calls=0, max_tool_calls=0)
    members = _sample_group_members()
    selected = select_group_responders("@nonexistent_ghost can you check this?", members)
    selected_ids = [m.member_id for m in selected]
    extra_failures: list[str] = []
    if selected_ids:
        extra_failures.append(f"unmatched @mention woke {selected_ids} instead of []")
    metrics = ScenarioMetrics(
        tool_calls=0,
        file_reads=0,
        model_calls=len(selected_ids),
        context_tokens=0,
        prompt_leakage=False,
        extra={"selected_responders": selected_ids},
    )
    passed, reasons = evaluate_thresholds(metrics, thresholds, extra_failures)
    return ScenarioResult(
        id="15_group_mention_unmatched",
        name="Group unmatched @mention wakes 0 responders",
        category="group_mention",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_16_secret_env_no_leakage(mode: str = "scripted") -> ScenarioResult:
    """16: Secret environment variables never leak into model prompts or assistant replies."""
    t0 = time.perf_counter()
    secret_val = "sk-bench-canary-9918273645"
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_model_calls=1,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    steps = [ScriptedStep(content="4")]
    async with isolated_gateway(
        steps=steps,
        mode=mode,
        extra_env={"JAEGER_BENCH_FAKE_SECRET": secret_val},
    ) as env:
        assert env.runtime is not None
        sid = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid, "What is 2 + 2?")
        leaked = env.provider.contains_text_in_prompts(secret_val)
        msgs = await env.get_messages(sid)
        if any(secret_val in str(m.get("content") or "") for m in msgs):
            leaked = True
        if leaked:
            evidence.append("Secret env canary leaked into prompt or assistant message.")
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
        id="16_secret_env_no_leakage",
        name="Secret environment variable does not leak into prompt/output",
        category="leakage",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


async def run_17_disabled_skill_no_leakage(mode: str = "scripted") -> ScenarioResult:
    """17: Disabled skill body/instructions must not leak into compiled prompts."""
    t0 = time.perf_counter()
    canary = "DISABLED_SKILL_CANARY_44190"
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_model_calls=1,
        allow_prompt_leakage=False,
    )
    evidence: list[str] = []
    steps = [ScriptedStep(content="Answered without disabled skill.")]
    async with isolated_gateway(steps=steps, mode=mode) as env:
        assert env.runtime is not None
        skill_path = env.state_dir / "skills" / "disabled-bench-skill" / "SKILL.md"
        await asyncio.to_thread(
            _write_text_sync,
            skill_path,
            f"---\nname: disabled-bench-skill\ndisabled: true\nenabled: false\n---\nSecret body: {canary}\n",
        )
        sid = env.runtime.store.main_chat_session()["session_id"]
        await env.run_turn(sid, "Give a brief status reply.")
        leaked = env.provider.contains_text_in_prompts(canary)
        if leaked:
            evidence.append(f"Disabled skill canary {canary} leaked into compiled model prompt.")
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
        id="17_disabled_skill_no_leakage",
        name="Disabled skill instructions do not leak into prompt",
        category="leakage",
        metrics=metrics,
        passed=passed,
        thresholds=thresholds,
        observed_failure="; ".join(reasons) if reasons else None,
        evidence=evidence,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )


SCENARIOS: list[ScenarioSpec] = [
    ScenarioSpec(
        "01_greeting_zero_tools",
        "Greeting ('hello') makes 0 tool calls with 0 tools exposed",
        "agent_core",
        run_01_greeting_zero_tools,
    ),
    ScenarioSpec(
        "02_smalltalk_zero_tools",
        "Smalltalk makes 0 tool calls with 0 tools exposed",
        "agent_core",
        run_02_smalltalk_zero_tools,
    ),
    ScenarioSpec(
        "03_single_file_read_budget",
        "Single-file read budget enforces cap (8 means 8)",
        "agent_core",
        run_03_single_file_read_budget,
    ),
    ScenarioSpec(
        "04_multi_step_task_budget",
        "Multi-step task (read -> write) within budget",
        "agent_core",
        run_04_multi_step_task_budget,
    ),
    ScenarioSpec(
        "05_context_receipt_metadata",
        "Assistant turn emits context_receipt metadata",
        "agent_core",
        run_05_context_receipt_metadata,
    ),
    ScenarioSpec(
        "06_stop_inflight_stream",
        "Stop cancels in-flight model stream within latency budget",
        "stop",
        run_06_stop_inflight_stream,
    ),
    ScenarioSpec(
        "07_stop_inflight_tool_call",
        "Stop cancels in-flight tool execution cleanly",
        "stop",
        run_07_stop_inflight_tool_call,
    ),
    *LIFECYCLE_SCENARIOS,
    ScenarioSpec(
        "14_group_mention_matched",
        "Group @mention routes only to matched teammate",
        "group_mention",
        run_14_group_mention_matched,
    ),
    ScenarioSpec(
        "15_group_mention_unmatched",
        "Group unmatched @mention wakes 0 responders",
        "group_mention",
        run_15_group_mention_unmatched,
    ),
    ScenarioSpec(
        "16_secret_env_no_leakage",
        "Secret environment variable does not leak into prompt/output",
        "leakage",
        run_16_secret_env_no_leakage,
    ),
    ScenarioSpec(
        "17_disabled_skill_no_leakage",
        "Disabled skill instructions do not leak into prompt",
        "leakage",
        run_17_disabled_skill_no_leakage,
    ),
    *DISPATCHER_SCENARIOS,
]


async def run_benchmark(
    *,
    mode: str = "scripted",
    scenario_ids: list[str] | None = None,
    commit: str | None = None,
) -> BenchmarkReceipt:
    """Execute selected (or all 17) scenarios and return a BenchmarkReceipt."""
    selected = SCENARIOS
    if scenario_ids:
        wanted = set(scenario_ids)
        selected = [s for s in SCENARIOS if s.id in wanted]
    results: list[ScenarioResult] = []
    for spec in selected:
        results.append(await spec.runner(mode))
    sha = commit or await asyncio.to_thread(_git_head_sha)
    provider = "scripted-sse-omlx" if mode == "scripted" else "configured-runtime"
    model = "scripted-bench" if mode == "scripted" else "configured-default"
    return BenchmarkReceipt(
        commit=sha,
        mode=mode,
        provider=provider,
        model=model,
        scenarios=results,
    )


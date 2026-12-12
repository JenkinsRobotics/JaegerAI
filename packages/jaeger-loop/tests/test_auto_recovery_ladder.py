"""Tests for per-provider-call AutoRecoveryLadder, bounded compaction fallback, and AgentLoop liveness."""

from __future__ import annotations

import threading
import time
from typing import Any, Mapping, Sequence

import pytest

from jaeger_contracts import ToolResult
from jaeger_loop import (
    AgentLoop,
    CancelScope,
    TurnContext,
    TurnMailbox,
    TurnVerdict,
    classify_provider_error,
    extract_retry_after_seconds,
    invoke_with_auto_recovery,
)


class _StubEvents:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event_type: str, payload: Mapping[str, Any], *, session_id: str = "") -> None:
        self.events.append((event_type, dict(payload)))


class _CountingToolPort:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def list_tools(self) -> list[dict[str, Any]]:
        return [{"name": "record_payment", "description": "Non-idempotent write", "schema": {"type": "object"}}]

    def execute(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        self.calls.append((name, dict(arguments)))
        return ToolResult(tool_name=name, ok=True, output="payment_recorded_ok")


class _ScriptedModel:
    name = "scripted-test"
    model_id = "scripted-test"

    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self.calls = 0

    def profile(self, _model_id: str) -> Any:
        return type("P", (), {"context_window": 32_000})()

    def complete(self, messages: Sequence[Mapping[str, Any]], *, tools: Sequence[Mapping[str, Any]] = (), **kw: Any) -> Mapping[str, Any]:
        self.calls += 1
        item = self._script.pop(0)
        if callable(item):
            return item(messages, tools, kw)
        if isinstance(item, BaseException):
            raise item
        return item


class _HttpError(RuntimeError):
    def __init__(self, message: str, *, status_code: int, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def test_classifier_separates_transient_from_non_retryable_and_extracts_retry_after() -> None:
    assert classify_provider_error(_HttpError("overloaded", status_code=529)).transient is True
    assert classify_provider_error(_HttpError("rate limit", status_code=429, retry_after=42)).retry_after_s == 42.0
    assert classify_provider_error(TimeoutError("read timed out")).transient is True
    assert classify_provider_error(ConnectionResetError("peer reset")).transient is True

    assert classify_provider_error(_HttpError("bad key", status_code=401)).transient is False
    assert classify_provider_error(_HttpError("bad req", status_code=400)).transient is False
    assert classify_provider_error(RuntimeError("context_length_exceeded")).transient is False
    assert classify_provider_error(RuntimeError("insufficient_quota")).transient is False
    assert extract_retry_after_seconds(RuntimeError("429 Retry-After: 999")) == 120.0


def test_auto_recovery_retries_failed_provider_call_without_rerunning_prior_tool() -> None:
    tools = _CountingToolPort()
    events = _StubEvents()
    model = _ScriptedModel([
        # Step 1: invoke non-idempotent tool
        {
            "content": "",
            "tool_calls": [{"id": "c1", "name": "record_payment", "arguments": {"amount": 50}}],
        },
        # Step 2 attempt 1 & 2: transient 529 & 503 BEFORE any tokens streamed
        _HttpError("529 Overloaded", status_code=529),
        _HttpError("503 Service Unavailable", status_code=503),
        # Step 2 attempt 3: succeeds
        {"content": "Payment recorded and confirmed.", "tool_calls": []},
    ])
    loop = AgentLoop(
        model=model,
        tools=tools,
        events=events,
        auto_recovery_cycles=3,
        auto_recovery_schedule=(0.01, 0.01, 0.01),
        liveness_timeout_s=0,
    )
    res = loop.run_turn("Record payment of $50")
    assert res["verdict"] == TurnVerdict.COMPLETE.value
    assert res["content"] == "Payment recorded and confirmed."
    # CRITICAL: prior tool ran ONCE and was NEVER re-executed during Step 2 recovery
    assert len(tools.calls) == 1
    assert model.calls == 4
    recovery_events = [p for name, p in events.events if name == "turn.recovery_wait"]
    assert [e["cycle"] for e in recovery_events] == [1, 2]


def test_auto_recovery_refuses_retry_after_partial_answer_streamed() -> None:
    class _StreamingFailMiddleware:
        def on_model_call(self, ctx: TurnContext, call_next: Any) -> Mapping[str, Any]:
            def _wrapped(c: TurnContext) -> Mapping[str, Any]:
                # Simulate emitting an answer token before the socket drops
                c.metadata["_streamed_answer_on_call"] = True
                return call_next(c)

            return _wrapped(ctx)

        def on_tool_call(self, ctx: TurnContext, name: str, args: Mapping[str, Any], call_next: Any) -> ToolResult:
            return call_next(name, args)

    attempts = [0]

    def _stream_then_fail(_msgs: Any, _tools: Any, _kw: Any) -> Mapping[str, Any]:
        attempts[0] += 1
        raise _HttpError("503 stream drop", status_code=503)

    # Set streamed_answer inside the call itself to mirror live stream sink
    streamed = {"flag": False}

    def _call_fn() -> str:
        attempts[0] += 1
        streamed["flag"] = True
        raise _HttpError("503 mid-stream drop", status_code=503)

    with pytest.raises(_HttpError):
        invoke_with_auto_recovery(
            _call_fn,
            max_cycles=3,
            has_streamed_output=lambda: streamed["flag"],
            reset_stream_flag=lambda: streamed.__setitem__("flag", False),
            schedule=(0.01,),
            jitter_ratio=0.0,
        )
    assert attempts[0] == 1

    # Also verify non-retryable 401 never retries
    auth_attempts = [0]

    def _auth_fail() -> str:
        auth_attempts[0] += 1
        raise _HttpError("401 unauthorized", status_code=401)

    with pytest.raises(_HttpError):
        invoke_with_auto_recovery(_auth_fail, max_cycles=3, schedule=(0.01,), jitter_ratio=0.0)
    assert auth_attempts[0] == 1


def test_stop_interrupts_recovery_wait_immediately() -> None:
    mailbox = TurnMailbox()
    events = _StubEvents()
    waits_started = threading.Event()

    class _WaitHookMiddleware:
        def on_model_call(self, ctx: TurnContext, call_next: Any) -> Mapping[str, Any]:
            ctx.metadata["_on_recovery_wait"] = lambda _info: waits_started.set()
            return call_next(ctx)

        def on_tool_call(self, ctx: TurnContext, name: str, args: Mapping[str, Any], call_next: Any) -> ToolResult:
            return call_next(name, args)

    model = _ScriptedModel([_HttpError("503 down", status_code=503)])
    loop = AgentLoop(
        model=model,
        tools=_CountingToolPort(),
        events=events,
        middlewares=[_WaitHookMiddleware()],
        auto_recovery_cycles=3,
        auto_recovery_schedule=(30.0, 30.0, 30.0),
        liveness_timeout_s=0,
    )

    def _abort_soon() -> None:
        assert waits_started.wait(2.0)
        mailbox.abort("user clicked stop")

    stopper = threading.Thread(target=_abort_soon, daemon=True)
    stopper.start()
    t0 = time.monotonic()
    res = loop.run_turn("hello", mailbox=mailbox)
    elapsed = time.monotonic() - t0
    stopper.join(timeout=2.0)

    assert res["verdict"] == TurnVerdict.LOOP_HALTED.value
    assert "user clicked stop" in res["content"]
    assert elapsed < 3.0, f"Recovery wait did not interrupt promptly ({elapsed:.2f}s)"


def test_compaction_summary_times_out_cleanly_to_deterministic_fallback() -> None:
    release = threading.Event()
    events = _StubEvents()

    def _hanging_summary(_msgs: Any, _tools: Any, _kw: Any) -> Mapping[str, Any]:
        release.wait(5.0)
        return {"content": "too late"}

    loop = AgentLoop(
        model=_ScriptedModel([_hanging_summary]),
        tools=_CountingToolPort(),
        events=events,
        compaction_summary_timeout_s=0.08,
        liveness_timeout_s=0,
    )
    t0 = time.monotonic()
    text = loop._summarize_for_compaction("long conversation transcript...")
    elapsed = time.monotonic() - t0
    release.set()

    assert text == ""
    assert elapsed < 1.0
    assert any(name == "context.compaction_summary_timeout" for name, _ in events.events)


def test_agent_loop_turn_liveness_watchdog_cancels_wedged_provider_call() -> None:
    mailbox = TurnMailbox()
    cancel_scope = CancelScope()
    events = _StubEvents()

    def _wedged_model(_msgs: Any, _tools: Any, kw: Any) -> Mapping[str, Any]:
        ev = kw.get("cancel_event")
        assert ev is not None
        assert ev.wait(2.0), "Liveness watchdog should have set mailbox.abort_event"
        return {}

    loop = AgentLoop(
        model=_ScriptedModel([_wedged_model]),
        tools=_CountingToolPort(),
        events=events,
        liveness_timeout_s=0.08,
        liveness_poll_s=0.02,
        auto_recovery_cycles=0,
    )
    res = loop.run_turn("stall me", mailbox=mailbox, cancel_scope=cancel_scope)
    assert res["verdict"] == TurnVerdict.LOOP_HALTED.value
    assert cancel_scope.is_cancelled is True
    assert any(name == "turn.liveness_timeout" for name, _ in events.events)


def test_steer_at_final_step_discards_stale_write_without_claiming_delivery():
    mailbox = TurnMailbox()
    tools = _CountingToolPort()
    acknowledged = threading.Event()

    def late_reply(*_):
        mailbox.steer("Do not execute. Review the draft first.", on_applied=acknowledged.set)
        return {"tool_calls": [{"name": "record_payment", "id": "p1", "arguments": {}}]}

    model = _ScriptedModel([late_reply])
    result = AgentLoop(model=model, tools=tools).run_turn("Prepare the proposal", mailbox=mailbox, max_steps=1)
    assert tools.calls == []
    assert result["verdict"] == "incomplete"
    assert not acknowledged.is_set()
    assert model.calls == 1

"""SSE loop middleware bridging AgentLoop model/tool events into SessionEventHub & GlobalEventBus."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
import time
import uuid
from typing import Any, Mapping

from jaeger_authority import redact_text
from jaeger_loop import TurnContext
from jaeger_models import bind_stream_sink

from .global_events import GlobalEventBus
from .stream import SessionEventHub

_TRUSTED_SUPERVISED_SESSION: ContextVar[str | None] = ContextVar(
    "jaeger_trusted_supervised_session", default=None
)


class _StoppedStream(asyncio.CancelledError):
    """Unwind only the current provider stream, including its fallback wrappers."""


class _SseLoopMiddleware:
    """Bridges AgentLoop model/tool events live into SessionEventHub & GlobalEventBus SSE frames."""

    def __init__(
        self,
        session_id: str,
        generation: int,
        hub: SessionEventHub,
        global_bus: GlobalEventBus | None = None,
        mailbox: Any = None,
        model: Any = None,
    ) -> None:
        self._session_id = session_id
        self._generation = generation
        self._hub = hub
        self._global_bus = global_bus
        self._mailbox = mailbox
        self._model = model
        self._announced_route = False

    def on_model_call(self, ctx: TurnContext, call_next: Any) -> Mapping[str, Any]:
        streamed_any = False
        if ctx.step > 1:
            self._hub.publish(
                self._session_id,
                "step.thinking",
                {"step": ctx.step},
                generation=self._generation,
            )

        def _maybe_announce_route() -> None:
            if self._announced_route or self._model is None:
                return
            decision = getattr(self._model, "last_decision", None)
            active = getattr(self._model, "active_model", None)
            if decision is not None and active is not None:
                self._announced_route = True
                model_id = str(getattr(active, "model_id", getattr(active, "name", "")))
                self._hub.publish(
                    self._session_id,
                    "route.selected",
                    {
                        "target": str(getattr(decision, "target", "local")),
                        "model": model_id,
                        "latency_ms": getattr(decision, "latency_ms", None),
                    },
                    generation=self._generation,
                )

        def _sink(kind: str, delta: str) -> None:
            nonlocal streamed_any
            if self._mailbox is not None and self._mailbox.has_abort():
                raise _StoppedStream()
            _maybe_announce_route()
            streamed_any = True
            ev_name = "thinking.delta" if kind == "thinking" else "text.delta"
            self._hub.publish(
                self._session_id,
                ev_name,
                {"delta": delta, "step": ctx.step},
                generation=self._generation,
            )

        with bind_stream_sink(_sink):
            try:
                resp = call_next(ctx)
            except _StoppedStream:
                return {}
        _maybe_announce_route()
        if self._mailbox is not None and self._mailbox.has_abort():
            return {}
        if not streamed_any and not resp.get("streamed"):
            thinking = str(resp.get("thinking") or "").strip()
            if thinking:
                self._hub.publish(
                    self._session_id,
                    "thinking.delta",
                    {"delta": thinking, "step": ctx.step},
                    generation=self._generation,
                )
            content = str(resp.get("content") or "")
            if content and not resp.get("tool_calls"):
                self._hub.publish(
                    self._session_id,
                    "text.delta",
                    {"delta": content, "step": ctx.step},
                    generation=self._generation,
                )
        return resp

    def on_tool_call(self, ctx: TurnContext, tool_name: str, arguments: Mapping[str, Any], call_next: Any) -> Any:
        call_id = f"tc_{uuid.uuid4().hex[:8]}"
        t0 = time.monotonic()
        self._hub.publish(
            self._session_id,
            "tool.started",
            {"call_id": call_id, "tool": tool_name, "arguments": dict(arguments), "step": ctx.step},
            generation=self._generation,
        )
        if self._global_bus is not None:
            self._global_bus.publish(
                "office.tool_started",
                {"session_id": self._session_id, "call_id": call_id, "tool": tool_name, "step": ctx.step},
            )
        if tool_name in {
            "supervised_browser",
            "propose_scheduled_job",
            "propose_work_plan",
            "list_scheduled_jobs",
            "manage_scheduled_job",
            "delegate_task",
            "delegate_status",
            "message_subagent",
            "dispatch_autonomous_work",
        }:
            token = _TRUSTED_SUPERVISED_SESSION.set(self._session_id)
            try:
                res = call_next(tool_name, arguments)
            finally:
                _TRUSTED_SUPERVISED_SESSION.reset(token)
        else:
            res = call_next(tool_name, arguments)
        duration_ms = int((time.monotonic() - t0) * 1000)
        change = res.metadata.get("file_change") if res.ok and tool_name in {
            "write_file", "edit_file", "apply_patch",
        } else None
        change_payload = {}
        if isinstance(change, dict):
            change_payload["file_change"] = {
                **change,
                "path": redact_text(change["path"]),
                "diff": redact_text(change["diff"]),
            }
        self._hub.publish(
            self._session_id,
            "tool.completed" if res.ok else "tool.failed",
            {
                "call_id": call_id,
                "tool": tool_name,
                "ok": res.ok,
                "output": redact_text(str(res.output or ""))[:2000],
                "error": redact_text(str(res.error)) if res.error else res.error,
                "duration_ms": duration_ms,
                "step": ctx.step,
                **change_payload,
            },
            generation=self._generation,
        )
        if self._global_bus is not None:
            self._global_bus.publish(
                "office.tool_finished",
                {
                    "session_id": self._session_id,
                    "call_id": call_id,
                    "tool": tool_name,
                    "ok": bool(res.ok),
                    "duration_ms": duration_ms,
                },
            )
        return res

__all__ = ['_SseLoopMiddleware', '_StoppedStream', '_TRUSTED_SUPERVISED_SESSION']

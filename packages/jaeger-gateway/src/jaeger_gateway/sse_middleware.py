"""SSE loop middleware bridging AgentLoop model/tool events into SessionEventHub & GlobalEventBus."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from pathlib import Path
import time
import uuid
from typing import Any, Mapping

from jaeger_authority import redact_text
from jaeger_events import live as live_events
from jaeger_loop import TurnContext
from jaeger_models import bind_stream_sink
from jaeger_tools.arg_coercion import extract_tool_call

from .global_events import GlobalEventBus
from .stream import SessionEventHub
import logging

logger = logging.getLogger(__name__)

_TRUSTED_SUPERVISED_SESSION: ContextVar[str | None] = ContextVar(
    "jaeger_trusted_supervised_session", default=None
)
_TURN_WORKERS: ContextVar[set[str] | None] = ContextVar("jaeger_turn_workers", default=None)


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
        # One middleware instance per submitted turn, including all recovery steps.
        # Bind on each call because parallel status reads run on separate threads.
        self._turn_workers: set[str] = set()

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
            liveness_touch = ctx.metadata.get("_liveness_touch")
            if callable(liveness_touch):
                liveness_touch("stream_delta")
            if kind == "tool_call":
                if delta:
                    self._hub.publish(
                        self._session_id,
                        "tool.delta",
                        {"delta": delta, "step": ctx.step},
                        generation=self._generation,
                    )
                return
            if kind != "thinking" and delta:
                ctx.metadata["_streamed_answer_on_call"] = True
            # Buffer candidate text only during narrow exact-value or single-artifact verification.
            if kind != "thinking" and ctx.metadata.get("_pending_verification"):
                return
            ev_name = "thinking.delta" if kind == "thinking" else "text.delta"
            self._hub.publish(
                self._session_id,
                ev_name,
                {"delta": delta, "step": ctx.step},
                generation=self._generation,
            )

        prev_wait_cb = ctx.metadata.get("_on_recovery_wait")

        def _publish_recovery_wait(info: Mapping[str, Any]) -> None:
            self._hub.publish(
                self._session_id,
                "turn.recovery_wait",
                dict(info),
                generation=self._generation,
            )
            if callable(prev_wait_cb):
                prev_wait_cb(info)

        ctx.metadata["_on_recovery_wait"] = _publish_recovery_wait
        with bind_stream_sink(_sink):
            try:
                resp = call_next(ctx)
            except _StoppedStream:
                logger.debug("Suppressed exception", exc_info=True)
                return {}
            finally:
                if prev_wait_cb is None:
                    ctx.metadata.pop("_on_recovery_wait", None)
                else:
                    ctx.metadata["_on_recovery_wait"] = prev_wait_cb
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
            if content and not resp.get("tool_calls") and not ctx.metadata.get("_pending_verification"):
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
        # Bind nested delegate operations exactly like direct calls without granting
        # the rest of the tool bridge a supervised browser or scheduler context.
        worker_tools = {"delegate_task", "delegate_status", "message_subagent", "dispatch_autonomous_work"}
        nested_worker = tool_name == "tool_call" and extract_tool_call(arguments)[0] in worker_tools
        try:
            with live_events.tool_call(call_id):
                if nested_worker or tool_name in worker_tools or tool_name in {
                    "supervised_browser",
                    "propose_scheduled_job",
                    "propose_work_plan",
                    "list_scheduled_jobs",
                    "manage_scheduled_job",
                }:
                    token = _TRUSTED_SUPERVISED_SESSION.set(self._session_id)
                    workers_token = _TURN_WORKERS.set(self._turn_workers)
                    try:
                        res = call_next(tool_name, arguments)
                    finally:
                        _TURN_WORKERS.reset(workers_token)
                        _TRUSTED_SUPERVISED_SESSION.reset(token)
                else:
                    res = call_next(tool_name, arguments)
        except BaseException as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            err_text = redact_text(f"{type(exc).__name__}: {exc}")[:1000]
            try:
                self._hub.publish(
                    self._session_id,
                    "tool.failed",
                    {
                        "call_id": call_id,
                        "tool": tool_name,
                        "ok": False,
                        "output": "",
                        "error": err_text,
                        "duration_ms": duration_ms,
                        "step": ctx.step,
                        "unconfirmed": True,
                    },
                    generation=self._generation,
                )
            except Exception:
                logger.debug("Suppressed tool.failed publish error", exc_info=True)
            if self._global_bus is not None:
                try:
                    self._global_bus.publish(
                        "office.tool_finished",
                        {
                            "session_id": self._session_id,
                            "call_id": call_id,
                            "tool": tool_name,
                            "ok": False,
                            "duration_ms": duration_ms,
                        },
                    )
                except Exception:
                    logger.debug("Suppressed office.tool_finished publish error", exc_info=True)
            raise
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


_MUTATING_FILE_TOOLS = frozenset({"write_file", "edit_file", "apply_patch", "delete_file"})
_MAX_DIFF_CAPTURE_BYTES = 256 * 1024


class _CheckpointDiffMiddleware:
    """Lazily captures a shadow-git workspace checkpoint on first file mutation per turn and tracks TurnDiffTracker."""

    def __init__(
        self,
        *,
        session_id: str,
        workspace: Path,
        shadow_store: Any,
        turn_diff: Any,
        checkpoint_manager: Any = None,
    ) -> None:
        self._session_id = session_id
        self._workspace = workspace.expanduser().resolve()
        self._shadow_store = shadow_store
        self._turn_diff = turn_diff
        self._checkpoint_manager = checkpoint_manager
        self._snapshotted = False
        self.last_checkpoint_id: str | None = None

    def _resolve_target(self, arguments: Mapping[str, Any]) -> tuple[Path | None, str]:
        raw = str(arguments.get("path") or arguments.get("file_path") or arguments.get("target") or "").strip()
        if not raw:
            return None, ""
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = (self._workspace / p).resolve()
        else:
            p = p.resolve()
        try:
            rel = str(p.relative_to(self._workspace))
        except ValueError:
            rel = str(p)
        return p, rel

    @staticmethod
    def _read_text_bounded(path: Path | None) -> str | None:
        if path is None or not path.is_file():
            return None
        try:
            if path.stat().st_size > _MAX_DIFF_CAPTURE_BYTES:
                return None
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            logger.debug("Suppressed exception", exc_info=True)
            return None

    def on_model_call(self, ctx: TurnContext, call_next: Any) -> Mapping[str, Any]:
        return call_next(ctx)

    def on_tool_call(self, ctx: TurnContext, tool_name: str, arguments: Mapping[str, Any], call_next: Any) -> Any:
        if tool_name not in _MUTATING_FILE_TOOLS:
            return call_next(tool_name, arguments)

        if not self._snapshotted and self._workspace.is_dir():
            self._snapshotted = True
            label = f"turn:{self._session_id}:step{ctx.step}"
            try:
                cp = self._shadow_store.snapshot(self._workspace, label=label)
                self.last_checkpoint_id = getattr(cp, "checkpoint_id", None)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
            if self._checkpoint_manager is not None:
                try:
                    self._checkpoint_manager.ensure_checkpoint(self._workspace, reason=label)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)

        target_path, rel_path = self._resolve_target(arguments)
        before_text = self._read_text_bounded(target_path) if target_path is not None else None
        result = call_next(tool_name, arguments)
        if getattr(result, "ok", False) and target_path is not None and rel_path:
            after_text = self._read_text_bounded(target_path)
            if before_text != after_text:
                try:
                    self._turn_diff.record_edit(rel_path, before=before_text, after=after_text)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
        return result


__all__ = ['_CheckpointDiffMiddleware', '_SseLoopMiddleware', '_StoppedStream', '_TRUSTED_SUPERVISED_SESSION']

"""Backend protocol and Jaeger Gateway HTTP/SSE bridge for the ACP server."""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import os
import socket
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

from .server_store import AcpSessionRecord
from .server_types import (
    INTERNAL_ERROR,
    VALID_STOP_REASONS,
    JsonRpcError,
    PermissionDecision,
    agent_message_chunk,
    agent_thought_chunk,
    diff_tool_content,
    plan_event,
    text_tool_content,
    tool_call_event,
    tool_call_update_event,
    tool_location,
)

logger = logging.getLogger(__name__)

EmitUpdateFn = Callable[[dict[str, Any]], Awaitable[None]]
RequestPermissionFn = Callable[
    [dict[str, Any], list[dict[str, Any]] | None],
    Awaitable[PermissionDecision],
]
ReadFileFn = Callable[[str, int | None, int | None], Awaitable[str]]
WriteFileFn = Callable[[str, str], Awaitable[None]]


@dataclass
class PromptContext:
    """Turn-scoped callbacks and cancellation state passed to an AcpAgentBackend."""

    session: AcpSessionRecord
    prompt_text: str
    prompt_blocks: list[dict[str, Any]]
    cancel_event: asyncio.Event
    emit_update: EmitUpdateFn
    request_permission: RequestPermissionFn
    read_client_file: ReadFileFn
    write_client_file: WriteFileFn
    client_can_read_fs: bool = False
    client_can_write_fs: bool = False


class AcpAgentBackend(Protocol):
    """Pluggable backend that executes a single ACP session/prompt turn."""

    async def run_prompt(self, ctx: PromptContext) -> str:
        """Stream updates through ctx.emit_update and return an ACP StopReason."""
        ...


class _PromptStream:
    """Own the SSE connection of exactly one prompt; closing it never affects other prompts."""

    def __init__(self) -> None:
        self.closed = threading.Event()
        self._lock = threading.Lock()
        self._conn: http.client.HTTPConnection | None = None
        self._sock: Any = None
        self._interrupted = False

    def attach(self, conn: http.client.HTTPConnection) -> bool:
        """Register the connection; return False if this prompt already closed."""
        with self._lock:
            if self.closed.is_set():
                return False
            self._conn = conn
            return True

    def remember_socket(self) -> None:
        """Keep the socket, which HTTPConnection may detach for a closing response."""
        with self._lock:
            if self._conn is not None and self._conn.sock is not None:
                self._sock = self._conn.sock
            if self.closed.is_set():
                self._interrupt_locked()

    def _interrupt_locked(self) -> None:
        if self._interrupted or self._sock is None:
            return
        self._interrupted = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError as exc:
            logger.debug("SSE socket shutdown: %s", exc)

    def interrupt(self) -> None:
        """Idempotently unblock this prompt's reader. The reader thread closes the connection."""
        with self._lock:
            self.closed.set()
            self._interrupt_locked()

    def release(self, conn: http.client.HTTPConnection) -> None:
        """Close and forget this prompt's connection once the reader has finished."""
        with self._lock:
            self._conn = None
            self._sock = None
            try:
                conn.close()
            except (OSError, AttributeError, ValueError) as exc:
                logger.debug("Error while closing gateway connection: %s", exc)
            finally:
                self.closed.set()


class GatewayAcpBackend:
    """Talks to a local Jaeger Gateway over HTTP/SSE without importing jaeger_gateway."""

    def __init__(
        self,
        *,
        gateway_url: str | None = None,
        token: str | None = None,
        request_timeout: float = 30.0,
        stream_timeout: float = 300.0,
    ) -> None:
        raw_url = gateway_url or os.environ.get("JAEGER_GATEWAY_URL") or "http://127.0.0.1:33418"
        self.gateway_url = raw_url.rstrip("/")
        self._token = token if token is not None else os.environ.get("JAEGER_GATEWAY_TOKEN")
        self._request_timeout = float(request_timeout)
        self._stream_timeout = float(stream_timeout)

    def _headers(self, *, accept: str = "application/json") -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": accept,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _open_connection(self, timeout: float) -> tuple[http.client.HTTPConnection, str]:
        parsed = urlparse(self.gateway_url)
        host = parsed.hostname or "127.0.0.1"
        if parsed.scheme == "https":
            port = parsed.port or 443
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                host, port, timeout=timeout
            )
        else:
            port = parsed.port or 33418
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        base_path = parsed.path.rstrip("/")
        return conn, base_path

    def _post_json_sync(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        conn, base_path = self._open_connection(self._request_timeout)
        try:
            payload = json.dumps(body).encode("utf-8")
            conn.request("POST", f"{base_path}{path}", body=payload, headers=self._headers())
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 400:
                raise JsonRpcError(
                    INTERNAL_ERROR,
                    f"Jaeger gateway HTTP {resp.status} on {path}",
                )
            data = json.loads(raw) if raw.strip() else {}
            return data if isinstance(data, dict) else {}
        except OSError as exc:
            raise JsonRpcError(
                INTERNAL_ERROR,
                f"Failed to reach Jaeger gateway at {self.gateway_url}: {exc}",
            ) from exc
        except json.JSONDecodeError as exc:
            raise JsonRpcError(
                INTERNAL_ERROR,
                f"Invalid JSON from Jaeger gateway on {path}: {exc.msg}",
            ) from exc
        finally:
            conn.close()

    async def _ensure_gateway_session(self, session: AcpSessionRecord) -> str:
        if session.gateway_session_id:
            return session.gateway_session_id
        data = await asyncio.to_thread(
            self._post_json_sync,
            "/v1/sessions",
            {"title": "Jaeger ACP", "workspace": session.cwd},
        )
        nested = data.get("session")
        gw_sid = ""
        if isinstance(nested, dict):
            gw_sid = str(nested.get("session_id") or nested.get("id") or "")
        if not gw_sid:
            gw_sid = str(data.get("session_id") or data.get("id") or "")
        if not gw_sid:
            raise JsonRpcError(INTERNAL_ERROR, "Jaeger gateway returned no session_id")
        session.gateway_session_id = gw_sid
        return gw_sid

    async def _resolve_approval(
        self,
        approval_id: str,
        decision: PermissionDecision,
        *,
        execution_generation: int | None = None,
    ) -> None:
        # The gateway stores an approval as approved only for decision values in
        # approve/approved/allow/allow_session/session/allow_always/always/yes
        # (event_journal_repo.resolve_approval). "allow_once" is not in that set,
        # so a one-time allow is sent as "allow".
        if decision.allowed and not decision.cancelled:
            if decision.kind == "allow_always":
                body: dict[str, Any] = {"decision": "allow_always", "always": True}
            else:
                body = {"decision": "allow"}
        else:
            body = {"decision": "deny"}
        if execution_generation is not None:
            body["execution_generation"] = execution_generation
        try:
            await asyncio.to_thread(
                self._post_json_sync,
                f"/v1/approvals/{approval_id}/resolve",
                body,
            )
        except JsonRpcError as exc:
            logger.warning("Failed to resolve gateway approval %s: %s", approval_id, exc.message)

    async def _cancel_gateway_session(self, gw_sid: str) -> None:
        try:
            await asyncio.to_thread(
                self._post_json_sync,
                f"/v1/sessions/{gw_sid}/cancel",
                {},
            )
        except JsonRpcError as exc:
            logger.warning("Gateway cancel failed for %s: %s", gw_sid, exc.message)

    def _snapshot_cursor_sync(self, gw_sid: str) -> int:
        """Return the latest session event seq via GET /events?after_seq=0&once=1."""
        conn, base_path = self._open_connection(self._request_timeout)
        try:
            conn.request(
                "GET",
                f"{base_path}/v1/sessions/{gw_sid}/events?after_seq=0&once=1",
                headers=self._headers(accept="text/event-stream"),
            )
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 400:
                raise JsonRpcError(
                    INTERNAL_ERROR,
                    f"Jaeger gateway HTTP {resp.status} on events snapshot",
                )
            cursor = 0
            for line in raw.splitlines():
                if line.startswith("id:"):
                    try:
                        cursor = max(cursor, int(line[3:].strip()))
                    except ValueError:
                        logger.warning("Ignoring non-integer SSE id %r", line)
            return cursor
        except OSError as exc:
            raise JsonRpcError(
                INTERNAL_ERROR,
                f"Failed to snapshot Jaeger gateway events at {self.gateway_url}: {exc}",
            ) from exc
        finally:
            conn.close()

    def _submit_run_sync(self, gw_sid: str, prompt_text: str) -> str:
        data = self._post_json_sync(
            f"/v1/sessions/{gw_sid}/runs",
            {"prompt": prompt_text},
        )
        return str(data.get("request_id") or "")

    @staticmethod
    def _watch_cancel(
        cancel_event: asyncio.Event,
        stop_watch: threading.Event,
        stream: _PromptStream,
    ) -> None:
        """Interrupt only this prompt's SSE socket as soon as it is cancelled."""
        while not stop_watch.wait(0.05):
            if cancel_event.is_set():
                stream.interrupt()
                return

    def _stream_events_sync(
        self,
        gw_sid: str,
        cursor: int,
        request_id: str,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue[dict[str, Any] | None],
        cancel_event: asyncio.Event,
        stream: _PromptStream,
    ) -> None:
        conn, base_path = self._open_connection(self._stream_timeout)
        try:
            if cancel_event.is_set() or not stream.attach(conn):
                return
            conn.request(
                "GET",
                f"{base_path}/v1/sessions/{gw_sid}/events?after_seq={int(cursor)}",
                headers=self._headers(accept="text/event-stream"),
            )
            stream.remember_socket()
            resp = conn.getresponse()
            if resp.status >= 400:
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    {"type": "_error", "message": f"Gateway HTTP {resp.status} on events"},
                )
                return
            event_name = ""
            while not cancel_event.is_set() and not stream.closed.is_set():
                raw_line = resp.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                    continue
                if not line.startswith("data:"):
                    if not line:
                        event_name = ""
                    continue
                data_str = line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    parsed = json.loads(data_str)
                except json.JSONDecodeError as exc:
                    logger.warning("Ignoring malformed SSE JSON frame: %s", exc.msg)
                    continue
                if not isinstance(parsed, dict):
                    continue
                if event_name and "type" not in parsed:
                    parsed["type"] = event_name
                event_rid = parsed.get("request_id")
                if request_id and event_rid is not None and str(event_rid) != request_id:
                    continue
                loop.call_soon_threadsafe(queue.put_nowait, parsed)
        except (OSError, ValueError, AttributeError, http.client.HTTPException) as exc:
            # Closing the socket from the cancel watcher unblocks readline; the
            # chunked decoder may then raise while the connection tears down.
            if not cancel_event.is_set() and not stream.closed.is_set():
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    {"type": "_error", "message": f"Gateway stream error: {exc}"},
                )
        finally:
            stream.release(conn)
            loop.call_soon_threadsafe(queue.put_nowait, None)

    async def run_prompt(self, ctx: PromptContext) -> str:
        gw_sid = await self._ensure_gateway_session(ctx.session)
        if ctx.cancel_event.is_set():
            return "cancelled"
        cursor = await asyncio.to_thread(self._snapshot_cursor_sync, gw_sid)
        request_id = await asyncio.to_thread(self._submit_run_sync, gw_sid, ctx.prompt_text)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        stream = _PromptStream()
        stream_task = asyncio.create_task(
            asyncio.to_thread(
                self._stream_events_sync,
                gw_sid,
                cursor,
                request_id,
                loop,
                queue,
                ctx.cancel_event,
                stream,
            )
        )
        stop_watch = threading.Event()
        watcher = threading.Thread(
            target=self._watch_cancel,
            args=(ctx.cancel_event, stop_watch, stream),
            name="jaeger-acp-cancel-watch",
            daemon=True,
        )
        watcher.start()
        stop_reason = "end_turn"
        saw_terminal = False
        try:
            cancel_wait = asyncio.create_task(ctx.cancel_event.wait())
            try:
                while True:
                    if ctx.cancel_event.is_set():
                        stop_reason = "cancelled"
                        break
                    get_task = asyncio.create_task(queue.get())
                    done, _ = await asyncio.wait(
                        {get_task, cancel_wait},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if cancel_wait in done and get_task not in done:
                        get_task.cancel()
                        await asyncio.gather(get_task, return_exceptions=True)
                        stop_reason = "cancelled"
                        break
                    event = get_task.result()
                    if event is None:
                        break
                    stop_override = await self._handle_sse_event(ctx, event)
                    if stop_override is not None:
                        stop_reason = stop_override
                        saw_terminal = True
                        break
            finally:
                cancel_wait.cancel()
                await asyncio.gather(cancel_wait, return_exceptions=True)
        finally:
            stream.interrupt()
            if ctx.cancel_event.is_set() or stop_reason == "cancelled":
                await self._cancel_gateway_session(gw_sid)
            try:
                await asyncio.wait_for(asyncio.shield(stream_task), timeout=2.0)
            except TimeoutError:
                logger.warning("Gateway event reader did not exit within 2s after close")
            stop_watch.set()
            await asyncio.to_thread(watcher.join, 1.0)

        if ctx.cancel_event.is_set():
            return "cancelled"
        if not saw_terminal and stop_reason == "end_turn":
            raise JsonRpcError(INTERNAL_ERROR, "Jaeger gateway event stream ended before the run finished")
        return stop_reason if stop_reason in VALID_STOP_REASONS else "end_turn"

    async def _handle_sse_event(
        self,
        ctx: PromptContext,
        event: dict[str, Any],
    ) -> str | None:
        etype = str(event.get("type") or event.get("event") or "")
        if etype == "_error":
            raise JsonRpcError(INTERNAL_ERROR, str(event.get("message", "Gateway error")))
        if etype in ("text.delta", "message.delta"):
            delta = str(event.get("delta") or event.get("text") or "")
            if delta:
                await ctx.emit_update(agent_message_chunk(delta))
            return None
        if etype in ("thought.delta", "reasoning.delta"):
            delta = str(event.get("delta") or event.get("text") or "")
            if delta:
                await ctx.emit_update(agent_thought_chunk(delta))
            return None
        if etype in ("tool.call", "tool.started"):
            await self._emit_tool_start(ctx, event)
            return None
        if etype in ("tool.result", "tool.completed", "tool.failed"):
            await self._emit_tool_finish(ctx, event, failed=(etype == "tool.failed"))
            return None
        if etype == "plan.updated" and isinstance(event.get("entries"), list):
            await ctx.emit_update(plan_event(event["entries"]))
            return None
        if etype == "approval.requested":
            await self._handle_approval_event(ctx, event)
            return None
        if etype == "run.completed":
            reason = str(event.get("stop_reason") or "end_turn")
            return reason if reason in VALID_STOP_REASONS else "end_turn"
        if etype == "run.cancelled":
            return "cancelled"
        if etype == "run.failed":
            msg = str(event.get("error") or event.get("message") or "Run failed")
            await ctx.emit_update(agent_message_chunk(f"\n[Error: {msg}]"))
            return "refusal"
        return None

    async def _emit_tool_start(self, ctx: PromptContext, event: dict[str, Any]) -> None:
        tc_id = str(event.get("tool_call_id") or event.get("call_id") or event.get("id") or "tool_1")
        title = str(event.get("title") or event.get("tool") or event.get("name") or "Tool call")
        kind = str(event.get("kind") or "other")
        locations = (
            [tool_location(str(event["path"]), event.get("line"))]
            if event.get("path")
            else None
        )
        await ctx.emit_update(
            tool_call_event(
                tc_id,
                title,
                kind=kind,
                status="in_progress",
                locations=locations,
                raw_input=event.get("args"),
            )
        )

    async def _emit_tool_finish(
        self,
        ctx: PromptContext,
        event: dict[str, Any],
        *,
        failed: bool,
    ) -> None:
        tc_id = str(event.get("tool_call_id") or event.get("call_id") or event.get("id") or "tool_1")
        content_items: list[dict[str, Any]] = []
        if event.get("path") and event.get("new_text") is not None:
            content_items.append(
                diff_tool_content(
                    str(event["path"]),
                    str(event["new_text"]),
                    str(event["old_text"]) if event.get("old_text") is not None else None,
                )
            )
        elif isinstance(event.get("file_change"), dict) and event["file_change"].get("diff") is not None:
            change = event["file_change"]
            content_items.append(text_tool_content(str(change["diff"])))
        elif event.get("output") is not None:
            content_items.append(text_tool_content(str(event["output"])))
        await ctx.emit_update(
            tool_call_update_event(
                tc_id,
                status="failed" if failed else "completed",
                content=content_items or None,
                raw_output=event.get("output"),
            )
        )

    async def _handle_approval_event(self, ctx: PromptContext, event: dict[str, Any]) -> None:
        approval_id = str(event.get("approval_id") or event.get("id") or "")
        tc_id = str(event.get("tool_call_id") or event.get("call_id") or approval_id or "approval_1")
        title = str(
            event.get("title")
            or event.get("tool")
            or event.get("tool_name")
            or "Approve tool execution"
        )
        tc_update = {
            "toolCallId": tc_id,
            "title": title,
            "kind": str(event.get("kind") or "execute"),
            "status": "pending",
        }
        decision = await ctx.request_permission(tc_update, None)
        if approval_id:
            raw_gen = event.get("execution_generation")
            gen = raw_gen if type(raw_gen) is int else None
            await self._resolve_approval(approval_id, decision, execution_generation=gen)

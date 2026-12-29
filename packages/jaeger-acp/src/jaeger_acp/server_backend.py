"""Backend protocol and Jaeger Gateway HTTP/SSE bridge for the ACP server."""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import os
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
            {"workspace": session.cwd, "workspace_folder": session.cwd},
        )
        gw_sid = str(data.get("session_id") or data.get("id") or "")
        if not gw_sid:
            raise JsonRpcError(INTERNAL_ERROR, "Jaeger gateway returned no session_id")
        session.gateway_session_id = gw_sid
        return gw_sid

    async def _resolve_approval(self, approval_id: str, decision: PermissionDecision) -> None:
        allow = bool(decision.allowed and not decision.cancelled)
        try:
            await asyncio.to_thread(
                self._post_json_sync,
                f"/v1/approvals/{approval_id}/resolve",
                {"allow": allow, "approve": allow},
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

    def _stream_run_sync(
        self,
        gw_sid: str,
        prompt_text: str,
        mode_id: str,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue[dict[str, Any] | None],
        cancel_event: asyncio.Event,
    ) -> None:
        conn, base_path = self._open_connection(self._stream_timeout)
        try:
            payload = json.dumps({"message": prompt_text, "mode": mode_id}).encode("utf-8")
            conn.request(
                "POST",
                f"{base_path}/v1/sessions/{gw_sid}/runs",
                body=payload,
                headers=self._headers(accept="text/event-stream"),
            )
            resp = conn.getresponse()
            if resp.status >= 400:
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    {"type": "_error", "message": f"Gateway HTTP {resp.status}"},
                )
                return
            event_name = ""
            while not cancel_event.is_set():
                raw_line = resp.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        parsed = json.loads(data_str)
                    except json.JSONDecodeError as exc:
                        logger.warning("Ignoring malformed SSE JSON frame: %s", exc.msg)
                        continue
                    if isinstance(parsed, dict):
                        if event_name and "type" not in parsed:
                            parsed["type"] = event_name
                        loop.call_soon_threadsafe(queue.put_nowait, parsed)
        except OSError as exc:
            loop.call_soon_threadsafe(
                queue.put_nowait,
                {"type": "_error", "message": f"Gateway stream error: {exc}"},
            )
        finally:
            conn.close()
            loop.call_soon_threadsafe(queue.put_nowait, None)

    async def run_prompt(self, ctx: PromptContext) -> str:
        gw_sid = await self._ensure_gateway_session(ctx.session)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        stream_task = asyncio.create_task(
            asyncio.to_thread(
                self._stream_run_sync,
                gw_sid,
                ctx.prompt_text,
                ctx.session.mode_id,
                loop,
                queue,
                ctx.cancel_event,
            )
        )
        stop_reason = "end_turn"
        try:
            cancel_wait = asyncio.create_task(ctx.cancel_event.wait())
            try:
                while True:
                    if ctx.cancel_event.is_set():
                        await self._cancel_gateway_session(gw_sid)
                        stop_reason = "cancelled"
                        break
                    get_task = asyncio.create_task(queue.get())
                    done, _ = await asyncio.wait(
                        {get_task, cancel_wait},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if cancel_wait in done:
                        get_task.cancel()
                        await asyncio.gather(get_task, return_exceptions=True)
                        await self._cancel_gateway_session(gw_sid)
                        stop_reason = "cancelled"
                        break
                    event = get_task.result()
                    if event is None:
                        break
                    stop_override = await self._handle_sse_event(ctx, event)
                    if stop_override is not None:
                        stop_reason = stop_override
                        break
            finally:
                cancel_wait.cancel()
                await asyncio.gather(cancel_wait, return_exceptions=True)
        finally:
            await asyncio.gather(stream_task, return_exceptions=True)

        if ctx.cancel_event.is_set():
            return "cancelled"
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
        tc_id = str(event.get("tool_call_id") or event.get("id") or "tool_1")
        title = str(event.get("title") or event.get("name") or "Tool call")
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
        tc_id = str(event.get("tool_call_id") or event.get("id") or "tool_1")
        content_items: list[dict[str, Any]] = []
        if event.get("path") and event.get("new_text") is not None:
            content_items.append(
                diff_tool_content(
                    str(event["path"]),
                    str(event["new_text"]),
                    str(event["old_text"]) if event.get("old_text") is not None else None,
                )
            )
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
        tc_id = str(event.get("tool_call_id") or approval_id or "approval_1")
        title = str(event.get("title") or event.get("tool") or "Approve tool execution")
        tc_update = {
            "toolCallId": tc_id,
            "title": title,
            "kind": str(event.get("kind") or "execute"),
            "status": "pending",
        }
        decision = await ctx.request_permission(tc_update, None)
        if approval_id:
            await self._resolve_approval(approval_id, decision)

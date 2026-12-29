"""Bidirectional async newline-delimited JSON-RPC 2.0 stdio transport for ACP."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .server_types import (
    INTERNAL_ERROR,
    INVALID_REQUEST,
    PARSE_ERROR,
    JsonRpcError,
)

logger = logging.getLogger(__name__)

RequestHandler = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
NotificationHandler = Callable[[str, dict[str, Any]], Awaitable[None]]


class StdioJsonRpcTransport:
    """Line-delimited JSON-RPC 2.0 transport supporting concurrent client/agent requests."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        on_request: RequestHandler,
        on_notification: NotificationHandler,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._on_request = on_request
        self._on_notification = on_notification
        self._write_lock = asyncio.Lock()
        self._next_id = 1
        self._pending_outgoing: dict[int | str, asyncio.Future[Any]] = {}
        self._inflight_tasks: set[asyncio.Task[None]] = set()
        self._closed = False

    async def send_message(self, payload: dict[str, Any]) -> None:
        if self._closed:
            return
        raw = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode(
            "utf-8"
        )
        async with self._write_lock:
            self._writer.write(raw)
            await self._writer.drain()

    async def send_notification(self, method: str, params: dict[str, Any]) -> None:
        await self.send_message({"jsonrpc": "2.0", "method": method, "params": params})

    async def send_request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float = 120.0,
    ) -> Any:
        loop = asyncio.get_running_loop()
        req_id = self._next_id
        self._next_id += 1
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending_outgoing[req_id] = fut
        try:
            await self.send_message(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            )
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_outgoing.pop(req_id, None)

    async def serve(self) -> None:
        """Read NDJSON frames until EOF, dispatching requests concurrently."""
        try:
            while not self._closed:
                line = await self._reader.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                await self._handle_line(text)
            if self._inflight_tasks:
                await asyncio.gather(*list(self._inflight_tasks), return_exceptions=True)
        finally:
            await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for fut in list(self._pending_outgoing.values()):
            if not fut.done():
                fut.set_exception(
                    JsonRpcError(INTERNAL_ERROR, "ACP transport closed before response")
                )
        self._pending_outgoing.clear()
        if self._inflight_tasks:
            tasks = list(self._inflight_tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._inflight_tasks.clear()

    async def _handle_line(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except json.JSONDecodeError as exc:
            await self._send_error(None, PARSE_ERROR, f"Parse error: {exc.msg}")
            return

        if not isinstance(msg, dict):
            await self._send_error(None, INVALID_REQUEST, "JSON-RPC message must be an object")
            return

        if msg.get("jsonrpc") != "2.0":
            req_id = msg.get("id") if isinstance(msg.get("id"), (int, str)) else None
            await self._send_error(req_id, INVALID_REQUEST, "Missing or invalid jsonrpc version")
            return

        has_method = "method" in msg
        has_id = "id" in msg

        if not has_method and has_id:
            self._resolve_outgoing(msg)
            return

        method = msg.get("method")
        if not isinstance(method, str) or not method:
            req_id = msg.get("id") if isinstance(msg.get("id"), (int, str)) else None
            await self._send_error(req_id, INVALID_REQUEST, "Request method must be a non-empty string")
            return

        params = msg.get("params")
        if params is None:
            params_dict: dict[str, Any] = {}
        elif isinstance(params, dict):
            params_dict = params
        else:
            req_id = msg.get("id") if has_id else None
            await self._send_error(req_id, INVALID_REQUEST, "Params must be a JSON object")
            return

        if has_id:
            req_id = msg["id"]
            if not isinstance(req_id, (int, str)) or isinstance(req_id, bool):
                await self._send_error(None, INVALID_REQUEST, "Request id must be a string or integer")
                return
            self._spawn(self._dispatch_request(req_id, method, params_dict))
        else:
            self._spawn(self._dispatch_notification(method, params_dict))

    def _resolve_outgoing(self, msg: dict[str, Any]) -> None:
        req_id = msg.get("id")
        fut = self._pending_outgoing.get(req_id) if isinstance(req_id, (int, str)) else None
        if fut is None or fut.done():
            return
        if "error" in msg and msg["error"] is not None:
            err = msg["error"]
            if isinstance(err, dict):
                code = int(err.get("code", INTERNAL_ERROR))
                message = str(err.get("message", "Client returned error"))
                fut.set_exception(JsonRpcError(code, message, err.get("data")))
            else:
                fut.set_exception(JsonRpcError(INTERNAL_ERROR, str(err)))
            return
        fut.set_result(msg.get("result"))

    def _spawn(self, coro: Awaitable[None]) -> None:
        task: asyncio.Task[None] = asyncio.create_task(coro)
        self._inflight_tasks.add(task)
        task.add_done_callback(self._inflight_tasks.discard)

    async def _dispatch_request(
        self,
        req_id: int | str,
        method: str,
        params: dict[str, Any],
    ) -> None:
        try:
            result = await self._on_request(method, params)
        except JsonRpcError as exc:
            await self._send_error(req_id, exc.code, exc.message, exc.data)
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Unhandled error in ACP request %s", method)
            await self._send_error(req_id, INTERNAL_ERROR, f"Internal error: {exc}")
            return
        await self.send_message({"jsonrpc": "2.0", "id": req_id, "result": result})

    async def _dispatch_notification(self, method: str, params: dict[str, Any]) -> None:
        try:
            await self._on_notification(method, params)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unhandled error in ACP notification %s", method)

    async def _send_error(
        self,
        req_id: int | str | None,
        code: int,
        message: str,
        data: Any = None,
    ) -> None:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        await self.send_message({"jsonrpc": "2.0", "id": req_id, "error": err})

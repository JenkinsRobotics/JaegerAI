"""Spec-conformant Agent Client Protocol (ACP v1) stdio JSON-RPC 2.0 server."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .server_backend import AcpAgentBackend, GatewayAcpBackend, PromptContext
from .server_store import AcpSessionRecord, AcpSessionStore
from .server_transport import StdioJsonRpcTransport
from .server_types import (
    ACP_PROTOCOL_VERSION,
    AUTH_REQUIRED,
    DEFAULT_AVAILABLE_COMMANDS,
    DEFAULT_SESSION_MODES,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    RESOURCE_NOT_FOUND,
    VALID_STOP_REASONS,
    JsonRpcError,
    PermissionDecision,
    available_commands_event,
    current_mode_event,
    default_permission_options,
    extract_prompt_text,
    user_message_chunk,
)

logger = logging.getLogger(__name__)

_MODE_IDS = frozenset(mode["id"] for mode in DEFAULT_SESSION_MODES)


class JaegerAcpServer:
    """ACP v1 agent server exposing Jaeger to Zed, JetBrains, VS Code, and other ACP clients."""

    def __init__(
        self,
        *,
        backend: AcpAgentBackend | None = None,
        store: AcpSessionStore | None = None,
        agent_version: str = "0.1.0",
        auth_methods: Sequence[Mapping[str, Any]] = (),
        require_auth: bool = False,
        available_commands: Sequence[Mapping[str, Any]] = DEFAULT_AVAILABLE_COMMANDS,
    ) -> None:
        self._backend: AcpAgentBackend = backend or GatewayAcpBackend()
        self._store: AcpSessionStore = store or AcpSessionStore()
        self._agent_version = agent_version
        self._auth_methods = [dict(m) for m in auth_methods]
        self._require_auth = bool(require_auth and self._auth_methods)
        self._authenticated = not self._require_auth
        self._available_commands = [dict(c) for c in available_commands]
        self._initialized = False
        self._client_capabilities: dict[str, Any] = {}
        self._client_info: dict[str, Any] = {}
        self._transport: StdioJsonRpcTransport | None = None
        self._active_cancels: dict[str, asyncio.Event] = {}
        self._background_tasks: set[asyncio.Task[None]] = set()

    @property
    def client_can_read_fs(self) -> bool:
        fs = self._client_capabilities.get("fs")
        return isinstance(fs, dict) and bool(fs.get("readTextFile"))

    @property
    def client_can_write_fs(self) -> bool:
        fs = self._client_capabilities.get("fs")
        return isinstance(fs, dict) and bool(fs.get("writeTextFile"))

    async def serve_streams(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Run the ACP JSON-RPC loop over the given async streams until EOF."""
        transport = StdioJsonRpcTransport(
            reader,
            writer,
            on_request=self._handle_request,
            on_notification=self._handle_notification,
        )
        self._transport = transport
        try:
            await transport.serve()
        finally:
            if self._background_tasks:
                tasks = list(self._background_tasks)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                self._background_tasks.clear()
            self._transport = None

    async def _handle_request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            return self._handle_initialize(params)
        if method == "authenticate":
            return self._handle_authenticate(params)
        if method == "session/new":
            self._ensure_ready_for_session()
            return await self._handle_session_new(params)
        if method == "session/load":
            self._ensure_ready_for_session()
            return await self._handle_session_load(params)
        if method == "session/prompt":
            self._ensure_ready_for_session()
            return await self._handle_session_prompt(params)
        if method == "session/set_mode":
            self._ensure_ready_for_session()
            return await self._handle_session_set_mode(params)
        raise JsonRpcError(METHOD_NOT_FOUND, f"Method not found: {method}")

    async def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
        if method == "session/cancel":
            session_id = params.get("sessionId")
            if isinstance(session_id, str) and session_id in self._active_cancels:
                self._active_cancels[session_id].set()
            return
        logger.debug("Ignoring unknown ACP notification: %s", method)

    def _ensure_ready_for_session(self) -> None:
        if not self._initialized:
            raise JsonRpcError(INVALID_REQUEST, "Server must be initialized before session calls")
        if self._require_auth and not self._authenticated:
            raise JsonRpcError(AUTH_REQUIRED, "Authentication required before creating a session")

    def _handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_version = params.get("protocolVersion")
        if not isinstance(raw_version, int) or isinstance(raw_version, bool) or raw_version < 1:
            raise JsonRpcError(INVALID_PARAMS, "protocolVersion must be a positive integer")
        negotiated = min(raw_version, ACP_PROTOCOL_VERSION)
        caps = params.get("clientCapabilities")
        self._client_capabilities = dict(caps) if isinstance(caps, dict) else {}
        info = params.get("clientInfo")
        self._client_info = dict(info) if isinstance(info, dict) else {}
        self._initialized = True
        return {
            "protocolVersion": negotiated,
            "agentCapabilities": {
                "loadSession": True,
                "promptCapabilities": {
                    "image": False,
                    "audio": False,
                    "embeddedContext": True,
                },
                "mcpCapabilities": {
                    "http": False,
                    "sse": False,
                },
            },
            "authMethods": list(self._auth_methods),
            "agentInfo": {
                "name": "jaeger-acp",
                "title": "Jaeger",
                "version": self._agent_version,
            },
        }

    def _handle_authenticate(self, params: dict[str, Any]) -> dict[str, Any]:
        method_id = params.get("methodId")
        if not isinstance(method_id, str) or not method_id:
            raise JsonRpcError(INVALID_PARAMS, "methodId must be a non-empty string")
        known_ids = {str(m.get("id", "")) for m in self._auth_methods}
        if self._auth_methods and method_id not in known_ids:
            raise JsonRpcError(INVALID_PARAMS, f"Unknown authentication methodId: {method_id}")
        self._authenticated = True
        return {}

    async def _handle_session_new(self, params: dict[str, Any]) -> dict[str, Any]:
        cwd = self._validate_cwd(params.get("cwd"))
        mcp_servers = self._validate_mcp_servers(params.get("mcpServers"))
        record = await asyncio.to_thread(
            self._store.create,
            cwd=cwd,
            mcp_servers=mcp_servers,
            mode_id="ask",
        )
        self._schedule_commands_notification(record.session_id)
        return {
            "sessionId": record.session_id,
            "modes": self._mode_state(record.mode_id),
        }

    async def _handle_session_load(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = params.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise JsonRpcError(INVALID_PARAMS, "sessionId must be a non-empty string")
        cwd = self._validate_cwd(params.get("cwd"))
        mcp_servers = self._validate_mcp_servers(params.get("mcpServers"))
        record = await asyncio.to_thread(self._store.get, session_id)
        if record is None:
            raise JsonRpcError(RESOURCE_NOT_FOUND, f"Session not found: {session_id}")
        record.cwd = cwd
        record.mcp_servers = mcp_servers
        await asyncio.to_thread(self._store.save_sync, record)
        for update in list(record.history):
            await self._send_session_update(record.session_id, update)
        self._schedule_commands_notification(record.session_id)
        return {"modes": self._mode_state(record.mode_id)}

    async def _handle_session_set_mode(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = params.get("sessionId")
        mode_id = params.get("modeId")
        if not isinstance(session_id, str) or not session_id:
            raise JsonRpcError(INVALID_PARAMS, "sessionId must be a non-empty string")
        if not isinstance(mode_id, str) or mode_id not in _MODE_IDS:
            raise JsonRpcError(INVALID_PARAMS, f"Unsupported modeId: {mode_id!r}")
        record = await asyncio.to_thread(self._store.get, session_id)
        if record is None:
            raise JsonRpcError(RESOURCE_NOT_FOUND, f"Session not found: {session_id}")
        record.mode_id = mode_id
        await asyncio.to_thread(self._store.save_sync, record)
        await self._send_session_update(session_id, current_mode_event(mode_id))
        return {}

    async def _handle_session_prompt(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = params.get("sessionId")
        prompt_blocks = params.get("prompt")
        if not isinstance(session_id, str) or not session_id:
            raise JsonRpcError(INVALID_PARAMS, "sessionId must be a non-empty string")
        if not isinstance(prompt_blocks, list) or not all(
            isinstance(b, dict) for b in prompt_blocks
        ):
            raise JsonRpcError(INVALID_PARAMS, "prompt must be a list of ContentBlock objects")
        record = await asyncio.to_thread(self._store.get, session_id)
        if record is None:
            raise JsonRpcError(RESOURCE_NOT_FOUND, f"Session not found: {session_id}")
        if session_id in self._active_cancels:
            raise JsonRpcError(INVALID_REQUEST, f"Session {session_id} already has an active prompt")

        prompt_text = extract_prompt_text(prompt_blocks)
        if prompt_text:
            record.history.append(user_message_chunk(prompt_text))

        cancel_event = asyncio.Event()
        self._active_cancels[session_id] = cancel_event

        async def emit_update(update: dict[str, Any]) -> None:
            record.history.append(update)
            await self._send_session_update(session_id, update)

        async def request_permission(
            tool_call: dict[str, Any],
            options: list[dict[str, Any]] | None = None,
        ) -> PermissionDecision:
            return await self._request_permission(record, tool_call, options, cancel_event)

        ctx = PromptContext(
            session=record,
            prompt_text=prompt_text,
            prompt_blocks=list(prompt_blocks),
            cancel_event=cancel_event,
            emit_update=emit_update,
            request_permission=request_permission,
            read_client_file=lambda p, line=None, limit=None: self._read_client_file(
                session_id, p, line=line, limit=limit
            ),
            write_client_file=lambda p, c: self._write_client_file(session_id, p, c),
            client_can_read_fs=self.client_can_read_fs,
            client_can_write_fs=self.client_can_write_fs,
        )

        try:
            stop_reason = await self._backend.run_prompt(ctx)
        finally:
            self._active_cancels.pop(session_id, None)
            await asyncio.to_thread(self._store.save_sync, record)

        if cancel_event.is_set():
            stop_reason = "cancelled"
        elif stop_reason not in VALID_STOP_REASONS:
            stop_reason = "end_turn"
        return {"stopReason": stop_reason}

    async def _request_permission(
        self,
        record: AcpSessionRecord,
        tool_call: dict[str, Any],
        options: list[dict[str, Any]] | None,
        cancel_event: asyncio.Event,
    ) -> PermissionDecision:
        if cancel_event.is_set():
            return PermissionDecision(allowed=False, cancelled=True)
        tool_key = str(tool_call.get("title") or tool_call.get("kind") or "tool")
        if tool_key in record.allowed_tools:
            return PermissionDecision(allowed=True, option_id="allow_always", kind="allow_always")
        if tool_key in record.rejected_tools:
            return PermissionDecision(allowed=False, option_id="reject_always", kind="reject_always")

        opts = options if options is not None else default_permission_options()
        if self._transport is None:
            raise JsonRpcError(INVALID_REQUEST, "Transport is not connected")
        resp = await self._transport.send_request(
            "session/request_permission",
            {
                "sessionId": record.session_id,
                "toolCall": tool_call,
                "options": opts,
            },
        )
        return self._interpret_permission_response(record, tool_key, opts, resp)

    def _interpret_permission_response(
        self,
        record: AcpSessionRecord,
        tool_key: str,
        options: list[dict[str, Any]],
        resp: Any,
    ) -> PermissionDecision:
        if not isinstance(resp, dict):
            return PermissionDecision(allowed=False, cancelled=True)
        outcome = resp.get("outcome")
        if not isinstance(outcome, dict):
            return PermissionDecision(allowed=False, cancelled=True)
        if outcome.get("outcome") == "cancelled":
            return PermissionDecision(allowed=False, cancelled=True)
        if outcome.get("outcome") != "selected":
            return PermissionDecision(allowed=False, cancelled=True)
        selected_id = str(outcome.get("optionId") or "")
        kind_by_id = {str(o.get("optionId")): str(o.get("kind")) for o in options}
        kind = kind_by_id.get(selected_id)
        if kind == "allow_always":
            record.allowed_tools.add(tool_key)
            return PermissionDecision(allowed=True, option_id=selected_id, kind=kind)
        if kind == "allow_once":
            return PermissionDecision(allowed=True, option_id=selected_id, kind=kind)
        if kind == "reject_always":
            record.rejected_tools.add(tool_key)
            return PermissionDecision(allowed=False, option_id=selected_id, kind=kind)
        return PermissionDecision(allowed=False, option_id=selected_id, kind=kind or "reject_once")

    async def _read_client_file(
        self,
        session_id: str,
        path: str,
        *,
        line: int | None = None,
        limit: int | None = None,
    ) -> str:
        if not self.client_can_read_fs or self._transport is None:
            raise JsonRpcError(INVALID_REQUEST, "Client did not advertise fs.readTextFile")
        params: dict[str, Any] = {"sessionId": session_id, "path": path}
        if line is not None:
            params["line"] = int(line)
        if limit is not None:
            params["limit"] = int(limit)
        resp = await self._transport.send_request("fs/read_text_file", params)
        if not isinstance(resp, dict) or not isinstance(resp.get("content"), str):
            raise JsonRpcError(INVALID_REQUEST, "Invalid fs/read_text_file response from client")
        return resp["content"]

    async def _write_client_file(self, session_id: str, path: str, content: str) -> None:
        if not self.client_can_write_fs or self._transport is None:
            raise JsonRpcError(INVALID_REQUEST, "Client did not advertise fs.writeTextFile")
        await self._transport.send_request(
            "fs/write_text_file",
            {"sessionId": session_id, "path": path, "content": content},
        )

    async def _send_session_update(self, session_id: str, update: dict[str, Any]) -> None:
        if self._transport is None:
            return
        await self._transport.send_notification(
            "session/update",
            {"sessionId": session_id, "update": update},
        )

    def _schedule_commands_notification(self, session_id: str) -> None:
        if not self._available_commands or self._transport is None:
            return

        async def _emit() -> None:
            await self._send_session_update(
                session_id,
                available_commands_event(self._available_commands),
            )

        task = asyncio.create_task(_emit())
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    @staticmethod
    def _mode_state(current_mode_id: str) -> dict[str, Any]:
        return {
            "currentModeId": current_mode_id,
            "availableModes": [dict(m) for m in DEFAULT_SESSION_MODES],
        }

    @staticmethod
    def _validate_cwd(raw_cwd: Any) -> str:
        if not isinstance(raw_cwd, str) or not raw_cwd.strip():
            raise JsonRpcError(INVALID_PARAMS, "cwd must be a non-empty absolute path string")
        if not Path(raw_cwd).is_absolute():
            raise JsonRpcError(INVALID_PARAMS, f"cwd must be an absolute path: {raw_cwd}")
        return raw_cwd

    @staticmethod
    def _validate_mcp_servers(raw_servers: Any) -> list[dict[str, Any]]:
        if not isinstance(raw_servers, list) or not all(
            isinstance(item, dict) for item in raw_servers
        ):
            raise JsonRpcError(INVALID_PARAMS, "mcpServers must be a list of server objects")
        return [dict(item) for item in raw_servers]

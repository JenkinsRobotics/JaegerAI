"""Isolated Gateway + Scripted OpenAI-compatible SSE Provider for behavior benchmarks."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import ModularGatewayRuntime
from jaeger_models.omlx import OmlxLocalModel


def estimate_tokens(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> int:
    """Rough deterministic token estimate (~4 chars/token) for prompt + tool schemas."""
    chars = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            chars += len(content)
        elif content is not None:
            chars += len(json.dumps(content, default=str))
    if tools:
        chars += len(json.dumps(tools, default=str))
    return max(1, chars // 4) if chars else 0


@dataclass
class RecordedModelCall:
    """Single HTTP /v1/chat/completions request observed from Jaeger."""

    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    tool_names: list[str]
    model: str
    stream: bool
    estimated_tokens: int


@dataclass
class ScriptedStep:
    """One deterministic model response step."""

    content: str = "Done."
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    stall_until: asyncio.Event | None = None
    started_event: asyncio.Event | None = None
    disconnected_event: asyncio.Event | None = None
    partial_before_stall: str = ""
    handler: Callable[[RecordedModelCall], dict[str, Any]] | None = None


class ScriptedSSEProvider:
    """Local aiohttp OpenAI-compatible SSE server recording every model call."""

    def __init__(self, steps: list[ScriptedStep] | None = None) -> None:
        self._steps: list[ScriptedStep] = list(steps or [])
        self.calls: list[RecordedModelCall] = []

    def set_steps(self, steps: list[ScriptedStep]) -> None:
        self._steps = list(steps)

    def clear_calls(self) -> None:
        self.calls.clear()

    def total_context_tokens(self) -> int:
        return max((c.estimated_tokens for c in self.calls), default=0)

    def max_tools_exposed(self) -> int:
        return max((len(c.tool_names) for c in self.calls), default=0)

    def contains_text_in_prompts(self, needle: str) -> bool:
        if not needle:
            return False
        for call in self.calls:
            for msg in call.messages:
                raw = msg.get("content")
                text = raw if isinstance(raw, str) else json.dumps(raw, default=str)
                if needle in text:
                    return True
        return False

    def tool_call_counts(self) -> tuple[int, int]:
        """Return (total_tool_calls_executed, file_read_calls) observed in tool-role messages."""
        total = 0
        reads = 0
        seen_ids: set[str] = set()
        refused_ids: set[str] = set()
        for call in self.calls:
            for msg in call.messages:
                if msg.get("role") == "tool":
                    content = str(msg.get("content") or "")
                    if content.startswith(("ERROR: Read budget exceeded", "ERROR: Per-turn read budget exceeded")):
                        tid = str(msg.get("tool_call_id") or "")
                        if tid:
                            refused_ids.add(tid)
        for call in self.calls:
            for msg in call.messages:
                if msg.get("role") == "assistant" and msg.get("tool_calls"):
                    for tc in msg["tool_calls"]:
                        tc_id = str(tc.get("id") or "")
                        if tc_id and (tc_id in seen_ids or tc_id in refused_ids):
                            continue
                        if tc_id:
                            seen_ids.add(tc_id)
                        total += 1
                        fn = (tc.get("function") or {}).get("name") or tc.get("name") or ""
                        if fn in {"read_file", "read_text_file", "view_file", "file_read"}:
                            reads += 1
        return total, reads

    def build_app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/v1/chat/completions", self._handle_completions)
        app.router.add_get("/admin/api/models", self._handle_admin_models)
        app.router.add_get("/v1/models", self._handle_v1_models)
        return app

    async def _handle_admin_models(self, _request: web.Request) -> web.Response:
        return web.json_response({"models": []})

    async def _handle_v1_models(self, _request: web.Request) -> web.Response:
        return web.json_response({"object": "list", "data": [{"id": "scripted-bench"}]})

    async def _handle_completions(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        messages = [dict(m) for m in (body.get("messages") or [])]
        tools = list(body.get("tools") or [])
        tool_names = [
            str((t.get("function") or {}).get("name") or t.get("name") or "")
            for t in tools
            if isinstance(t, dict)
        ]
        recorded = RecordedModelCall(
            messages=messages,
            tools=tools,
            tool_names=tool_names,
            model=str(body.get("model") or "scripted-bench"),
            stream=bool(body.get("stream", False)),
            estimated_tokens=estimate_tokens(messages, tools),
        )
        self.calls.append(recorded)

        step = self._steps.pop(0) if self._steps else ScriptedStep(content="OK.")
        if step.handler is not None:
            out = step.handler(recorded)
            content = str(out.get("content") or "")
            tool_calls = list(out.get("tool_calls") or [])
        else:
            content = step.content
            tool_calls = list(step.tool_calls)

        if step.stall_until is not None:
            return await self._handle_stall(request, step)

        if not recorded.stream:
            msg_payload: dict[str, Any] = {"role": "assistant", "content": content}
            if tool_calls:
                msg_payload["tool_calls"] = self._format_tool_calls(tool_calls)
            return web.json_response(
                {
                    "id": f"chatcmpl-{uuid4().hex[:8]}",
                    "object": "chat.completion",
                    "model": recorded.model,
                    "choices": [{"index": 0, "message": msg_payload, "finish_reason": "stop"}],
                    "usage": {
                        "prompt_tokens": recorded.estimated_tokens,
                        "completion_tokens": max(1, len(content) // 4),
                    },
                }
            )

        chunks: list[str] = []
        if tool_calls:
            formatted = self._format_tool_calls(tool_calls)
            for idx, tc in enumerate(formatted):
                delta = {
                    "tool_calls": [
                        {
                            "index": idx,
                            "id": tc["id"],
                            "type": "function",
                            "function": tc["function"],
                        }
                    ]
                }
                chunks.append(f"data: {json.dumps({'choices': [{'index': 0, 'delta': delta}]})}\n\n")
        if content:
            chunks.append(
                f"data: {json.dumps({'choices': [{'index': 0, 'delta': {'content': content}}]})}\n\n"
            )
        chunks.append("data: [DONE]\n\n")
        return web.Response(text="".join(chunks), content_type="text/event-stream")

    async def _handle_stall(self, request: web.Request, step: ScriptedStep) -> web.StreamResponse:
        peer = request.transport
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        if step.partial_before_stall:
            frame = json.dumps({"choices": [{"delta": {"content": step.partial_before_stall}}]})
            await response.write(f"data: {frame}\n\n".encode())
        if step.started_event is not None:
            step.started_event.set()
        try:
            while (
                step.stall_until is not None
                and not step.stall_until.is_set()
                and peer is not None
                and not peer.is_closing()
            ):
                await asyncio.sleep(0.01)
            if peer is not None and peer.is_closing() and step.disconnected_event is not None:
                step.disconnected_event.set()
            return response
        finally:
            if peer is not None and peer.is_closing() and step.disconnected_event is not None:
                step.disconnected_event.set()

    @staticmethod
    def _format_tool_calls(raw_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
        formatted: list[dict[str, Any]] = []
        for idx, tc in enumerate(raw_calls):
            name = str(tc.get("name") or "")
            args = tc.get("arguments", {})
            args_str = args if isinstance(args, str) else json.dumps(args)
            formatted.append(
                {
                    "id": str(tc.get("id") or f"call_{idx}_{uuid4().hex[:6]}"),
                    "type": "function",
                    "function": {"name": name, "arguments": args_str},
                }
            )
        return formatted


class IsolatedGatewayEnv:
    """Isolated ModularGatewayRuntime + TestClient backed by temp dirs (never touches ~/.jaeger)."""

    def __init__(
        self,
        root_dir: Path,
        provider: ScriptedSSEProvider,
        upstream_url: str,
        *,
        mode: str = "scripted",
    ) -> None:
        self.root_dir = root_dir
        self.state_dir = root_dir / "state"
        self.workspace = root_dir / "workspace"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.provider = provider
        self.upstream_url = upstream_url
        self.mode = mode
        self.runtime: ModularGatewayRuntime | None = None
        self.client: TestClient | None = None
        self._server: TestServer | None = None

    async def start(self) -> None:
        self.runtime = ModularGatewayRuntime(state_dir=self.state_dir, workspace=self.workspace)
        if self.mode == "scripted":
            self.runtime.model = OmlxLocalModel(
                "scripted-bench",
                base_url=self.upstream_url,
                timeout_s=15,
            )
        app = self.runtime.build_app(serve_ui=False)
        self._server = TestServer(app)
        self.client = TestClient(self._server)
        await self.client.start_server()

    async def stop(self) -> None:
        if self.client is not None:
            await self.client.close()
            self.client = None
            self._server = None
        if self.runtime is not None:
            self.runtime.close()
            self.runtime = None

    async def restart(self) -> None:
        """Close and re-instantiate ModularGatewayRuntime against the same state_dir."""
        await self.stop()
        await self.start()

    async def run_turn(
        self,
        session_id: str,
        prompt: str,
        *,
        timeout_s: float = 12.0,
        request_id: str | None = None,
        require_completed: bool = True,
    ) -> tuple[str, dict[str, Any]]:
        assert self.client is not None and self.runtime is not None
        rid = request_id or uuid4().hex
        resp = await self.client.post(
            f"/v1/sessions/{session_id}/runs",
            json={"request_id": rid, "prompt": prompt},
        )
        if resp.status != 202:
            body = await resp.text()
            raise RuntimeError(f"POST /runs failed: {resp.status} {body}")
        req_row = await self.wait_request(rid, timeout_s=timeout_s)
        if require_completed and str(req_row.get("status") or "") != "completed":
            raise RuntimeError(
                f"Turn {rid} ended with status={req_row.get('status')!r} (error={req_row.get('error')!r})"
            )
        return rid, req_row

    async def wait_request(self, request_id: str, *, timeout_s: float = 12.0) -> dict[str, Any]:
        assert self.runtime is not None
        terminal = {"completed", "failed", "interrupted", "cancelled"}
        async with asyncio.timeout(timeout_s):
            while True:
                row = self.runtime.store.get_request(request_id)
                if row and str(row.get("status") or "") in terminal:
                    return dict(row)
                await asyncio.sleep(0.02)

    async def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        assert self.client is not None
        resp = await self.client.get(f"/v1/sessions/{session_id}/messages")
        data = await resp.json()
        return list(data.get("messages") or [])


@asynccontextmanager
async def isolated_gateway(
    *,
    steps: list[ScriptedStep] | None = None,
    mode: str = "scripted",
    extra_env: dict[str, str] | None = None,
):
    """Context manager yielding an IsolatedGatewayEnv with clean temporary HOME & state_dir."""
    saved_env: dict[str, str | None] = {}
    managed_keys = [
        "HOME",
        "JAEGER_STATE_DIR",
        "JAEGER_MODEL",
        "JAEGER_GATEWAY_TOKEN",
        "OMLX_API_KEY",
        "OMLX_BASE_URL",
        "JAEGER_DISABLE_ALL_OPTIONAL_WORKERS",
        "JAEGER_DISABLE_EMBODIMENT",
        "JAEGER_DISABLE_INTEGRATIONS",
        *list((extra_env or {}).keys()),
    ]
    for key in managed_keys:
        saved_env[key] = os.environ.get(key)

    with tempfile.TemporaryDirectory(prefix="jaeger_ebench_") as tmp:
        root = Path(tmp)
        os.environ["HOME"] = str(root / "home")
        (root / "home").mkdir(parents=True, exist_ok=True)
        os.environ["JAEGER_STATE_DIR"] = str(root / "state")
        for key in ("JAEGER_MODEL", "JAEGER_GATEWAY_TOKEN", "OMLX_API_KEY"):
            os.environ.pop(key, None)
        os.environ["JAEGER_DISABLE_ALL_OPTIONAL_WORKERS"] = "1"
        os.environ["JAEGER_DISABLE_EMBODIMENT"] = "1"
        os.environ["JAEGER_DISABLE_INTEGRATIONS"] = "1"
        for k, v in (extra_env or {}).items():
            os.environ[k] = v

        provider = ScriptedSSEProvider(steps=steps)
        upstream = TestServer(provider.build_app())
        await upstream.start_server()
        upstream_url = str(upstream.make_url("/")).rstrip("/")
        if mode == "scripted":
            os.environ["OMLX_BASE_URL"] = upstream_url
        env = IsolatedGatewayEnv(root, provider, upstream_url, mode=mode)
        try:
            await env.start()
            yield env
        finally:
            await env.stop()
            await upstream.close()
            for key, old_val in saved_env.items():
                if old_val is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = old_val


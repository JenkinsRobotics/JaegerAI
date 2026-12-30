"""Warm Google Antigravity ACP (`agy acp`) JSON-RPC 2.0 over stdio client & ModelPort.

Uses Google's documented Agent Client Protocol (`agy acp`) so JaegerAI can run
warm, token-streaming Antigravity turns (Gemini 4 Neon/Carbon/Hydrogen/Helium,
Orchestrator, Claude Opus/Sonnet 5.5) over the user's existing personal
Antigravity sign-in without cold-starting a subprocess per message.

Layering invariant: lives in `jaeger-models` and imports only stdlib + sibling
`jaeger_models` / `jaeger_contracts` modules.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import queue
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from jaeger_contracts import ModelProfile

from .antigravity_cli import find_agy_binary
from .http_transport import ModelCallCancelled
from .providers import PartialModelStreamError, _emit_delta, check_cancelled
from .structured_tools import ToolTagStreamFilter

logger = logging.getLogger(__name__)

__all__ = [
    "AGY_ACP_PREFIX",
    "AntigravityAcpClient",
    "AntigravityAcpModel",
    "close_shared_agy_acp_client",
    "get_shared_agy_acp_client",
]

AGY_ACP_PREFIX = "agy-acp:"


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    try:
        if os.name == "posix" and proc.pid and (pgid := os.getpgid(proc.pid)) != os.getpgrp():
            os.killpg(pgid, signal.SIGTERM)
        else:
            proc.terminate()
    except OSError:
        logger.debug("Process group terminate skipped for agy acp pid=%s", proc.pid, exc_info=True)
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix" and proc.pid and (pgid := os.getpgid(proc.pid)) != os.getpgrp():
                os.killpg(pgid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            logger.debug("Process group kill skipped for agy acp pid=%s", proc.pid, exc_info=True)


class AntigravityAcpClient:
    """Thread-safe warm `agy acp` JSON-RPC 2.0 stdio client with cancellation support."""

    def __init__(self, *, binary: str | None = None, cwd: str | None = None) -> None:
        self._binary = binary
        self._cwd = cwd or os.getcwd()
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._req_id = 0
        self._stderr_lines: list[str] = []
        self._warm_sessions: dict[tuple[str, str], tuple[str, list[str]]] = {}

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def close(self) -> None:
        with self._lock:
            self._warm_sessions.clear()
            proc, self._proc = self._proc, None
            if proc is not None:
                _kill_process_group(proc)

    def _pump_stdout(self, stream: Any, inbox: queue.Queue[dict[str, Any] | None]) -> None:
        try:
            for raw in stream:
                line = raw.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    logger.debug("Skipping non-JSON `agy acp` stdout line", exc_info=True)
                    continue
                if isinstance(msg, dict):
                    inbox.put(msg)
        except OSError:
            logger.debug("`agy acp` stdout pump closed", exc_info=True)
        finally:
            inbox.put(None)

    def _pump_stderr(self, stream: Any) -> None:
        try:
            for raw in stream:
                s = raw.strip()
                if s:
                    self._stderr_lines.append(s[:240])
                    if len(self._stderr_lines) > 40:
                        self._stderr_lines.pop(0)
        except OSError:
            logger.debug("`agy acp` stderr pump closed", exc_info=True)

    def _send(self, payload: Mapping[str, Any]) -> None:
        if not self._alive() or self._proc is None or self._proc.stdin is None:
            raise RuntimeError("`agy acp` process is not running.")
        self._proc.stdin.write(json.dumps(payload) + "\n")
        self._proc.stdin.flush()

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _ensure_started(self, timeout_s: float = 20.0) -> None:
        if self._alive():
            return
        self.close()
        binary = self._binary or find_agy_binary()
        if not binary:
            raise RuntimeError("Antigravity CLI (`agy`) is not installed.")
        from .cli_subscription_binary import scrub_subscription_cli_env

        env = scrub_subscription_cli_env()
        self._inbox = queue.Queue()
        self._stderr_lines = []
        self._proc = subprocess.Popen(
            [binary, "acp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=self._cwd,
            env=env,
            start_new_session=(os.name == "posix"),
        )
        threading.Thread(target=self._pump_stdout, args=(self._proc.stdout, self._inbox), daemon=True).start()
        threading.Thread(target=self._pump_stderr, args=(self._proc.stderr,), daemon=True).start()
        req_id = self._next_id()
        self._send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "initialize",
                "params": {"protocolVersion": 1, "clientInfo": {"name": "jaeger-ai", "version": "0.0.9"}},
            }
        )
        self._wait_response(req_id, timeout_s=timeout_s)

    def _wait_response(
        self,
        req_id: int,
        *,
        timeout_s: float,
        cancel_event: threading.Event | None = None,
        session_id: str = "",
        on_update: Any = None,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + max(1.0, float(timeout_s))
        cancelled_sent = False
        while True:
            if cancel_event is not None and cancel_event.is_set():
                if session_id and not cancelled_sent:
                    cancelled_sent = True
                    try:
                        self._send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session_id}})
                    except (OSError, RuntimeError):
                        logger.debug("Could not send ACP session/cancel", exc_info=True)
                self.close()
                check_cancelled(cancel_event)
            rem = deadline - time.monotonic()
            if rem <= 0:
                self.close()
                raise RuntimeError(f"`agy acp` request {req_id} timed out after {timeout_s:.0f}s")
            try:
                msg = self._inbox.get(timeout=min(0.2, rem))
            except queue.Empty:
                msg = {"_idle": True}
            if isinstance(msg, dict) and msg.get("_idle"):
                continue
            if msg is None:
                tail = self._stderr_lines[-1] if self._stderr_lines else "unexpected EOF"
                self.close()
                raise RuntimeError(f"`agy acp` exited unexpectedly: {tail}")
            if msg.get("id") == req_id:
                if "error" in msg and msg["error"]:
                    err = msg["error"]
                    detail = err.get("message") if isinstance(err, Mapping) else str(err)
                    raise RuntimeError(f"Antigravity ACP error: {detail}")
                res = msg.get("result")
                return res if isinstance(res, dict) else {}
            if msg.get("method") == "session/update" and on_update is not None:
                params = msg.get("params")
                if isinstance(params, Mapping):
                    on_update(params)
            elif "id" in msg and "method" in msg:
                # Fail closed on unexpected server->client JSON-RPC requests (e.g. permission prompts) so we never deadlock.
                try:
                    self._send({
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "error": {"code": -32601, "message": f"Unsupported client method: {msg.get('method')}"},
                    })
                except OSError:
                    logger.debug("Failed replying to ACP server request %r", msg.get("method"), exc_info=True)

    def _open_session(self, *, model_slug: str, timeout_s: float, cancel_event: threading.Event | None) -> str:
        new_id = self._next_id()
        self._send(
            {
                "jsonrpc": "2.0",
                "id": new_id,
                "method": "session/new",
                "params": {"cwd": self._cwd, "mcpServers": []},
            }
        )
        created = self._wait_response(new_id, timeout_s=min(25.0, timeout_s), cancel_event=cancel_event)
        sid = str(created.get("sessionId") or "").strip()
        if not sid:
            raise RuntimeError("`agy acp` session/new did not return a sessionId.")
        if model_slug and model_slug != "default":
            set_id = self._next_id()
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": set_id,
                    "method": "session/set_model",
                    "params": {"sessionId": sid, "modelId": model_slug},
                }
            )
            try:
                self._wait_response(set_id, timeout_s=10.0, cancel_event=cancel_event, session_id=sid)
            except ModelCallCancelled:
                raise
            except RuntimeError:
                logger.debug("`agy acp` session/set_model(%s) rejected; continuing with active session model", model_slug, exc_info=True)
        return sid

    def prompt(
        self,
        prompt_text: str,
        *,
        model_slug: str = "",
        timeout_s: float = 180.0,
        cancel_event: threading.Event | None = None,
        suppress_tool_tags: bool = False,
        session_key: str | None = None,
        message_digests: Sequence[str] | None = None,
        delta_prompt_text: str | None = None,
        delta_builder: Any = None,
        tools_digest: str = "",
    ) -> tuple[str, dict[str, int]]:
        """Run one prompt turn over the warm `agy acp` process with live delta streaming & optional session reuse."""
        with self._lock:
            check_cancelled(cancel_event)
            self._ensure_started(timeout_s=min(25.0, timeout_s))
            cache_slot = (str(session_key).strip(), model_slug or "default", tools_digest) if session_key else None
            digests = list(message_digests) if message_digests else []
            sid = ""
            effective_prompt = prompt_text
            if cache_slot is not None and digests:
                cached = self._warm_sessions.get(cache_slot)
                if cached is not None:
                    cached_sid, prev_digests = cached
                    if prev_digests and len(digests) > len(prev_digests) and digests[: len(prev_digests)] == prev_digests:
                        built_delta = delta_builder(len(prev_digests)) if callable(delta_builder) else delta_prompt_text
                        if built_delta:
                            sid = cached_sid
                            effective_prompt = built_delta
            if not sid:
                sid = self._open_session(model_slug=model_slug, timeout_s=timeout_s, cancel_event=cancel_event)

            chunks: list[str] = []
            emitted_visible = False
            stream_filter = ToolTagStreamFilter(enabled=suppress_tool_tags)

            def _handle_update(params: Mapping[str, Any]) -> None:
                nonlocal emitted_visible
                upd = params.get("update")
                if not isinstance(upd, Mapping):
                    return
                kind = str(upd.get("sessionUpdate") or "")
                content = upd.get("content")
                text = str(content.get("text") or "") if isinstance(content, Mapping) else ""
                if not text:
                    return
                if kind == "agent_message_chunk":
                    chunks.append(text)
                    visible = stream_filter.feed(text)
                    if visible:
                        emitted_visible = True
                        _emit_delta("text", visible)
                elif kind == "agent_thought_chunk":
                    _emit_delta("thinking", text)

            prompt_id = self._next_id()
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": prompt_id,
                    "method": "session/prompt",
                    "params": {"sessionId": sid, "prompt": [{"type": "text", "text": effective_prompt}]},
                }
            )
            try:
                result = self._wait_response(
                    prompt_id,
                    timeout_s=timeout_s,
                    cancel_event=cancel_event,
                    session_id=sid,
                    on_update=_handle_update,
                )
            except (ModelCallCancelled, PartialModelStreamError):
                raise
            except Exception as exc:
                if emitted_visible:
                    raise PartialModelStreamError(
                        f"Antigravity ACP failed after streaming part of its answer: {exc}"
                    ) from exc
                raise
            tail = stream_filter.flush()
            if tail:
                _emit_delta("text", tail)
            if cache_slot is not None and digests:
                self._warm_sessions[cache_slot] = (sid, digests)
                if len(self._warm_sessions) > 32:
                    self._warm_sessions.pop(next(iter(self._warm_sessions)))
            raw_usage = result.get("usage") if isinstance(result.get("usage"), Mapping) else {}
            usage = {
                "prompt_tokens": int(raw_usage.get("inputTokens") or raw_usage.get("input_tokens") or 0),
                "completion_tokens": int(raw_usage.get("outputTokens") or raw_usage.get("output_tokens") or 0),
                "cached_tokens": int(raw_usage.get("cachedReadTokens") or raw_usage.get("cache_read_tokens") or 0),
            }
            return "".join(chunks).strip(), usage


_SHARED_LOCK = threading.Lock()
_SHARED_CLIENT: AntigravityAcpClient | None = None


def get_shared_agy_acp_client() -> AntigravityAcpClient:
    global _SHARED_CLIENT
    with _SHARED_LOCK:
        if _SHARED_CLIENT is None:
            _SHARED_CLIENT = AntigravityAcpClient()
        return _SHARED_CLIENT


def close_shared_agy_acp_client() -> None:
    global _SHARED_CLIENT
    with _SHARED_LOCK:
        client, _SHARED_CLIENT = _SHARED_CLIENT, None
    if client is not None:
        client.close()


atexit.register(close_shared_agy_acp_client)


@dataclass
class AntigravityAcpModel:
    """`ModelPort` backed by a warm `agy acp` session with real-time token streaming."""

    model_id: str
    timeout_s: float = 180.0
    client: AntigravityAcpClient | None = None
    reasoning_effort: str = ""

    def __post_init__(self) -> None:
        if ":" in self.model_id:
            self._provider, self._slug = self.model_id.split(":", 1)
        else:
            self._provider, self._slug = "agy-acp", self.model_id
        self._provider = self._provider.strip().lower()
        self._slug = self._slug.strip()

    @property
    def name(self) -> str:
        return self.model_id

    def profile(self, model_id: str) -> ModelProfile:
        return ModelProfile(model_id=model_id, provider=self._provider, context_window=1_000_000)

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        cancel_event: threading.Event | None = None,
        **_kwargs: Any,
    ) -> dict[str, Any]:
        from .antigravity_cli import resolve_agy_effort_slug
        from .cli_subscription import _render_transcript_prompt
        from .structured_tools import extract_structured_tool_calls_with_error, tool_schema_names

        _ = (temperature, max_tokens)
        check_cancelled(cancel_event)
        prompt_text = _render_transcript_prompt(messages, tools=tools)
        session_key = str(_kwargs.get("session_id") or _kwargs.get("prompt_cache_key") or "").strip() or None
        effort = str(_kwargs.get("reasoning_effort") or self.reasoning_effort or "").strip() or None
        effective_slug = resolve_agy_effort_slug(self._slug, effort) if self._slug else self._slug
        acp = self.client or get_shared_agy_acp_client()
        msg_digests: list[str] = []
        tools_digest = hashlib.sha256(
            json.dumps(list(tools or ()), sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:16] if tools else ""
        if session_key:
            msg_digests = [
                hashlib.sha256(json.dumps(dict(m), sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
                for m in messages
            ]
        content, usage = acp.prompt(
            prompt_text,
            model_slug=effective_slug,
            timeout_s=self.timeout_s,
            cancel_event=cancel_event,
            suppress_tool_tags=True,
            session_key=session_key,
            message_digests=msg_digests,
            delta_builder=(lambda prev_len: _render_transcript_prompt(messages[prev_len:], tools=None)) if session_key else None,
            tools_digest=tools_digest,
        )
        cleaned_content, parsed_tool_calls, parse_error = extract_structured_tool_calls_with_error(
            content, allowed_names=tool_schema_names(tools)
        )
        return {
            "content": cleaned_content,
            "tool_calls": parsed_tool_calls,
            "usage": usage,
            "model": self.model_id,
            "served_model": effective_slug or self.model_id,
            "provider": self._provider,
            "finish_reason": "tool_calls" if parsed_tool_calls else "stop",
            **({"tool_call_parse_error": parse_error} if parse_error else {}),
        }
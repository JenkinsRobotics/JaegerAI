"""Live streaming HTTP model provider clients implementing ModelPort (Ollama, OpenAI-compat, Anthropic).

Supports real incremental token-by-token streaming (Ollama NDJSON, OpenAI SSE,
Anthropic SSE) via ``bind_stream_sink`` ContextVar, automatic tool-schema
sanitization, structured tool calls, thinking blocks, and prompt-cache usage metrics.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from contextvars import ContextVar
from typing import Any

from jaeger_contracts import ModelProfile

from .chat_stream import chat_tool_arguments, read_chat_deltas, validate_chat_frame
from .http_transport import ModelCallCancelled, check_cancelled, is_loopback, post_response

logger = logging.getLogger(__name__)

StreamSink = Callable[[str, str], None]
ActivityHeartbeat = Callable[[str], None]
_stream_sink_var: ContextVar[StreamSink | None] = ContextVar("jaeger_model_stream_sink", default=None)
_activity_heartbeat_var: ContextVar[ActivityHeartbeat | None] = ContextVar("jaeger_model_activity_heartbeat", default=None)


@contextlib.contextmanager
def bind_stream_sink(sink: StreamSink | None) -> Iterator[None]:
    """Bind a per-turn callback ``sink(kind, delta)`` where kind is ``'text'`` or ``'thinking'``."""
    token = _stream_sink_var.set(sink)
    try:
        yield
    finally:
        _stream_sink_var.reset(token)


@contextlib.contextmanager
def bind_activity_heartbeat(callback: ActivityHeartbeat | None) -> Iterator[None]:
    """Bind a lightweight provider activity callback invoked on any streamed chunk/tool-arg frame."""
    token = _activity_heartbeat_var.set(callback)
    try:
        yield
    finally:
        _activity_heartbeat_var.reset(token)


def emit_activity_heartbeat(label: str = "stream") -> None:
    """Signal forward progress from any streaming model transport (including tool JSON deltas)."""
    hb = _activity_heartbeat_var.get()
    if hb is not None:
        try:
            hb(label)
        except Exception:  # noqa: BLE001
            logger.debug("Activity heartbeat callback failed", exc_info=True)


class PartialModelStreamError(RuntimeError):
    """The provider failed after publishing answer text for this attempt."""


def invoke_model_attempt(
    invoke: Callable[[], Mapping[str, Any]],
    *,
    reject_partial_fallback: bool = False,
    on_answer_published: Callable[[], None] | None = None,
) -> Mapping[str, Any]:
    """Close this attempt's writer before another attempt can start."""
    sink = _stream_sink_var.get()
    if sink is None:
        return invoke()
    lock = threading.Lock()
    active = True
    emitted_answer = False

    def forward(kind: str, delta: str) -> None:
        nonlocal emitted_answer
        with lock:
            if active:
                sink(kind, delta)
                if not emitted_answer and kind == "text" and delta:
                    emitted_answer = True
                    if on_answer_published is not None:
                        on_answer_published()

    try:
        with bind_stream_sink(forward):
            return invoke()
    except Exception as exc:
        with lock:
            active = False
            if reject_partial_fallback and emitted_answer and not isinstance(exc, (PartialModelStreamError, ModelCallCancelled)):
                raise PartialModelStreamError("Provider failed after streaming part of its answer.") from exc
        raise
    finally:
        with lock:
            active = False


def _emit_delta(kind: str, delta: str) -> None:
    if not delta:
        return
    emit_activity_heartbeat(kind)
    sink = _stream_sink_var.get()
    if sink is not None:
        try:
            sink(kind, delta)
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            logger.debug("Stream callback failed (%s)", type(exc).__name__)


_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _open_http(req: urllib.request.Request, *, timeout: float) -> Any:
    if is_loopback(req.full_url):
        return _LOOPBACK_OPENER.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _post_json(
    url: str,
    payload: Mapping[str, Any],
    *,
    headers: Mapping[str, str] | None = None,
    timeout_s: float = 180.0,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    with post_response(url, payload, headers, timeout_s, cancel_event, _open_http) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw) if raw.strip() else {}


def _post_stream_lines(
    url: str,
    payload: Mapping[str, Any],
    *,
    headers: Mapping[str, str] | None = None,
    timeout_s: float = 180.0,
    cancel_event: threading.Event | None = None,
) -> Generator[str, None, None]:
    with post_response(url, payload, headers, timeout_s, cancel_event, _open_http) as resp:
        for raw_line in resp:
            check_cancelled(cancel_event)
            emit_activity_heartbeat("http_stream_line")
            yield raw_line.decode("utf-8", errors="replace").rstrip("\r\n")


def _get_json(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=dict(headers or {}), method="GET")
    with _open_http(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _to_openai_tools(tools: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in tools or ():
        if "function" in t and t.get("type") == "function":
            out.append(dict(t))
        else:
            out.append({
                "type": "function",
                "function": {
                    "name": str(t.get("name") or ""),
                    "description": str(t.get("description") or ""),
                    "parameters": dict(t.get("schema") or t.get("parameters") or {"type": "object", "properties": {}}),
                },
            })
    try:
        from jaeger_reliability.hermes_schema_sanitizer import sanitize_tool_schemas

        return sanitize_tool_schemas(out)
    except Exception:  # noqa: BLE001
        return out


def _normalize_messages_for_openai(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        role = str(m.get("role") or "user")
        content = m.get("content")
        item: dict[str, Any] = {
            "role": role,
            "content": "" if content is None else str(content),
        }
        if role == "assistant" and m.get("tool_calls"):
            formatted_calls = []
            for tc in m["tool_calls"]:
                args = tc.get("arguments", {})
                formatted_calls.append({
                    "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                    "type": "function",
                    "function": {
                        "name": str(tc.get("name") or ""),
                        "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False),
                    },
                })
            item["tool_calls"] = formatted_calls
        if role == "tool":
            if m.get("tool_call_id"):
                item["tool_call_id"] = str(m["tool_call_id"])
            if m.get("name"):
                item["name"] = str(m["name"])
        out.append(item)
    return out


class OllamaModel:
    """Native Ollama /api/chat provider implementing ModelPort with live NDJSON streaming."""

    def __init__(
        self,
        model: str = "mistral-large-4:cloud",
        *,
        base_url: str = "http://127.0.0.1:11434",
        timeout_s: float | None = None,
        declared_cloud: bool = False,
    ) -> None:
        self.declared_cloud = declared_cloud
        self._model = model
        self._base_url = base_url.rstrip("/")
        if timeout_s is None:
            env_t = os.environ.get("JAEGER_OLLAMA_TIMEOUT_S", "").strip()
            timeout_s = float(env_t) if env_t else 60.0
        self._timeout_s = max(10.0, float(timeout_s))
        self._cached_num_ctx: int | None = None

    def _resolve_local_num_ctx(self) -> int | None:
        """Detect Ollama context window once for local models (hermes-agent agent_init_ollama pattern).

        Ollama defaults num_ctx to 2048/4096 if omitted, which silently truncates tool schemas
        and system prompts. Cloud-routed models (`:cloud`) manage their own large window.
        """
        if self._model.endswith((":cloud", "-cloud")):
            return None
        if self._cached_num_ctx is not None:
            return self._cached_num_ctx or None
        env_ctx = os.environ.get("JAEGER_OLLAMA_NUM_CTX", "").strip()
        if env_ctx:
            try:
                parsed = int(env_ctx)
                if parsed > 0:
                    self._cached_num_ctx = parsed
                    return parsed
            except ValueError:
                pass
        detected = int(self.profile(self._model).context_window or 0)
        if detected > 0:
            # Cap at 32768 by default so 32 GB Apple Silicon hosts don't OOM KV cache on 256k GGUFs.
            capped = max(8192, min(detected, 32768))
            self._cached_num_ctx = capped
            return capped
        self._cached_num_ctx = 0
        return None

    @property
    def name(self) -> str:
        return f"ollama:{self._model}"

    @property
    def model_id(self) -> str:
        return self._model

    def profile(self, model_id: str) -> ModelProfile:
        """Resolve context window from loaded Ollama runner (/api/ps), falling back to /api/show."""
        window = 0
        try:
            runners = _get_json(f"{self._base_url}/api/ps", timeout_s=1.0)
            window = next((int(row.get("context_length") or 0)
                           for row in runners.get("models", [])
                           if model_id in (row.get("model"), row.get("name"))), 0)
        except Exception:  # noqa: BLE001
            window = 0
        if window <= 0:
            try:
                info = _post_json(f"{self._base_url}/api/show", {"name": model_id}, timeout_s=2.0)
                model_info = info.get("model_info") if isinstance(info, Mapping) else None
                if isinstance(model_info, Mapping):
                    for key, val in model_info.items():
                        if str(key).endswith(".context_length") and isinstance(val, (int, float)) and int(val) > 0:
                            window = int(val)
                            break
            except Exception:  # noqa: BLE001
                window = 0
        if window <= 0 and model_id.endswith((":cloud", "-cloud")):
            window = 131_072
        return ModelProfile(model_id=model_id, provider="ollama", context_window=window)

    def list_models(self) -> list[dict[str, Any]]:
        try:
            data = _get_json(f"{self._base_url}/api/tags", timeout_s=3.0)
            return [
                {
                    "id": str(m.get("name") or ""),
                    "provider": "ollama_cloud" if is_cloud_model_id(str(m.get("name") or ""), size_bytes=m.get("size") if isinstance(m.get("size"), int) else None) else "ollama",
                    "size": m.get("size"),
                    "modified_at": m.get("modified_at"),
                }
                for m in (data.get("models") or [])
                if m.get("name")
            ]
        except Exception:  # noqa: BLE001
            return []

    def list_running(self) -> list[dict[str, Any]]:
        """Query Ollama `/api/ps` for currently resident models and their VRAM/RAM usage."""
        try:
            data = _get_json(f"{self._base_url}/api/ps", timeout_s=2.5)
            rows: list[dict[str, Any]] = []
            for m in data.get("models") or []:
                name = str(m.get("name") or m.get("model") or "").strip()
                if not name:
                    continue
                size_b = int(m.get("size") or 0)
                vram_b = int(m.get("size_vram") or 0)
                rows.append(
                    {
                        "id": name,
                        "size_bytes": size_b,
                        "size_gb": round(size_b / (1024**3), 2) if size_b else 0.0,
                        "vram_bytes": vram_b,
                        "vram_gb": round(vram_b / (1024**3), 2) if vram_b else 0.0,
                        "context_length": int(m.get("context_length") or 0) or None,
                        "expires_at": str(m.get("expires_at") or ""),
                    }
                )
            return rows
        except Exception:  # noqa: BLE001
            return []

    def pull_model(self, model_name: str, *, timeout_s: float = 600.0) -> dict[str, Any]:
        """Pull a local or Ollama Cloud model tag via `/api/pull`."""
        target = (model_name or "").strip()
        if target.startswith("ollama:"):
            target = target.split(":", 1)[1].strip()
        if not target:
            raise ValueError("model name is required")
        t0 = time.monotonic()
        res = _post_json(
            f"{self._base_url}/api/pull",
            {"name": target, "stream": False},
            timeout_s=timeout_s,
        )
        return {
            "ok": True,
            "model": target,
            "provider": "ollama_cloud" if is_cloud_model_id(target) else "ollama",
            "status": str(res.get("status") or "success"),
            "elapsed_s": round(time.monotonic() - t0, 2),
        }

    def probe(self) -> dict[str, Any]:
        try:
            models = self.list_models()
            return {"ok": True, "url": self._base_url, "models_count": len(models)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "url": self._base_url, "error": str(exc)}

    _HYBRID_THINK_PREFIXES: tuple[str, ...] = (
        "qwen3",
        "glm-5",
        "deepseek",
        "gemma-4",
        "gemma4",
        "mistral-large-4",
    )
    _supports_think_kwarg: bool = True

    def _resolve_think_param(self, explicit_think: bool | str | None = None) -> bool | str | None:
        """Map explicit per-call think override or reasoning_effort to Ollama's `think` parameter.

        Inspired by Jaeger's hybrid-thinking control: simple/local turns skip unbounded
        <think> loops for sub-second TTFT while complex/high-effort turns keep full reasoning.
        """
        base_name = self._model.split(":")[0].split("/")[-1].lower()
        effort = str(getattr(self, "reasoning_effort", "") or "").strip().lower()
        if base_name.startswith("gpt-oss"):
            if isinstance(explicit_think, str) and explicit_think:
                return explicit_think
            if explicit_think is False:
                return "low"
            if explicit_think is True:
                return "high"
            return effort or None
        is_hybrid = any(base_name.startswith(p) for p in self._HYBRID_THINK_PREFIXES)
        if not is_hybrid:
            return explicit_think if isinstance(explicit_think, bool) else None
        if isinstance(explicit_think, bool):
            return explicit_think
        if effort == "low":
            return False
        if effort == "high":
            return True
        return None

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        think: bool | str | None = None,
        cancel_event: threading.Event | None = None,
        **_kwargs: Any,
    ) -> Mapping[str, Any]:
        if self._is_local_runner():
            from .local_concurrency import shared_local_ollama_gate

            # Hold one interactive-priority slot for the whole call (retries included).
            with shared_local_ollama_gate().slot():
                return self._complete_gated(
                    messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    think=think,
                    cancel_event=cancel_event,
                )
        return self._complete_gated(
            messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            think=think,
            cancel_event=cancel_event,
        )

    def _is_local_runner(self) -> bool:
        # True for the local Ollama app on loopback, not hosted Ollama Cloud models.
        if self.declared_cloud or self._model.endswith((":cloud", "-cloud")):
            return False
        host = (urllib.parse.urlsplit(self._base_url).hostname or "").lower()
        return host in ("localhost", "127.0.0.1", "::1")

    def _complete_gated(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        think: bool | str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Mapping[str, Any]:
        check_cancelled(cancel_event)
        sink = _stream_sink_var.get()
        emitted = False

        def forward(kind: str, delta: str) -> None:
            nonlocal emitted
            emitted = True
            if sink is not None:
                sink(kind, delta)

        delays = (0.5, 2.0, 5.0)
        for attempt in range(len(delays) + 1):
            try:
                with bind_stream_sink(forward if sink is not None else None):
                    return self._complete_once(
                        messages,
                        tools=tools,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        think=think,
                        cancel_event=cancel_event,
                    )
            except (RuntimeError, OSError) as exc:
                check_cancelled(cancel_event)
                cause = exc.__cause__ or exc
                if isinstance(cause, urllib.error.HTTPError):
                    transient = cause.code in {408, 500, 502, 503, 504}
                else:
                    if isinstance(cause, urllib.error.URLError):
                        cause = cause.reason
                    transient = isinstance(cause, (ConnectionError, TimeoutError))
                if not transient:
                    raise
                if emitted:
                    raise RuntimeError("The model connection dropped after the response began.") from exc
                if attempt == len(delays):
                    raise RuntimeError("The model connection is still unavailable after three retries.") from exc
                if cancel_event is None:
                    time.sleep(delays[attempt])
                else:
                    cancel_event.wait(delays[attempt])
                    check_cancelled(cancel_event)
        raise RuntimeError("The model connection is still unavailable after three retries.")

    def _complete_once(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        think: bool | str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Mapping[str, Any]:
        check_cancelled(cancel_event)
        ollama_msgs: list[dict[str, Any]] = []
        for m in messages:
            role = str(m.get("role") or "user")
            entry: dict[str, Any] = {
                "role": role,
                "content": "" if m.get("content") is None else str(m.get("content")),
            }
            if role == "tool":
                if m.get("name"):
                    entry["tool_name"] = str(m["name"])
                if m.get("tool_call_id"):
                    entry["tool_call_id"] = str(m["tool_call_id"])
            if role == "assistant" and m.get("tool_calls"):
                formatted_calls: list[dict[str, Any]] = []
                for tc in m["tool_calls"]:
                    raw_args = tc.get("arguments")
                    if isinstance(raw_args, dict):
                        parsed_args = raw_args
                    elif isinstance(raw_args, str) and raw_args.strip():
                        try:
                            loaded = json.loads(raw_args)
                            parsed_args = loaded if isinstance(loaded, dict) else {}
                        except Exception:  # noqa: BLE001
                            parsed_args = {}
                    else:
                        parsed_args = {}
                    call_obj: dict[str, Any] = {
                        "function": {
                            "name": str(tc.get("name") or ""),
                            "arguments": parsed_args,
                        }
                    }
                    if tc.get("id"):
                        call_obj["id"] = str(tc["id"])
                    formatted_calls.append(call_obj)
                entry["tool_calls"] = formatted_calls
            ollama_msgs.append(entry)

        streaming = _stream_sink_var.get() is not None
        options: dict[str, Any] = {"temperature": temperature}
        local_num_ctx = self._resolve_local_num_ctx()
        if local_num_ctx is not None:
            options["num_ctx"] = local_num_ctx
        if max_tokens is not None:
            options["num_predict"] = int(max_tokens)
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": ollama_msgs,
            "stream": streaming,
            "options": options,
        }
        if not self._model.endswith((":cloud", "-cloud")):
            payload["keep_alive"] = os.environ.get("JAEGER_OLLAMA_KEEP_ALIVE", "15m")
        resolved_think = self._resolve_think_param(think)
        if resolved_think is not None:
            payload["think"] = resolved_think
        if tools:
            payload["tools"] = _to_openai_tools(tools)

        if streaming:
            content_parts: list[str] = []
            thinking_parts: list[str] = []
            raw_calls: list[dict[str, Any]] = []
            prompt_tokens = 0
            completion_tokens = 0
            done = False
            for line in _post_stream_lines(f"{self._base_url}/api/chat", payload, timeout_s=self._timeout_s, cancel_event=cancel_event):
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise RuntimeError(f"Ollama stream error: {chunk['error']}")
                msg = chunk.get("message") or {}
                th = str(msg.get("thinking") or "")
                if th:
                    thinking_parts.append(th)
                    _emit_delta("thinking", th)
                tx = str(msg.get("content") or "")
                if tx:
                    content_parts.append(tx)
                    _emit_delta("text", tx)
                if msg.get("tool_calls"):
                    raw_calls.extend(msg["tool_calls"])
                if chunk.get("done"):
                    done = True
                    prompt_tokens = int(chunk.get("prompt_eval_count") or 0)
                    completion_tokens = int(chunk.get("eval_count") or 0)
            if not done:
                raise ConnectionError("Ollama closed the stream before completion.")
            content = "".join(content_parts)
            thinking = "".join(thinking_parts)
        else:
            data = _post_json(f"{self._base_url}/api/chat", payload, timeout_s=self._timeout_s, cancel_event=cancel_event)
            msg = data.get("message") or {}
            content = str(msg.get("content") or "")
            thinking = str(msg.get("thinking") or "")
            raw_calls = list(msg.get("tool_calls") or [])
            prompt_tokens = int(data.get("prompt_eval_count") or 0)
            completion_tokens = int(data.get("eval_count") or 0)

        tool_calls: list[dict[str, Any]] = []
        for idx, tc in enumerate(raw_calls):
            fn = tc.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_raw": args}
            tool_calls.append({
                "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}_{idx}"),
                "name": str(fn.get("name") or tc.get("name") or ""),
                "arguments": args,
            })

        if not tool_calls and tools and content:
            ollama_tool_names = {
                str((t.get("function") or {}).get("name") or t.get("name") or "")
                for t in tools
                if isinstance(t, Mapping)
            } - {""}
            if ollama_tool_names:
                try:
                    from jaeger_reliability.tool_repair import (
                        repair_plain_text_tool_calls,
                    )
                    repaired, scrubbed = repair_plain_text_tool_calls(content, allowed_tool_names=ollama_tool_names)
                    if repaired:
                        content = scrubbed
                        for rtc in repaired:
                            rfn = rtc.get("function") or {}
                            rargs = rfn.get("arguments") or "{}"
                            tool_calls.append({
                                "id": str(rtc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                                "name": str(rfn.get("name") or ""),
                                "arguments": json.loads(rargs) if isinstance(rargs, str) else dict(rargs),
                            })
                except (ImportError, AttributeError, KeyError, TypeError, ValueError) as exc:
                    logger.debug("Provider response normalization failed (%s)", type(exc).__name__)

        if content and "<think>" in content and "</think>" in content:
            try:
                from .reasoning_tags import remove_reasoning_content
                cleaned = remove_reasoning_content(content, "think")
                if cleaned != content:
                    if not thinking:
                        import re as _re
                        m = _re.search(r"<think>(.*?)</think>", content, flags=_re.DOTALL)
                        if m:
                            thinking = m.group(1).strip()
                    content = cleaned
            except (ImportError, TypeError, ValueError) as exc:
                logger.debug("Provider response normalization failed (%s)", type(exc).__name__)

        return {
            "content": content,
            "thinking": thinking,
            "tool_calls": tool_calls,
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
            "model": self._model,
            "served_model": None if streaming else data.get("model"),
            "streamed": streaming,
        }


class OpenAICompatModel:
    """OpenAI-compatible /chat/completions provider implementing ModelPort with live SSE streaming."""

    def __init__(
        self,
        model: str,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        timeout_s: float = 120.0,
        require_api_key: bool = False,
    ) -> None:
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._require_api_key = require_api_key

    @property
    def name(self) -> str:
        return f"openai:{self._model}"

    @property
    def model_id(self) -> str:
        return self._model

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        cancel_event: threading.Event | None = None,
        **_kwargs: Any,
    ) -> Mapping[str, Any]:
        check_cancelled(cancel_event)
        if self._require_api_key and not self._api_key.strip():
            raise RuntimeError("Missing credentials for the selected provider.")
        streaming = _stream_sink_var.get() is not None
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": _normalize_messages_for_openai(messages),
            "temperature": temperature,
            "stream": streaming,
        }
        if streaming:
            payload["stream_options"] = {"include_usage": True}
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        allowed_tool_names: set[str] | None = None
        if tools:
            oai_tools = _to_openai_tools(tools)
            allowed_tool_names = {
                str((t.get("function") or {}).get("name") or "")
                for t in oai_tools
                if isinstance(t, Mapping)
            } - {""}
            # Apply provider-specific schema sanitizers (Moonshot/Kimi & Gemini)
            try:
                from jaeger_reliability.moonshot_schema import (
                    is_moonshot_model,
                    sanitize_moonshot_tools,
                )
                if is_moonshot_model(self._model):
                    oai_tools = sanitize_moonshot_tools(oai_tools)
            except (ImportError, AttributeError, KeyError, TypeError, ValueError) as exc:
                logger.debug("Optional tool schema normalization failed (%s)", type(exc).__name__)
            if "gemini" in self._model.lower():
                try:
                    from jaeger_reliability.gemini_schema import (
                        prepare_gemini_tool_parameters,
                    )
                    for t in oai_tools:
                        fn = t.get("function")
                        if isinstance(fn, dict) and isinstance(fn.get("parameters"), dict):
                            fn["parameters"] = prepare_gemini_tool_parameters(fn["parameters"])
                except (ImportError, AttributeError, KeyError, TypeError, ValueError) as exc:
                    logger.debug("Optional tool schema normalization failed (%s)", type(exc).__name__)
            payload["tools"] = oai_tools
        if "api.openai.com" in self._base_url or "api.x.ai" in self._base_url:
            sys_prefix = "".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
            if sys_prefix:
                payload["prompt_cache_key"] = "jaeger_" + hashlib.sha256(sys_prefix.encode("utf-8")).hexdigest()[:24]

        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        if streaming:
            lines = _post_stream_lines(
                f"{self._base_url}/chat/completions",
                payload,
                headers=headers,
                timeout_s=self._timeout_s,
                cancel_event=cancel_event,
            )
            content_parts, thinking_parts, tc_acc, usage = read_chat_deltas(lines, _emit_delta)
            tool_calls: list[dict[str, Any]] = []
            for idx in sorted(tc_acc):
                slot = tc_acc[idx]
                args = chat_tool_arguments("".join(slot["arguments"]) or "{}")
                tool_calls.append({
                    "id": slot["id"] or f"call_{uuid.uuid4().hex[:8]}_{idx}",
                    "name": slot["name"],
                    "arguments": args,
                })
            final_text = "".join(content_parts)
            if not tool_calls and allowed_tool_names and final_text:
                try:
                    from jaeger_reliability.tool_repair import (
                        repair_plain_text_tool_calls,
                    )
                    repaired, scrubbed = repair_plain_text_tool_calls(final_text, allowed_tool_names=allowed_tool_names)
                    if repaired:
                        final_text = scrubbed
                        for rtc in repaired:
                            rfn = rtc.get("function") or {}
                            rargs = rfn.get("arguments") or "{}"
                            tool_calls.append({
                                "id": str(rtc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                                "name": str(rfn.get("name") or ""),
                                "arguments": json.loads(rargs) if isinstance(rargs, str) else dict(rargs),
                            })
                except (ImportError, AttributeError, KeyError, TypeError, ValueError) as exc:
                    logger.debug("Provider response normalization failed (%s)", type(exc).__name__)
            return {
                "content": final_text,
                "thinking": "".join(thinking_parts),
                "tool_calls": tool_calls,
                "usage": {
                    "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                    "completion_tokens": int(usage.get("completion_tokens") or 0),
                    "cache_read_tokens": int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0),
                },
                "model": self._model,
                "streamed": True,
            }

        data = _post_json(
            f"{self._base_url}/chat/completions",
            payload,
            headers=headers,
            timeout_s=self._timeout_s,
            cancel_event=cancel_event,
        )
        validate_chat_frame(data)
        if not data.get("choices"):
            raise RuntimeError("The model response contained no choices.")
        choice = data["choices"][0]
        msg = choice.get("message") or {}
        content = str(msg.get("content") or "")
        thinking = str(msg.get("reasoning_content") or "")
        tool_calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            args = chat_tool_arguments(fn.get("arguments", {}))
            tool_calls.append({
                "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                "name": str(fn.get("name") or ""),
                "arguments": args,
            })
        if not tool_calls and allowed_tool_names and content:
            try:
                from jaeger_reliability.tool_repair import repair_plain_text_tool_calls
                repaired, scrubbed = repair_plain_text_tool_calls(content, allowed_tool_names=allowed_tool_names)
                if repaired:
                    content = scrubbed
                    for rtc in repaired:
                        rfn = rtc.get("function") or {}
                        rargs = rfn.get("arguments") or "{}"
                        tool_calls.append({
                            "id": str(rtc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                            "name": str(rfn.get("name") or ""),
                            "arguments": json.loads(rargs) if isinstance(rargs, str) else dict(rargs),
                        })
            except (ImportError, AttributeError, KeyError, TypeError, ValueError) as exc:
                logger.debug("Provider response normalization failed (%s)", type(exc).__name__)
        usage = data.get("usage") or {}
        return {
            "content": content,
            "thinking": thinking,
            "tool_calls": tool_calls,
            "usage": {
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "cache_read_tokens": int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0),
            },
            "model": self._model,
            "served_model": data.get("model"),
            "streamed": False,
        }


class AnthropicModel:
    """Anthropic Messages API (/v1/messages) provider implementing ModelPort with live SSE streaming."""

    def __init__(
        self,
        model: str = "claude-sonnet-4-20250514",
        *,
        api_key: str = "",
        base_url: str = "https://api.anthropic.com",
        timeout_s: float = 120.0,
        require_api_key: bool = False,
    ) -> None:
        self._model = model
        self._api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._require_api_key = require_api_key

    @property
    def name(self) -> str:
        return f"anthropic:{self._model}"

    @property
    def model_id(self) -> str:
        return self._model

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        cancel_event: threading.Event | None = None,
        **_kwargs: Any,
    ) -> Mapping[str, Any]:
        check_cancelled(cancel_event)
        if self._require_api_key and not self._api_key.strip():
            raise RuntimeError("Missing credentials for the selected provider.")
        system_parts: list[str] = []
        anth_msgs: list[dict[str, Any]] = []
        for m in messages:
            role = str(m.get("role") or "user")
            content = str(m.get("content") or "")
            if role == "system":
                system_parts.append(content)
            elif role == "tool":
                tr_block = {
                    "type": "tool_result",
                    "tool_use_id": str(m.get("tool_call_id") or "call_0"),
                    "content": content,
                }
                if (
                    anth_msgs
                    and anth_msgs[-1].get("role") == "user"
                    and isinstance(anth_msgs[-1].get("content"), list)
                    and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in anth_msgs[-1]["content"])
                ):
                    anth_msgs[-1]["content"].append(tr_block)
                else:
                    anth_msgs.append({"role": "user", "content": [tr_block]})
            elif role == "assistant" and m.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if content:
                    blocks.append({"type": "text", "text": content})
                for tc in m["tool_calls"]:
                    raw_args = tc.get("arguments")
                    if isinstance(raw_args, str):
                        try:
                            parsed_args = json.loads(raw_args)
                            tc_input = parsed_args if isinstance(parsed_args, dict) else {"_raw": raw_args}
                        except json.JSONDecodeError:
                            tc_input = {"_raw": raw_args}
                    elif isinstance(raw_args, Mapping):
                        tc_input = dict(raw_args)
                    else:
                        tc_input = {}
                    blocks.append({
                        "type": "tool_use",
                        "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                        "name": str(tc.get("name") or ""),
                        "input": tc_input,
                    })
                anth_msgs.append({"role": "assistant", "content": blocks})
            else:
                anth_msgs.append({"role": role if role in ("user", "assistant") else "user", "content": content})

        streaming = _stream_sink_var.get() is not None
        payload: dict[str, Any] = {
            "model": self._model,
            "max_tokens": int(max_tokens or 16384),
            "temperature": temperature,
            "messages": anth_msgs,
            "stream": streaming,
        }
        if system_parts:
            payload["system"] = [
                {
                    "type": "text",
                    "text": "\n\n".join(system_parts),
                    "cache_control": {"type": "ephemeral"},
                }
            ]
        if tools:
            sanitized = _to_openai_tools(tools)
            anth_tools = [
                {
                    "name": str((t.get("function") or {}).get("name") or t.get("name") or ""),
                    "description": str((t.get("function") or {}).get("description") or t.get("description") or ""),
                    "input_schema": dict(
                        (t.get("function") or {}).get("parameters")
                        or t.get("input_schema")
                        or t.get("schema")
                        or {"type": "object", "properties": {}}
                    ),
                }
                for t in sanitized
            ]
            if anth_tools:
                anth_tools[-1]["cache_control"] = {"type": "ephemeral"}
            payload["tools"] = anth_tools
        # Mark penultimate turn with Anthropic ephemeral cache breakpoint for multi-step reuse
        if len(anth_msgs) >= 3:
            target_msg = anth_msgs[-2]
            cval = target_msg.get("content")
            if isinstance(cval, str) and cval:
                target_msg["content"] = [{"type": "text", "text": cval, "cache_control": {"type": "ephemeral"}}]
            elif isinstance(cval, list) and cval and isinstance(cval[-1], dict):
                cval[-1] = {**cval[-1], "cache_control": {"type": "ephemeral"}}

        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
        }
        if streaming:
            text_chunks: list[str] = []
            thinking_chunks: list[str] = []
            tool_blocks: dict[int, dict[str, Any]] = {}
            input_tokens = 0
            output_tokens = 0
            cache_read_tokens = 0
            cache_creation_tokens = 0
            saw_message_stop = False
            emitted_any = False
            for line in _post_stream_lines(
                f"{self._base_url}/v1/messages",
                payload,
                headers=headers,
                timeout_s=self._timeout_s,
                cancel_event=cancel_event,
            ):
                if not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if not body:
                    continue
                ev = json.loads(body)
                etype = ev.get("type")
                if etype == "error":
                    err_obj = ev.get("error") or {}
                    err_msg = str(err_obj.get("message") or err_obj or "Anthropic SSE stream error")
                    if emitted_any:
                        raise PartialModelStreamError(f"Anthropic stream error after output: {err_msg}")
                    raise RuntimeError(f"Anthropic stream error: {err_msg}")
                if etype == "message_start":
                    u = (ev.get("message") or {}).get("usage") or {}
                    input_tokens = int(u.get("input_tokens") or 0)
                    cache_read_tokens = int(u.get("cache_read_input_tokens") or 0)
                    cache_creation_tokens = int(u.get("cache_creation_input_tokens") or 0)
                elif etype == "content_block_start":
                    idx = int(ev.get("index", 0))
                    blk = ev.get("content_block") or {}
                    if blk.get("type") == "tool_use":
                        tool_blocks[idx] = {
                            "id": str(blk.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                            "name": str(blk.get("name") or ""),
                            "json_parts": [],
                        }
                elif etype == "content_block_delta":
                    idx = int(ev.get("index", 0))
                    delta = ev.get("delta") or {}
                    dtype = delta.get("type")
                    if dtype == "text_delta":
                        tx = str(delta.get("text") or "")
                        if tx:
                            emitted_any = True
                        text_chunks.append(tx)
                        _emit_delta("text", tx)
                    elif dtype == "thinking_delta":
                        th = str(delta.get("thinking") or "")
                        if th:
                            emitted_any = True
                        thinking_chunks.append(th)
                        _emit_delta("thinking", th)
                    elif dtype == "input_json_delta" and idx in tool_blocks:
                        tool_blocks[idx]["json_parts"].append(str(delta.get("partial_json") or ""))
                elif etype == "message_delta":
                    u = ev.get("usage") or {}
                    output_tokens = int(u.get("output_tokens") or output_tokens)
                elif etype == "message_stop":
                    saw_message_stop = True
            if not saw_message_stop:
                if emitted_any:
                    raise PartialModelStreamError("Anthropic stream ended prematurely before message_stop.")
                raise RuntimeError("Anthropic stream ended unexpectedly before message_stop.")
            tool_calls = []
            for idx in sorted(tool_blocks):
                tb = tool_blocks[idx]
                raw = "".join(tb["json_parts"]) or "{}"
                try:
                    args = json.loads(raw)
                except json.JSONDecodeError:
                    args = {"_raw": raw}
                tool_calls.append({"id": tb["id"], "name": tb["name"], "arguments": args})
            return {
                "content": "".join(text_chunks),
                "thinking": "".join(thinking_chunks),
                "tool_calls": tool_calls,
                "usage": {
                    "prompt_tokens": input_tokens,
                    "completion_tokens": output_tokens,
                    "cache_read_tokens": cache_read_tokens,
                    "cache_creation_tokens": cache_creation_tokens,
                },
                "model": self._model,
                "streamed": True,
            }

        data = _post_json(f"{self._base_url}/v1/messages", payload, headers=headers, timeout_s=self._timeout_s, cancel_event=cancel_event)
        text_chunks = []
        thinking_chunks = []
        tool_calls = []
        for blk in data.get("content") or []:
            btype = blk.get("type")
            if btype == "text":
                text_chunks.append(str(blk.get("text") or ""))
            elif btype == "thinking":
                thinking_chunks.append(str(blk.get("thinking") or ""))
            elif btype == "tool_use":
                tool_calls.append({
                    "id": str(blk.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                    "name": str(blk.get("name") or ""),
                    "arguments": dict(blk.get("input") or {}),
                })
        usage = data.get("usage") or {}
        return {
            "content": "".join(text_chunks),
            "thinking": "".join(thinking_chunks),
            "tool_calls": tool_calls,
            "usage": {
                "prompt_tokens": int(usage.get("input_tokens") or 0),
                "completion_tokens": int(usage.get("output_tokens") or 0),
                "cache_read_tokens": int(usage.get("cache_read_input_tokens") or 0),
                "cache_creation_tokens": int(usage.get("cache_creation_input_tokens") or 0),
            },
            "model": self._model,
            "served_model": data.get("model"),
            "streamed": False,
        }


def resolve_ollama_cloud_key() -> str:
    """Ollama Cloud API key from the environment (the Gateway loads `secrets.env` into it)."""
    return (os.environ.get("OLLAMA_API_KEY") or "").strip()


OLLAMA_CLOUD_DEFAULT_BASE_URL = "https://ollama.com/v1"


def ollama_cloud_base_url() -> str:
    """Hosted OpenAI-compatible endpoint; `OLLAMA_CLOUD_BASE_URL` overrides it."""
    return (os.environ.get("OLLAMA_CLOUD_BASE_URL") or "").strip().rstrip("/") or OLLAMA_CLOUD_DEFAULT_BASE_URL


def cloud_request_name(model_id: str) -> str:
    """Hosted model name for the direct Ollama Cloud API: the local-proxy marker (`:cloud` / `-cloud`) is dropped."""
    name = (model_id or "").strip()
    if name.startswith("ollama_cloud:"):
        name = name.split(":", 1)[1].strip()
    for marker in (":cloud", "-cloud"):
        if name.endswith(marker):
            return name[: -len(marker)].strip()
    return name


OLLAMA_CLOUD_HOSTED_MODELS_URL = "https://ollama.com/v1/models"


def cloud_tag_name(hosted_name: str) -> str:
    """Catalog id in the proxy-marker convention the runtime and UI already recognise (`glm-5.4:cloud`, `gpt-oss:120b-cloud`)."""
    name = (hosted_name or "").strip()
    if not name or name.endswith((":cloud", "-cloud")):
        return name
    return f"{name}-cloud" if ":" in name else f"{name}:cloud"


def list_hosted_ollama_cloud_models(
    fetch: Callable[..., Any] | None = None, *, timeout_s: float = 2.0
) -> list[dict[str, Any]]:
    """Ollama Cloud catalog from the hosted API (listing needs no credentials), so cloud entries do not depend on the Ollama app."""
    getter = fetch or _get_json
    try:
        data = getter(OLLAMA_CLOUD_HOSTED_MODELS_URL, timeout_s=timeout_s)
    except Exception:  # noqa: BLE001 - offline, blocked or slow: callers handle an empty catalog
        return []
    items = data.get("data") if isinstance(data, Mapping) else None
    out: list[dict[str, Any]] = []
    for item in items or []:
        hosted = str(item.get("id") or "").strip() if isinstance(item, Mapping) else ""
        if hosted:
            out.append(
                {"id": cloud_tag_name(hosted), "provider": "ollama_cloud", "size": None, "modified_at": None, "hosted_name": hosted}
            )
    return out


def is_cloud_model_id(model_id: str, *, size_bytes: int | None = None) -> bool:
    """Return True if a model identifier targets a cloud provider or Ollama Cloud stub."""
    low = (model_id or "").strip().lower()
    if not low:
        return False
    if low.startswith(("omlx:", "mlx:", "gguf:")):
        return False
    if low.startswith((
        "chatgpt:",
        "xai-oauth:",
        "codex:",
        "agy:",
        "agy-gemini:",
        "agy-claude:",
        "agy-acp:",
        "grok:",
        "claude:",
        "gemini-cli:",
        "anthropic:",
        "openai:",
        "openrouter:",
        "gemini:",
        "google:",
        "google-ai-ultra:",
        "nous:",
        "ollama_cloud:",
    )):
        return True
    if ":" in low:
        from .optional_providers import OPTIONAL_PROVIDER_BY_ID
        pref = low.split(":", 1)[0]
        spec = OPTIONAL_PROVIDER_BY_ID.get(pref)
        if spec is not None:
            return spec.kind != "local"
    if low.endswith((":cloud", "-cloud")) or ":cloud" in low or "-cloud" in low:
        return True
    return size_bytes is not None and 0 < size_bytes < 50_000


def build_default_model(
    *,
    model: str | None = None,
    ollama_url: str | None = None,
    timeout_s: float | None = None,
    preflight_gate: Any = None,
    is_autonomous: bool = False,
    allow_local_fallback: bool = True,
) -> Any:
    """Resolve the active model provider from env, ContextVar overlay, or explicit override."""
    built = _build_default_model_inner(model=model, ollama_url=ollama_url, timeout_s=timeout_s)
    if preflight_gate is not None:
        from .preflight import PreflightGuardedModel
        if not isinstance(built, PreflightGuardedModel):
            return PreflightGuardedModel(
                built,
                gate=preflight_gate,
                is_autonomous=is_autonomous,
                allow_local_fallback=allow_local_fallback,
            )
    return built


def _build_default_model_inner(
    *,
    model: str | None = None,
    ollama_url: str | None = None,
    timeout_s: float | None = None,
) -> Any:
    from .overlay import resolve_overlaid_model

    chosen_raw = (model or os.environ.get("JAEGER_GATEWAY_OLLAMA_MODEL") or "mistral-large-4:cloud").strip()
    if chosen_raw.startswith(("chatgpt:", "xai-oauth:")):
        raise ValueError("Use Gateway plan access for subscription models.")
    overlaid = resolve_overlaid_model(chosen_raw)
    if not isinstance(overlaid, str):
        return overlaid
    chosen = overlaid.strip() or chosen_raw
    http_timeout = {} if timeout_s is None else {"timeout_s": timeout_s}
    if chosen.startswith("omlx:"):
        from .omlx import OmlxLocalModel

        return OmlxLocalModel(chosen, **http_timeout)
    if chosen.startswith("mlx:"):
        from .local_engine import MlxLocalModel

        return MlxLocalModel(chosen)
    if chosen.startswith("gguf:"):
        from .local_engine import LlamaCppChatModel

        return LlamaCppChatModel(chosen)
    if chosen.startswith("agy-acp:"):
        from .antigravity_acp import AntigravityAcpModel

        return AntigravityAcpModel(chosen, **http_timeout)
    if chosen.startswith(("codex:", "agy:", "agy-gemini:", "agy-claude:", "grok:", "claude:", "gemini-cli:")):
        from .cli_subscription import CliSubscriptionModel

        return CliSubscriptionModel(chosen, **http_timeout)
    if chosen.startswith("anthropic:"):
        return AnthropicModel(
            chosen.split(":", 1)[1],
            api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
            base_url=os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
            require_api_key=True,
            **http_timeout,
        )
    if chosen.startswith("openai:"):
        base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        # Match route readiness. Local OpenAI-compatible servers can be keyless.
        local = urllib.parse.urlsplit(base_url).hostname in ("localhost", "127.0.0.1", "::1")
        return OpenAICompatModel(
            chosen.split(":", 1)[1],
            api_key=os.environ.get("OPENAI_API_KEY", ""),
            base_url=base_url,
            require_api_key=not local,
            **http_timeout,
        )
    if chosen.startswith("openrouter:"):
        return OpenAICompatModel(
            chosen.split(":", 1)[1],
            api_key=os.environ.get("OPENROUTER_API_KEY", ""),
            base_url=os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
            require_api_key=True,
            **http_timeout,
        )
    if chosen.startswith("gemini:"):
        return OpenAICompatModel(
            chosen.split(":", 1)[1],
            api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY", ""),
            base_url=os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai"),
            require_api_key=True,
            **http_timeout,
        )
    if ":" in chosen and not chosen.startswith(("ollama:", "ollama_cloud:")):
        from .optional_providers import resolve_optional_provider_model

        optional_model = resolve_optional_provider_model(chosen, timeout_s=timeout_s)
        if optional_model is not None:
            return optional_model
    declared_cloud = chosen.startswith("ollama_cloud:")
    if chosen.startswith(("ollama:", "ollama_cloud:")):
        chosen = chosen.split(":", 1)[1]
    cloud_key = resolve_ollama_cloud_key()
    if cloud_key and (declared_cloud or is_cloud_model_id(chosen)):
        # Hosted route (hermes-agent ollama-cloud pattern): does not need the local Ollama app to be running.
        return OpenAICompatModel(
            cloud_request_name(chosen),
            api_key=cloud_key,
            base_url=ollama_cloud_base_url(),
            require_api_key=True,
            **http_timeout,
        )
    return OllamaModel(
        model=chosen,
        declared_cloud=declared_cloud,
        base_url=ollama_url or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
        timeout_s=timeout_s,
    )


__all__ = [
    "AnthropicModel",
    "OllamaModel",
    "OpenAICompatModel",
    "StreamSink",
    "bind_stream_sink",
    "build_default_model",
    "is_cloud_model_id",
]

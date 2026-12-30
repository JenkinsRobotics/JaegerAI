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
        provider_id: str = "openai",
        route_id: str = "",
    ) -> None:
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._require_api_key = require_api_key
        self._provider_id = str(provider_id or "openai").strip().lower() or "openai"
        self._route_id = str(route_id or "").strip()

    @property
    def name(self) -> str:
        return self._route_id or f"{self._provider_id}:{self._model}"

    @property
    def model_id(self) -> str:
        return self._model

    @property
    def route_id(self) -> str:
        return self._route_id or f"{self._provider_id}:{self._model}"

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
                "served_model": self._model,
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
        route_id: str = "",
    ) -> None:
        self._model = model
        self._api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._require_api_key = require_api_key
        self._route_id = str(route_id or "").strip()

    @property
    def name(self) -> str:
        return self._route_id or f"anthropic:{self._model}"

    @property
    def model_id(self) -> str:
        return self._model

    @property
    def route_id(self) -> str:
        return self._route_id or f"anthropic:{self._model}"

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
                "served_model": self._model,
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



from .providers_ollama import OllamaModel  # noqa: E402
from .providers_cloud import (  # noqa: E402
    OLLAMA_CLOUD_DEFAULT_BASE_URL,
    OLLAMA_CLOUD_HOSTED_MODELS_URL,
    _build_default_model_inner,
    build_default_model,
    cloud_request_name,
    cloud_tag_name,
    is_cloud_model_id,
    list_hosted_ollama_cloud_models,
    ollama_cloud_base_url,
    resolve_ollama_cloud_key,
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

"""OllamaModel streaming HTTP ModelPort implementation (extracted from providers.py)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from jaeger_contracts import ModelProfile

from .chat_stream import chat_tool_arguments, read_chat_deltas, validate_chat_frame
from .http_transport import ModelCallCancelled, check_cancelled, is_loopback, post_response

logger = logging.getLogger(__name__)


def _prov() -> Any:
    return sys.modules["jaeger_models.providers"]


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
                logger.debug("Suppressed exception in providers_ollama", exc_info=True)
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
            runners = _prov()._get_json(f"{self._base_url}/api/ps", timeout_s=1.0)
            window = next((int(row.get("context_length") or 0)
                           for row in runners.get("models", [])
                           if model_id in (row.get("model"), row.get("name"))), 0)
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception in providers_ollama", exc_info=True)
            window = 0
        if window <= 0:
            try:
                info = _prov()._post_json(f"{self._base_url}/api/show", {"name": model_id}, timeout_s=2.0)
                model_info = info.get("model_info") if isinstance(info, Mapping) else None
                if isinstance(model_info, Mapping):
                    for key, val in model_info.items():
                        if str(key).endswith(".context_length") and isinstance(val, (int, float)) and int(val) > 0:
                            window = int(val)
                            break
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception in providers_ollama", exc_info=True)
                window = 0
        if window <= 0 and model_id.endswith((":cloud", "-cloud")):
            window = 131_072
        return ModelProfile(model_id=model_id, provider="ollama", context_window=window)

    def list_models(self) -> list[dict[str, Any]]:
        try:
            data = _prov()._get_json(f"{self._base_url}/api/tags", timeout_s=3.0)
            return [
                {
                    "id": str(m.get("name") or ""),
                    "provider": "ollama_cloud" if _prov().is_cloud_model_id(str(m.get("name") or ""), size_bytes=m.get("size") if isinstance(m.get("size"), int) else None) else "ollama",
                    "size": m.get("size"),
                    "modified_at": m.get("modified_at"),
                }
                for m in (data.get("models") or [])
                if m.get("name")
            ]
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception in providers_ollama", exc_info=True)
            return []

    def list_running(self) -> list[dict[str, Any]]:
        """Query Ollama `/api/ps` for currently resident models and their VRAM/RAM usage."""
        try:
            data = _prov()._get_json(f"{self._base_url}/api/ps", timeout_s=2.5)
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
            logger.debug("Handled exception in providers_ollama", exc_info=True)
            return []

    def pull_model(self, model_name: str, *, timeout_s: float = 600.0) -> dict[str, Any]:
        """Pull a local or Ollama Cloud model tag via `/api/pull`."""
        target = (model_name or "").strip()
        if target.startswith("ollama:"):
            target = target.split(":", 1)[1].strip()
        if not target:
            raise ValueError("model name is required")
        t0 = time.monotonic()
        res = _prov()._post_json(
            f"{self._base_url}/api/pull",
            {"name": target, "stream": False},
            timeout_s=timeout_s,
        )
        return {
            "ok": True,
            "model": target,
            "provider": "ollama_cloud" if _prov().is_cloud_model_id(target) else "ollama",
            "status": str(res.get("status") or "success"),
            "elapsed_s": round(time.monotonic() - t0, 2),
        }

    def probe(self) -> dict[str, Any]:
        try:
            models = self.list_models()
            return {"ok": True, "url": self._base_url, "models_count": len(models)}
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception in providers_ollama", exc_info=True)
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
        sink = _prov()._stream_sink_var.get()
        emitted = False

        def forward(kind: str, delta: str) -> None:
            nonlocal emitted
            emitted = True
            if sink is not None:
                sink(kind, delta)

        delays = (0.5, 2.0, 5.0)
        for attempt in range(len(delays) + 1):
            try:
                with _prov().bind_stream_sink(forward if sink is not None else None):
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
                            logger.debug("Handled exception in providers_ollama", exc_info=True)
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

        streaming = _prov()._stream_sink_var.get() is not None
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
            payload["tools"] = _prov()._to_openai_tools(tools)

        if streaming:
            content_parts: list[str] = []
            thinking_parts: list[str] = []
            raw_calls: list[dict[str, Any]] = []
            prompt_tokens = 0
            completion_tokens = 0
            done = False
            for line in _prov()._post_stream_lines(f"{self._base_url}/api/chat", payload, timeout_s=self._timeout_s, cancel_event=cancel_event):
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise RuntimeError(f"Ollama stream error: {chunk['error']}")
                msg = chunk.get("message") or {}
                th = str(msg.get("thinking") or "")
                if th:
                    thinking_parts.append(th)
                    _prov()._emit_delta("thinking", th)
                tx = str(msg.get("content") or "")
                if tx:
                    content_parts.append(tx)
                    _prov()._emit_delta("text", tx)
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
            data = _prov()._post_json(f"{self._base_url}/api/chat", payload, timeout_s=self._timeout_s, cancel_event=cancel_event)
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



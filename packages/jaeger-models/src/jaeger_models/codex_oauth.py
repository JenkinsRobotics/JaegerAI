"""Direct ChatGPT/Codex OAuth Responses API transport using local `~/.codex/auth.json`.

Routes `codex:*` turns directly over HTTPS (`https://chatgpt.com/backend-api/codex/responses`)
with native `instructions`, true SSE streaming, and native function tool calling — avoiding
Codex CLI's built-in persona override and subprocess startup overhead. Falls back cleanly to
`codex exec` CLI on auth/transport errors via `CodexOAuthFallbackError`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

_HTTP_CLIENT_LOCK = threading.Lock()
_SHARED_HTTP_CLIENT: httpx.Client | None = None


def _get_codex_http_client() -> httpx.Client:
    global _SHARED_HTTP_CLIENT
    with _HTTP_CLIENT_LOCK:
        if _SHARED_HTTP_CLIENT is None or _SHARED_HTTP_CLIENT.is_closed:
            _SHARED_HTTP_CLIENT = httpx.Client(
                follow_redirects=False,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            )
        return _SHARED_HTTP_CLIENT

from .providers import _emit_delta, _to_openai_tools, check_cancelled

logger = logging.getLogger(__name__)

CODEX_RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
CODEX_AUTH_PATH = Path("~/.codex/auth.json")


class CodexOAuthFallbackError(RuntimeError):
    """Raised when direct ChatGPT/Codex OAuth fails and caller should fall back to CLI."""


def load_codex_oauth_credentials(auth_path: Path | None = None) -> tuple[str, str]:
    """Read `(access_token, account_id)` from local Codex CLI OAuth file (never logs secrets)."""
    path = (auth_path or CODEX_AUTH_PATH).expanduser()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CodexOAuthFallbackError("Local Codex OAuth credentials are unavailable.") from exc
    if not isinstance(raw, Mapping):
        raise CodexOAuthFallbackError("Invalid Codex OAuth credential format.")
    tokens = raw.get("tokens")
    if not isinstance(tokens, Mapping):
        raise CodexOAuthFallbackError("Codex auth.json does not contain OAuth tokens.")
    access_token = str(tokens.get("access_token") or "").strip()
    account_id = str(tokens.get("account_id") or "").strip()
    if not access_token:
        raise CodexOAuthFallbackError("Codex OAuth access_token is missing.")
    return access_token, account_id


def build_codex_responses_body(
    model_slug: str,
    messages: Sequence[Mapping[str, Any]],
    *,
    tools: Sequence[Mapping[str, Any]] | None = None,
    prompt_cache_key: str | None = None,
) -> dict[str, Any]:
    """Build an OpenAI Responses API payload with top-level `instructions` and clean history."""
    system_parts: list[str] = []
    input_items: list[dict[str, Any]] = []
    for row in messages:
        role = str(row.get("role") or "user").strip().lower()
        content = row.get("content")
        text = content if isinstance(content, str) else ""
        if role in ("system", "developer"):
            if text.strip():
                system_parts.append(text.strip())
            continue
        if role == "tool":
            call_id = str(row.get("tool_call_id") or row.get("call_id") or "").strip()
            if call_id:
                input_items.append({
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": text,
                })
            elif text.strip():
                input_items.append({"role": "user", "content": f"Tool output:\n{text}"})
            continue
        if role == "assistant":
            if text.strip():
                input_items.append({"role": "assistant", "content": text})
            for call in row.get("tool_calls") or ():
                if not isinstance(call, Mapping):
                    continue
                fn = call.get("function") if isinstance(call.get("function"), Mapping) else call
                name = str(fn.get("name") or "").strip()
                call_id = str(call.get("id") or call.get("call_id") or "").strip()
                args = fn.get("arguments", "{}")
                if name and call_id:
                    input_items.append({
                        "type": "function_call",
                        "call_id": call_id,
                        "name": name,
                        "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False),
                    })
            continue
        # Default: user message
        if text.strip():
            input_items.append({"role": "user", "content": text})

    if not input_items:
        input_items.append({"role": "user", "content": "Hello"})

    instructions = "\n\n".join(system_parts).strip() or (
        "You are Jaeger, a persistent, local-first personal AI companion running on the JaegerAI gateway."
    )
    cache_key = (prompt_cache_key or "").strip() or (
        f"jaeger-{model_slug}-{hashlib.sha256(instructions.encode('utf-8')).hexdigest()[:16]}"
    )
    body: dict[str, Any] = {
        "model": model_slug,
        "instructions": instructions,
        "input": input_items,
        "store": False,
        "stream": True,
        "prompt_cache_key": cache_key,
    }
    if tools:
        oa_tools = _to_openai_tools(list(tools))
        flat_tools: list[dict[str, Any]] = []
        for t in oa_tools:
            fn = t.get("function") if isinstance(t, Mapping) else None
            if not isinstance(fn, Mapping) or not fn.get("name"):
                continue
            flat_tools.append({
                "type": "function",
                "name": str(fn["name"]),
                "description": str(fn.get("description") or ""),
                "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
            })
        if flat_tools:
            body["tools"] = flat_tools
            body["tool_choice"] = "auto"
    return body


def _parse_completed_response(
    response: Mapping[str, Any],
    *,
    model_id: str,
    streamed_text: list[str],
    streamed_thinking: list[str],
) -> dict[str, Any]:
    text_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for item in response.get("output") or ():
        if not isinstance(item, Mapping):
            continue
        itype = item.get("type")
        if itype == "function_call":
            raw_args = item.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except (ValueError, TypeError):
                parsed_args = {"_raw": str(raw_args)}
            tool_calls.append({
                "id": str(item.get("call_id") or item.get("id") or f"call_{int(time.time() * 1000)}"),
                "name": str(item.get("name") or ""),
                "arguments": parsed_args if isinstance(parsed_args, dict) else {"value": parsed_args},
            })
        elif itype == "message":
            for part in item.get("content") or ():
                if isinstance(part, Mapping) and part.get("type") == "output_text":
                    t = str(part.get("text") or "")
                    if t:
                        text_parts.append(t)

    final_text = "".join(text_parts).strip() or "".join(streamed_text).strip()
    thinking = "".join(streamed_thinking).strip()
    raw_usage = response.get("usage") if isinstance(response.get("usage"), Mapping) else {}
    in_details = raw_usage.get("input_tokens_details") if isinstance(raw_usage.get("input_tokens_details"), Mapping) else {}
    usage = {
        "prompt_tokens": int(raw_usage.get("input_tokens") or 0),
        "completion_tokens": int(raw_usage.get("output_tokens") or 0),
        "cached_tokens": int(in_details.get("cached_tokens") or 0),
    }
    return {
        "content": final_text,
        "tool_calls": tool_calls,
        "thinking": thinking,
        "model": model_id,
        "served_model": str(response.get("model") or model_id),
        "streamed": bool(streamed_text or streamed_thinking),
        "transport": "codex_oauth",
        "usage": usage,
    }


def _consume_codex_sse_line(
    line: str,
    streamed_text: list[str],
    streamed_thinking: list[str],
) -> Mapping[str, Any] | None:
    if not line or not line.startswith("data:"):
        return None
    payload_str = line[5:].strip()
    if not payload_str or payload_str == "[DONE]":
        return None
    try:
        ev = json.loads(payload_str)
    except ValueError:
        logger.debug("Skipping non-JSON SSE event from Codex OAuth", exc_info=True)
        return None
    if not isinstance(ev, Mapping):
        return None
    etype = str(ev.get("type") or "")
    if etype == "response.output_text.delta":
        delta = str(ev.get("delta") or "")
        if delta:
            streamed_text.append(delta)
            _emit_delta("text", delta)
    elif etype in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
        delta = str(ev.get("delta") or "")
        if delta:
            streamed_thinking.append(delta)
            _emit_delta("thinking", delta)
    elif etype in ("error", "response.failed", "response.incomplete"):
        err_obj = (ev.get("response") or {}).get("error") or ev.get("error") or ev
        raise CodexOAuthFallbackError(f"Codex OAuth stream error: {err_obj}")
    elif etype == "response.completed":
        raw_resp = ev.get("response")
        return raw_resp if isinstance(raw_resp, Mapping) else None
    return None


def complete_codex_oauth(
    model_id: str,
    model_slug: str,
    messages: Sequence[Mapping[str, Any]],
    *,
    tools: Sequence[Mapping[str, Any]] | None = None,
    cancel_event: Any = None,
    timeout_s: float = 120.0,
    auth_path: Path | None = None,
    prompt_cache_key: str | None = None,
) -> dict[str, Any]:
    """Stream one turn directly through ChatGPT/Codex OAuth Responses API."""
    check_cancelled(cancel_event)
    access_token, account_id = load_codex_oauth_credentials(auth_path)
    body = build_codex_responses_body(
        model_slug,
        messages,
        tools=tools,
        prompt_cache_key=prompt_cache_key,
    )
    headers = {
        "Authorization": f"Bearer {access_token}",
        "OpenAI-Beta": "responses=experimental",
        "Accept": "text/event-stream",
        "Content-Type": "application/json",
        "User-Agent": "JaegerAI/0.0.9",
    }
    if account_id:
        headers["chatgpt-account-id"] = account_id

    endpoint = os.environ.get("JAEGER_CODEX_RESPONSES_URL", "").strip() or CODEX_RESPONSES_URL
    streamed_text: list[str] = []
    streamed_thinking: list[str] = []
    completed: Mapping[str, Any] | None = None

    try:
        client = _get_codex_http_client()
        with client.stream(
            "POST",
            endpoint,
            headers=headers,
            json=body,
            timeout=httpx.Timeout(connect=15.0, read=timeout_s, write=30.0, pool=15.0),
        ) as resp:
            if resp.status_code != 200:
                detail = resp.read().decode("utf-8", errors="ignore")[:240]
                raise CodexOAuthFallbackError(f"Codex OAuth HTTP {resp.status_code}: {detail}")
            for line in resp.iter_lines():
                check_cancelled(cancel_event)
                done = _consume_codex_sse_line(line, streamed_text, streamed_thinking)
                if done is not None:
                    completed = done
    except CodexOAuthFallbackError:
        raise
    except httpx.HTTPError as exc:
        raise CodexOAuthFallbackError(f"Codex OAuth transport error: {exc}") from exc

    if completed is None:
        if streamed_text:
            return {
                "content": "".join(streamed_text).strip(),
                "tool_calls": [],
                "thinking": "".join(streamed_thinking).strip(),
                "model": model_id,
                "served_model": model_slug,
                "streamed": True,
                "transport": "codex_oauth",
                "usage": {},
            }
        raise CodexOAuthFallbackError("Codex OAuth stream ended without a completed response.")

    return _parse_completed_response(
        completed,
        model_id=model_id,
        streamed_text=streamed_text,
        streamed_thinking=streamed_thinking,
    )

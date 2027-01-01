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
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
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

from .cache_health import compute_prefix_fingerprint, get_prefix_divergence_tracker
from .providers import PartialModelStreamError, _emit_delta, _to_openai_tools, check_cancelled, emit_activity_heartbeat
from .reasoning_effort import clamp_reasoning_effort, normalize_reasoning_effort

logger = logging.getLogger(__name__)

CODEX_RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
CODEX_MODELS_URL = "https://chatgpt.com/backend-api/codex/models"
CODEX_OAUTH_TOKEN_URL = "https://auth.openai.com/oauth/token"
CODEX_OAUTH_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
CODEX_AUTH_PATH = Path("~/.codex/auth.json")
_VALID_CODEX_EFFORTS = frozenset({"none", "low", "medium", "high", "xhigh", "max"})
_MODELS_CACHE_LOCK = threading.Lock()
_MODELS_CACHE_TS: float = 0.0
_MODELS_CACHE: list[dict[str, Any]] = []


_REFRESH_LOCK = threading.Lock()


class CodexOAuthFallbackError(RuntimeError):
    """Raised when direct ChatGPT/Codex OAuth fails and caller should fall back to CLI."""

    def __init__(self, message: str, *, emitted_delta: bool = False) -> None:
        super().__init__(message)
        self.emitted_delta = bool(emitted_delta)


def _read_codex_auth_file(auth_path: Path | None = None) -> tuple[Path, dict[str, Any]]:
    path = (auth_path or CODEX_AUTH_PATH).expanduser()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CodexOAuthFallbackError("Local Codex OAuth credentials are unavailable.") from exc
    if not isinstance(raw, Mapping):
        raise CodexOAuthFallbackError("Invalid Codex OAuth credential format.")
    return path, dict(raw)


def load_codex_oauth_credentials(auth_path: Path | None = None) -> tuple[str, str]:
    """Read `(access_token, account_id)` from local Codex CLI OAuth file (never logs secrets)."""
    _path, raw = _read_codex_auth_file(auth_path)
    tokens = raw.get("tokens")
    if not isinstance(tokens, Mapping):
        raise CodexOAuthFallbackError("Codex auth.json does not contain OAuth tokens.")
    access_token = str(tokens.get("access_token") or "").strip()
    account_id = str(tokens.get("account_id") or "").strip()
    if not access_token:
        raise CodexOAuthFallbackError("Codex OAuth access_token is missing.")
    return access_token, account_id


def refresh_codex_oauth_credentials(
    auth_path: Path | None = None,
    *,
    timeout_s: float = 20.0,
    stale_access_token: str | None = None,
) -> tuple[str, str]:
    """Refresh ChatGPT/Codex OAuth access_token using stored refresh_token and persist atomically."""
    with _REFRESH_LOCK:
        path, raw = _read_codex_auth_file(auth_path)
        tokens = raw.get("tokens")
        if not isinstance(tokens, Mapping):
            raise CodexOAuthFallbackError("Codex auth.json does not contain OAuth tokens.")
        current_access = str(tokens.get("access_token") or "").strip()
        account_id = str(tokens.get("account_id") or "").strip()
        if stale_access_token and current_access and current_access != stale_access_token:
            return current_access, account_id
        refresh_token = str(tokens.get("refresh_token") or "").strip()
        if not refresh_token:
            raise CodexOAuthFallbackError("Codex OAuth refresh_token is unavailable.")
        token_url = os.environ.get("JAEGER_CODEX_TOKEN_URL", "").strip() or CODEX_OAUTH_TOKEN_URL
        try:
            client = _get_codex_http_client()
            resp = client.post(
                token_url,
                data={
                    "grant_type": "refresh_token",
                    "client_id": CODEX_OAUTH_CLIENT_ID,
                    "refresh_token": refresh_token,
                },
                headers={"Accept": "application/json", "User-Agent": "JaegerAI/0.0.9"},
                timeout=httpx.Timeout(connect=10.0, read=timeout_s, write=10.0, pool=10.0),
            )
        except httpx.HTTPError as exc:
            raise CodexOAuthFallbackError(f"Codex OAuth token refresh transport error: {exc}") from exc
        if resp.status_code != 200:
            raise CodexOAuthFallbackError(f"Codex OAuth token refresh failed (HTTP {resp.status_code}).")
        try:
            payload = resp.json()
        except ValueError as exc:
            raise CodexOAuthFallbackError("Codex OAuth token refresh returned invalid JSON.") from exc
        new_access = str(payload.get("access_token") or "").strip() if isinstance(payload, Mapping) else ""
        if not new_access:
            raise CodexOAuthFallbackError("Codex OAuth token refresh missing access_token.")
        updated_tokens = dict(tokens)
        updated_tokens["access_token"] = new_access
        if isinstance(payload, Mapping) and str(payload.get("refresh_token") or "").strip():
            updated_tokens["refresh_token"] = str(payload["refresh_token"]).strip()
        if isinstance(payload, Mapping) and str(payload.get("id_token") or "").strip():
            updated_tokens["id_token"] = str(payload["id_token"]).strip()
        raw["tokens"] = updated_tokens
        raw["last_refresh"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        tmp_path = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}")
        try:
            tmp_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
        except OSError:
            logger.debug("Could not persist refreshed Codex OAuth tokens to %s", path, exc_info=True)
            tmp_path.unlink(missing_ok=True)
        return new_access, account_id


def _format_codex_display_name(slug: str, raw_display: str = "") -> str:
    """Format clean display labels like `GPT-6.3 Astra` from Codex catalog metadata."""
    cleaned = str(raw_display or "").strip()
    if cleaned:
        # Normalize `GPT-6.3-Astra` -> `GPT-6.3 Astra` for crisp picker readability.
        parts = cleaned.split("-")
        if len(parts) >= 3 and parts[0].upper() == "GPT":
            return f"{parts[0]}-{parts[1]} " + " ".join(parts[2:])
        return cleaned
    tokens = str(slug or "").strip().split("-")
    if len(tokens) >= 2 and tokens[0].lower() == "gpt":
        head = f"GPT-{tokens[1]}"
        tail = " ".join(t.upper() if t.lower().endswith("k") and t[:-1].isdigit() else t.capitalize() for t in tokens[2:])
        return f"{head} {tail}".strip()
    return slug


def parse_codex_models_payload(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Parse ChatGPT Codex `/models` response into priority-sorted visible model entries."""
    raw_models = payload.get("models")
    if not isinstance(raw_models, list):
        return []
    sortable: list[tuple[int, str, dict[str, Any]]] = []
    seen: set[str] = set()
    for item in raw_models:
        if not isinstance(item, Mapping):
            continue
        slug = str(item.get("slug") or "").strip()
        if not slug or slug in seen:
            continue
        vis = str(item.get("visibility") or "list").strip().lower()
        if vis in {"hide", "hidden"}:
            continue
        seen.add(slug)
        prio = item.get("priority")
        rank = int(prio) if isinstance(prio, (int, float)) else 10_000
        efforts: list[str] = []
        for lvl in item.get("supported_reasoning_levels") or ():
            val = lvl.get("effort") if isinstance(lvl, Mapping) else lvl
            norm = normalize_reasoning_effort(val, default=None)
            if norm and norm not in efforts:
                efforts.append(norm)
        ctx_raw = item.get("context_window")
        entry: dict[str, Any] = {
            "slug": slug,
            "label": _format_codex_display_name(slug, str(item.get("display_name") or "")),
            "priority": rank,
        }
        if isinstance(ctx_raw, int) and ctx_raw > 0:
            entry["context_window"] = ctx_raw
        if efforts:
            entry["supported_efforts"] = efforts
        sortable.append((rank, slug, entry))
    sortable.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in sortable]


def fetch_codex_oauth_models(
    *,
    auth_path: Path | None = None,
    cache_ttl_s: float = 60.0,
    force_refresh: bool = False,
    timeout_s: float = 8.0,
) -> list[dict[str, Any]]:
    """Fetch live ChatGPT/Codex account models sorted by priority (newest-first)."""
    global _MODELS_CACHE_TS, _MODELS_CACHE
    now = time.monotonic()
    with _MODELS_CACHE_LOCK:
        if not force_refresh and _MODELS_CACHE and (now - _MODELS_CACHE_TS) < cache_ttl_s:
            return [dict(item) for item in _MODELS_CACHE]
    try:
        access_token, account_id = load_codex_oauth_credentials(auth_path)
    except CodexOAuthFallbackError:
        logger.debug("Codex OAuth credentials unavailable for /models discovery", exc_info=True)
        return []
    models_url = os.environ.get("JAEGER_CODEX_MODELS_URL", "").strip() or CODEX_MODELS_URL
    client = _get_codex_http_client()
    for attempt in range(2):
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "User-Agent": "JaegerAI/0.0.9",
        }
        if account_id:
            headers["ChatGPT-Account-ID"] = account_id
        for cv in ("99.0.0", "0.0.0"):
            try:
                resp = client.get(
                    f"{models_url}?client_version={cv}",
                    headers=headers,
                    timeout=httpx.Timeout(connect=5.0, read=timeout_s, write=5.0, pool=5.0),
                )
            except httpx.HTTPError:
                logger.debug("Codex OAuth /models probe failed for client_version=%s", cv, exc_info=True)
                break
            if resp.status_code == 401 and attempt == 0:
                try:
                    access_token, account_id = refresh_codex_oauth_credentials(auth_path)
                except CodexOAuthFallbackError:
                    logger.debug("Codex OAuth token refresh failed during /models discovery", exc_info=True)
                    return []
                break
            if resp.status_code != 200:
                continue
            try:
                parsed = parse_codex_models_payload(resp.json())
            except ValueError:
                logger.debug("Invalid JSON from Codex OAuth /models for client_version=%s", cv, exc_info=True)
                continue
            if parsed:
                with _MODELS_CACHE_LOCK:
                    _MODELS_CACHE_TS = time.monotonic()
                    _MODELS_CACHE = [dict(item) for item in parsed]
                return parsed
    with _MODELS_CACHE_LOCK:
        return [dict(item) for item in _MODELS_CACHE]


def _parse_codex_rate_limits_payload(rate_limits: Mapping[str, Any], *, now: float | None = None) -> dict[str, Any] | None:
    """Convert Codex rollout `rate_limits` payload into Jaeger's `provider_usage` schema."""
    ts = time.time() if now is None else float(now)
    windows: list[tuple[float, float | None, int | None]] = []
    for key in ("primary", "secondary"):
        win = rate_limits.get(key)
        if not isinstance(win, Mapping):
            continue
        used = win.get("used_percent")
        if not isinstance(used, (int, float)):
            continue
        reset_raw = win.get("resets_at")
        reset_ep = float(reset_raw) if isinstance(reset_raw, (int, float)) and reset_raw > 0 else None
        if reset_ep is not None and reset_ep <= ts:
            rem = 100.0
            reset_ep = None
        else:
            rem = round(max(0.0, min(100.0, 100.0 - float(used))), 1)
        win_min = int(win["window_minutes"]) if isinstance(win.get("window_minutes"), (int, float)) else None
        windows.append((rem, reset_ep, win_min))
    if not windows:
        return None
    rem, reset_ep, win_min = min(windows, key=lambda item: item[0])
    out: dict[str, Any] = {
        "remaining_percent": rem,
        "used_percent": round(max(0.0, min(100.0, 100.0 - rem)), 1),
        "plan": str(rate_limits.get("plan_type") or ""),
        "source": "codex_rollout_live",
    }
    if win_min is not None:
        out["window_minutes"] = win_min
    if reset_ep is not None:
        out["resets_at"] = datetime.fromtimestamp(reset_ep, tz=timezone.utc).isoformat()
        out["resets_at_epoch"] = reset_ep
    return out


def read_codex_rate_limits(*, sessions_dir: Path | None = None, now: float | None = None) -> dict[str, Any] | None:
    """Read the latest ChatGPT/Codex rate-limit snapshot from local Codex session rollouts."""
    root = sessions_dir or Path("~/.codex/sessions").expanduser()
    try:
        if not root.is_dir():
            return None
        files = sorted(root.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        logger.debug("Could not scan Codex sessions directory %s", root, exc_info=True)
        return None
    for path in files[:5]:
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            logger.debug("Could not read Codex rollout file %s", path, exc_info=True)
            continue
        for raw in reversed(lines):
            if "rate_limits" not in raw:
                continue
            try:
                obj = json.loads(raw)
            except ValueError:
                logger.debug("Skipping malformed Codex rollout line in %s", path, exc_info=True)
                continue
            if not isinstance(obj, Mapping):
                continue
            payload = obj.get("payload") if isinstance(obj.get("payload"), Mapping) else obj
            rl = payload.get("rate_limits")
            if isinstance(rl, Mapping):
                parsed = _parse_codex_rate_limits_payload(rl, now=now)
                if parsed is not None:
                    return parsed
    return None


def _canonical_tools_json(flat_tools: Sequence[Mapping[str, Any]]) -> str:
    sorted_for_key = sorted(flat_tools, key=lambda t: str(t.get("name") or t.get("type") or ""))
    return json.dumps(sorted_for_key, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _bounded_cache_key(explicit_key: str | None, *, scope: str, instructions: str, flat_tools: Sequence[Mapping[str, Any]]) -> str:
    raw = (explicit_key or "").strip()
    if raw and len(raw) <= 64:
        return raw
    tools_part = _canonical_tools_json(flat_tools) if flat_tools else ""
    seed = f"{raw or scope}\x00{instructions}\x00{tools_part}"
    return "pck_" + hashlib.sha256(seed.encode("utf-8", errors="replace")).hexdigest()[:24]


def _replayable_reasoning_items(row: Mapping[str, Any], *, model_slug: str) -> list[dict[str, Any]]:
    raw_items = row.get("codex_reasoning_items")
    if not isinstance(raw_items, Sequence) or isinstance(raw_items, (str, bytes)):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, Mapping) or item.get("type") != "reasoning":
            continue
        issuer_model = str(item.get("_issuer_model") or "").strip()
        if issuer_model and model_slug and issuer_model != model_slug:
            continue
        wire = {str(k): v for k, v in item.items() if not str(k).startswith("_")}
        if wire.get("encrypted_content") or wire.get("summary") is not None:
            out.append(wire)
    return out


def build_codex_responses_body(
    model_slug: str,
    messages: Sequence[Mapping[str, Any]],
    *,
    tools: Sequence[Mapping[str, Any]] | None = None,
    prompt_cache_key: str | None = None,
    session_id: str | None = None,
    reasoning_effort: str | None = None,
    replay_encrypted_reasoning: bool = True,
    tool_choice: str | None = None,
) -> dict[str, Any]:
    """Build an OpenAI Responses API payload with encrypted-reasoning replay and KV-cache stability."""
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
            if replay_encrypted_reasoning:
                input_items.extend(_replayable_reasoning_items(row, model_slug=model_slug))
            if text.strip():
                input_items.append({"role": "assistant", "content": text})
            for call in row.get("tool_calls") or ():
                if not isinstance(call, Mapping):
                    continue
                fn = call.get("function") if isinstance(call.get("function"), Mapping) else call
                name = str(fn.get("name") or "").strip()
                call_id = str(call.get("id") or call.get("call_id") or "").strip()
                raw_args = call.get("raw_arguments")
                args = fn.get("arguments", "{}")
                if isinstance(raw_args, str) and raw_args:
                    serialized_args = raw_args
                elif isinstance(args, str):
                    serialized_args = args
                else:
                    serialized_args = json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                if name and call_id:
                    input_items.append({
                        "type": "function_call",
                        "call_id": call_id,
                        "name": name,
                        "arguments": serialized_args,
                    })
            continue
        # Default: user message (supports both plain text and OpenAI multimodal content blocks)
        if isinstance(content, list):
            parts: list[dict[str, Any]] = []
            for part in content:
                if not isinstance(part, Mapping):
                    continue
                ptype = str(part.get("type") or "").strip().lower()
                if ptype in ("text", "input_text") and str(part.get("text") or "").strip():
                    parts.append({"type": "input_text", "text": str(part["text"])})
                elif ptype in ("image_url", "input_image"):
                    raw_url = part.get("image_url")
                    url = str(raw_url.get("url") if isinstance(raw_url, Mapping) else raw_url or "").strip()
                    if url:
                        parts.append({"type": "input_image", "image_url": url})
            if parts:
                input_items.append({"role": "user", "content": parts})
        elif text.strip():
            input_items.append({"role": "user", "content": text})

    if not input_items:
        input_items.append({"role": "user", "content": "Hello"})

    instructions = "\n\n".join(system_parts).strip() or (
        "You are Jaeger, a helpful personal AI partner."
    )
    flat_tools: list[dict[str, Any]] = []
    if tools:
        oa_tools = _to_openai_tools(list(tools))
        for t in oa_tools:
            fn = t.get("function") if isinstance(t, Mapping) else None
            if not isinstance(fn, Mapping) or not fn.get("name"):
                continue
            flat_tools.append({
                "type": "function",
                "name": str(fn["name"]),
                # This brief carries user-defined schemas and optional nested batches.
                # Strict generation would force absent fields to [] and schemas to {}.
                **({"strict": False} if fn["name"] == "delegate_task" else {}),
                "description": str(fn.get("description") or ""),
                "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
            })

    scope = (session_id or "").strip() or model_slug
    cache_key = _bounded_cache_key(prompt_cache_key, scope=scope, instructions=instructions, flat_tools=flat_tools)
    requested_effort = normalize_reasoning_effort(reasoning_effort, default="medium") or "medium"
    effort = clamp_reasoning_effort(requested_effort, provider="codex", model=model_slug) or "medium"
    if effort not in _VALID_CODEX_EFFORTS:
        effort = "medium"

    body: dict[str, Any] = {
        "model": model_slug,
        "instructions": instructions,
        "input": input_items,
        "store": False,
        "stream": True,
        "include": ["reasoning.encrypted_content"],
        "reasoning": {"effort": effort, "summary": "auto"},
        "prompt_cache_key": cache_key,
    }
    if flat_tools:
        body["tools"] = flat_tools
        body["tool_choice"] = tool_choice or "auto"
    return body


def _extract_reasoning_item(item: Mapping[str, Any], issuer_slug: str) -> dict[str, Any] | None:
    rec: dict[str, Any] = {"type": "reasoning", "_issuer_model": issuer_slug}
    if item.get("id"):
        rec["id"] = str(item["id"])
    if item.get("encrypted_content"):
        rec["encrypted_content"] = str(item["encrypted_content"])
    if "summary" in item:
        rec["summary"] = list(item["summary"]) if isinstance(item["summary"], list) else []
    return rec if (rec.get("encrypted_content") or rec.get("summary")) else None


def _extract_message_text(item: Mapping[str, Any]) -> list[str]:
    parts: list[str] = []
    for part in item.get("content") or ():
        if isinstance(part, Mapping) and part.get("type") == "output_text":
            t = str(part.get("text") or "")
            if t:
                parts.append(t)
    return parts


def _parse_completed_response(
    response: Mapping[str, Any],
    *,
    model_id: str,
    model_slug: str = "",
    streamed_text: list[str],
    streamed_thinking: list[str],
) -> dict[str, Any]:
    text_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    reasoning_items: list[dict[str, Any]] = []
    issuer_slug = model_slug or (model_id.split(":", 1)[1] if ":" in model_id else model_id)
    for item in response.get("output") or ():
        if not isinstance(item, Mapping):
            continue
        itype = item.get("type")
        if itype == "reasoning":
            rec = _extract_reasoning_item(item, issuer_slug)
            if rec is not None:
                reasoning_items.append(rec)
        elif itype == "function_call":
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
            text_parts.extend(_extract_message_text(item))

    final_text = "".join(text_parts).strip() or "".join(streamed_text).strip()
    thinking = "".join(streamed_thinking).strip()
    raw_usage = response.get("usage") if isinstance(response.get("usage"), Mapping) else {}
    in_details = raw_usage.get("input_tokens_details") if isinstance(raw_usage.get("input_tokens_details"), Mapping) else {}
    usage = {
        "prompt_tokens": int(raw_usage.get("input_tokens") or 0),
        "completion_tokens": int(raw_usage.get("output_tokens") or 0),
        "cached_tokens": int(in_details.get("cached_tokens") or 0),
    }
    out: dict[str, Any] = {
        "content": final_text,
        "tool_calls": tool_calls,
        "thinking": thinking,
        "model": model_id,
        "served_model": str(response.get("model") or model_id),
        "streamed": bool(streamed_text or streamed_thinking),
        "transport": "codex_oauth",
        "usage": usage,
    }
    if reasoning_items:
        out["codex_reasoning_items"] = reasoning_items
    return out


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
    if etype:
        emit_activity_heartbeat(f"codex_sse:{etype}")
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
        raise CodexOAuthFallbackError(
            f"Codex OAuth stream error: {err_obj}",
            emitted_delta=bool(streamed_text or streamed_thinking),
        )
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
    session_id: str | None = None,
    reasoning_effort: str | None = None,
    tool_choice: str | None = None,
) -> dict[str, Any]:
    """Stream one turn directly through ChatGPT/Codex OAuth Responses API."""
    check_cancelled(cancel_event)
    access_token, account_id = load_codex_oauth_credentials(auth_path)
    body = build_codex_responses_body(
        model_slug,
        messages,
        tools=tools,
        prompt_cache_key=prompt_cache_key,
        session_id=session_id,
        reasoning_effort=reasoning_effort,
        replay_encrypted_reasoning=True,
        tool_choice=tool_choice,
    )
    fp = compute_prefix_fingerprint(
        provider="codex_oauth",
        model=model_slug,
        session_id=str(session_id or ""),
        prompt_cache_key=str(body.get("prompt_cache_key") or ""),
        instructions=str(body.get("instructions") or ""),
        tools=body.get("tools") or (),
        input_items=body.get("input") or (),
    )
    div = get_prefix_divergence_tracker().record(fp)
    if div is not None:
        logger.debug(
            "Codex prefix divergence on session=%s step=%d reasons=%s matched=%d/%d",
            div.session_id,
            div.step_index,
            ",".join(div.reasons),
            div.matched_prefix_items,
            div.previous_item_count,
        )

    endpoint = os.environ.get("JAEGER_CODEX_RESPONSES_URL", "").strip() or CODEX_RESPONSES_URL
    streamed_text: list[str] = []
    streamed_thinking: list[str] = []
    completed: Mapping[str, Any] | None = None
    sticky_sid = str(session_id or "").strip()

    def _stream_once(tok: str, acct: str, req_body: dict[str, Any]) -> tuple[int, str, Mapping[str, Any] | None]:
        req_headers = {
            "Authorization": f"Bearer {tok}",
            "OpenAI-Beta": "responses=experimental",
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
            "User-Agent": "JaegerAI/0.0.9",
            "originator": "jaeger-ai",
        }
        if acct:
            req_headers["chatgpt-account-id"] = acct
        if sticky_sid:
            req_headers["session_id"] = sticky_sid
            req_headers["x-client-request-id"] = sticky_sid
        done_resp: Mapping[str, Any] | None = None
        client = _get_codex_http_client()
        with client.stream(
            "POST",
            endpoint,
            headers=req_headers,
            json=req_body,
            timeout=httpx.Timeout(connect=15.0, read=timeout_s, write=30.0, pool=15.0),
        ) as resp:
            if resp.status_code != 200:
                return resp.status_code, resp.read().decode("utf-8", errors="ignore")[:240], None
            for line in resp.iter_lines():
                check_cancelled(cancel_event)
                done = _consume_codex_sse_line(line, streamed_text, streamed_thinking)
                if done is not None:
                    done_resp = done
        return 200, "", done_resp

    try:
        status_code, detail, completed = _stream_once(access_token, account_id, body)
        if status_code == 401:
            access_token, account_id = refresh_codex_oauth_credentials(auth_path, stale_access_token=access_token)
            streamed_text.clear()
            streamed_thinking.clear()
            status_code, detail, completed = _stream_once(access_token, account_id, body)
        if status_code == 400 and ("encrypted_content" in detail.lower() or "reasoning" in detail.lower()):
            logger.debug("Codex OAuth rejected replayed reasoning blob; retrying without encrypted reasoning replay")
            fallback_body = build_codex_responses_body(
                model_slug,
                messages,
                tools=tools,
                prompt_cache_key=prompt_cache_key,
                session_id=session_id,
                reasoning_effort=reasoning_effort,
                replay_encrypted_reasoning=False,
                tool_choice=tool_choice,
            )
            streamed_text.clear()
            streamed_thinking.clear()
            status_code, detail, completed = _stream_once(access_token, account_id, fallback_body)
        if status_code != 200:
            raise CodexOAuthFallbackError(
                f"Codex OAuth HTTP {status_code}: {detail}",
                emitted_delta=bool(streamed_text or streamed_thinking),
            )
    except CodexOAuthFallbackError:
        raise
    except httpx.HTTPError as exc:
        raise CodexOAuthFallbackError(
            f"Codex OAuth transport error: {exc}",
            emitted_delta=bool(streamed_text or streamed_thinking),
        ) from exc

    if completed is None:
        if streamed_text or streamed_thinking:
            raise PartialModelStreamError("Codex OAuth stream ended prematurely without response.completed.")
        raise CodexOAuthFallbackError("Codex OAuth stream ended without a completed response.")

    return _parse_completed_response(
        completed,
        model_id=model_id,
        model_slug=model_slug,
        streamed_text=streamed_text,
        streamed_thinking=streamed_thinking,
    )

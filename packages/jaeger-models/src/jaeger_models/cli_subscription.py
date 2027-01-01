"""Subscription-backed CLI model adapters (`codex:`, `grok:`, `claude:`, `gemini-cli:`).

Allows JaegerAI to route chat turns through the user's own installed, locally
authenticated subscription CLIs (ChatGPT via Codex CLI, xAI via Grok CLI,
Anthropic via Claude Code CLI, Google via Gemini CLI) with zero paid API keys.

Layering invariant: lives in `jaeger-models` and imports only stdlib + sibling
`jaeger_models` / `jaeger_contracts` modules.
"""
from __future__ import annotations

import concurrent.futures
import io
import json
import logging
import os
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from jaeger_contracts import ModelProfile

from .antigravity_cli import (
    discover_agy_subscription_models,
    find_agy_binary,
    parse_agy_json_output,
    parse_agy_stream_line,
    resolve_agy_effort_slug,
)
from .cli_subscription_binary import (
    _find_binary as _find_binary,
    scrub_subscription_cli_env,
)
from .codex_oauth import (
    CodexOAuthFallbackError,
    complete_codex_oauth,
    fetch_codex_oauth_models,
    read_codex_rate_limits,
)
from .grok_cli import discover_grok_subscription_models
from .http_transport import ModelCallCancelled
from .providers import PartialModelStreamError, _emit_delta, check_cancelled, emit_activity_heartbeat
from .structured_tools import (
    ToolTagStreamFilter,
    extract_structured_tool_calls_with_error,
    format_assistant_tool_calls,
    render_tools_protocol_block,
    tool_schema_names,
)

logger = logging.getLogger(__name__)

__all__ = [
    "CLI_SUBSCRIPTION_PREFIXES",
    "CliSubscriptionModel",
    "discover_cli_subscription_models",
    "subscription_bucket_fallbacks",
]

CLI_SUBSCRIPTION_PREFIXES: tuple[str, ...] = (
    "codex:",
    "agy:",
    "agy-gemini:",
    "agy-claude:",
    "agy-acp:",
    "grok:",
    "claude:",
    "gemini-cli:",
)

# Curated offline fallback for ChatGPT/Codex OAuth (newest-first). Live discovery
# (`fetch_codex_oauth_models`) replaces this whenever `~/.codex/auth.json` reaches the API.
_DEFAULT_CODEX_MODELS: tuple[tuple[str, str], ...] = (
    ("gpt-6.3-astra", "GPT-6.3 Astra"),
    ("gpt-6.2-astra", "GPT-6.2 Astra"),
    ("gpt-6.2-sol", "GPT-6.2 Sol"),
    ("gpt-6.1-terra", "GPT-6.1 Terra"),
    ("gpt-6.1-sol", "GPT-6.1 Sol"),
    ("gpt-6-astra", "GPT-6 Astra"),
    ("gpt-6-sol", "GPT-6 Sol"),
    ("gpt-6-luna", "GPT-6 Luna"),
    ("gpt-5.6-sol", "GPT-5.6 Sol"),
    ("gpt-5.6-terra", "GPT-5.6 Terra"),
    ("gpt-5.6-luna", "GPT-5.6 Luna"),
)


def _has_file(rel: str) -> bool:
    p = Path(rel).expanduser()
    try:
        return p.is_file() and p.stat().st_size > 2
    except OSError:
        logger.debug("Could not stat local CLI auth file %s", p, exc_info=True)
        return False


def _codex_authenticated() -> bool:
    return _has_file("~/.codex/auth.json")


def _claude_authenticated() -> bool:
    p = Path("~/.claude/.credentials.json").expanduser()
    try:
        if not p.is_file():
            return False
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.debug("Could not read Claude CLI credentials file %s", p, exc_info=True)
        return False
    if not isinstance(data, Mapping):
        return False
    oauth = data.get("claudeAiOauth")
    if not isinstance(oauth, Mapping) or not oauth.get("accessToken"):
        return False
    expires_at = oauth.get("expiresAt")
    if isinstance(expires_at, (int, float)) and expires_at > 0:
        exp_s = expires_at / 1000.0 if expires_at > 1e11 else float(expires_at)
        if exp_s <= time.time():
            return False
    return True


def _gemini_cli_authenticated() -> bool:
    return _has_file("~/.gemini/oauth_creds.json")


def discover_cli_subscription_models() -> list[dict[str, Any]]:
    """Return catalog entries for installed subscription CLIs on this machine."""
    out: list[dict[str, Any]] = []
    codex_ready = _codex_authenticated()
    if codex_ready or (_find_binary("codex") and codex_ready):
        codex_usage = read_codex_rate_limits()
        live_codex = fetch_codex_oauth_models() if codex_ready else []
        if live_codex:
            for item in live_codex:
                slug = str(item["slug"])
                row: dict[str, Any] = {
                    "id": f"codex:{slug}",
                    "provider": "codex",
                    "label": str(item.get("label") or slug),
                    "available": True,
                    "billing_mode": "included",
                    "auth_method": "oauth_subscription",
                }
                if item.get("context_window"):
                    row["context_window"] = int(item["context_window"])
                if item.get("supported_efforts"):
                    row["supported_efforts"] = list(item["supported_efforts"])
                if codex_usage:
                    row["provider_usage"] = dict(codex_usage)
                out.append(row)
        else:
            for slug, label in _DEFAULT_CODEX_MODELS:
                row = {
                    "id": f"codex:{slug}",
                    "provider": "codex",
                    "label": label,
                    "available": True,
                    "billing_mode": "included",
                    "auth_method": "subscription_cli",
                }
                if codex_usage:
                    row["provider_usage"] = dict(codex_usage)
                out.append(row)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_grok = pool.submit(discover_grok_subscription_models)
        f_agy = pool.submit(discover_agy_subscription_models)
        out.extend(f_grok.result())
        out.extend(f_agy.result())
    if _find_binary("claude") and _claude_authenticated():
        out.append(
            {
                "id": "claude:default",
                "provider": "claude",
                "label": "Claude (Subscription CLI)",
                "available": True,
                "billing_mode": "included",
                "auth_method": "subscription_cli",
            }
        )
    if (
        _find_binary("gemini")
        and _gemini_cli_authenticated()
        and (os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("JAEGER_ENABLE_GEMINI_CLI") == "1")
    ):
        out.append(
            {
                "id": "gemini-cli:default",
                "provider": "gemini-cli",
                "label": "Gemini (Subscription CLI)",
                "available": True,
                "billing_mode": "included",
                "auth_method": "subscription_cli",
            }
        )
    return out


_BUCKET_PREFERRED_SLUGS: dict[str, tuple[str, ...]] = {
    "codex": ("codex:gpt-6-sol", "codex:gpt-5.6-sol"),
    "agy-gemini": (
        "agy-gemini:gemini-4-neon",
        "agy-gemini:gemini-4-carbon",
        "agy-gemini:gemini-4-hydrogen",
        "agy-gemini:gemini-4-neon-high",
        "agy-gemini:gemini-4-carbon-high",
        "agy-gemini:gemini-4-hydrogen-medium",
    ),
    "agy-claude": (
        "agy-claude:claude-opus-5-5",
        "agy-claude:claude-sonnet-5-5",
        "agy-claude:claude-opus-5-5-high",
        "agy-claude:claude-sonnet-5-5-high",
    ),
    "grok": ("grok:grok-4.7", "grok:default"),
    "claude": ("claude:default",),
}


def subscription_bucket_fallbacks(primary_id: str) -> list[str]:
    """Return ordered healthy fallback models from OTHER active subscription buckets.

    Never includes paid metered API keys, skips buckets whose live quota is 0%,
    and never repeats the primary provider's own bucket.
    """
    primary_prov = primary_id.split(":", 1)[0].strip().lower() if ":" in primary_id else ""
    discovered = discover_cli_subscription_models()
    by_provider: dict[str, list[dict[str, Any]]] = {}
    for entry in discovered:
        prov = str(entry.get("provider") or "").strip().lower()
        if not prov or prov == primary_prov:
            continue
        if primary_prov == "agy" and prov in ("agy-gemini", "agy-claude"):
            continue
        usage = entry.get("provider_usage")
        if isinstance(usage, Mapping) and usage.get("remaining_percent") == 0:
            continue
        by_provider.setdefault(prov, []).append(entry)

    ordered: list[str] = []
    for prov in ("codex", "agy-gemini", "agy-claude", "grok", "claude"):
        rows = by_provider.get(prov)
        if not rows:
            continue
        row_ids = [str(r["id"]) for r in rows if r.get("id")]
        chosen = next((pref for pref in _BUCKET_PREFERRED_SLUGS.get(prov, ()) if pref in row_ids), row_ids[0])
        if chosen and chosen != primary_id and chosen not in ordered:
            ordered.append(chosen)
    return ordered


def _render_transcript_prompt(
    messages: Sequence[Mapping[str, Any]],
    *,
    tools: Sequence[Mapping[str, Any]] | None = None,
) -> str:
    """Serialize Jaeger's canonical multi-turn transcript (including tool calls & results) for CLI turns."""
    system_parts: list[str] = []
    convo_parts: list[str] = []
    for msg in messages:
        role = str(msg.get("role") or "user").strip().lower()
        content = str(msg.get("content") or "").strip()
        raw_tcs = msg.get("tool_calls") if isinstance(msg.get("tool_calls"), Sequence) and not isinstance(msg.get("tool_calls"), (str, bytes)) else ()
        if not content and not raw_tcs:
            continue
        if role in ("system", "developer"):
            system_parts.append(content)
        elif role == "assistant":
            tc_block = format_assistant_tool_calls(raw_tcs) if raw_tcs else ""
            body = "\n".join(p for p in (content, tc_block) if p)
            convo_parts.append(f"Assistant:\n{body}")
        elif role == "tool":
            tname = str(msg.get("name") or msg.get("tool_name") or "tool")
            cid = str(msg.get("tool_call_id") or "").strip()
            tag = f"{tname} [{cid}]" if cid else tname
            convo_parts.append(f"Tool ({tag}) result:\n{content}")
        else:
            convo_parts.append(f"User:\n{content}")

    tool_block = render_tools_protocol_block(tools)
    if tool_block:
        system_parts.append(tool_block)

    sections: list[str] = []
    if system_parts:
        sections.append("System instructions:\n" + "\n\n".join(system_parts))
    if len(convo_parts) == 1 and convo_parts[0].startswith("User:\n") and not system_parts:
        return convo_parts[0].split("\n", 1)[1]
    if convo_parts:
        sections.append(
            "Conversation transcript (respond directly to the latest User or Tool message as Assistant):\n\n"
            + "\n\n".join(convo_parts)
        )
    return "\n\n---\n\n".join(sections) if sections else "Hello"


def _parse_codex_ndjson(stdout: str) -> tuple[str, dict[str, int]]:
    messages: list[str] = []
    usage: dict[str, int] = {}
    error_msg = ""
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            logger.debug("Skipping non-JSON Codex stdout line", exc_info=True)
            continue
        if not isinstance(ev, dict):
            continue
        etype = ev.get("type")
        if etype == "item.completed":
            item = ev.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                txt = str(item.get("text") or "").strip()
                if txt:
                    messages.append(txt)
        elif etype == "turn.completed" and isinstance(ev.get("usage"), dict):
            u = ev["usage"]
            usage = {
                "prompt_tokens": int(u.get("input_tokens") or 0),
                "completion_tokens": int(u.get("output_tokens") or 0),
                "cached_tokens": int(u.get("cached_input_tokens") or 0),
            }
        elif etype == "turn.failed":
            err = ev.get("error")
            if isinstance(err, dict):
                error_msg = str(err.get("message") or error_msg)
        elif etype == "error":
            error_msg = str(ev.get("message") or error_msg)
    if not messages and error_msg:
        raise RuntimeError(f"Codex subscription error: {error_msg}")
    return "\n\n".join(messages), usage


def _extract_json_cli_payload(data: Mapping[str, Any], provider: str) -> tuple[str, dict[str, int]] | None:
    if data.get("is_error") or data.get("error"):
        err = data.get("result") or data.get("message") or data.get("error")
        raise RuntimeError(f"{provider} subscription error: {err}")
    usage: dict[str, int] = {}
    raw_u = data.get("usage")
    if isinstance(raw_u, Mapping):
        usage = {
            "prompt_tokens": int(raw_u.get("input_tokens") or raw_u.get("inputTokens") or 0),
            "completion_tokens": int(raw_u.get("output_tokens") or raw_u.get("outputTokens") or 0),
            "cached_tokens": int(raw_u.get("cache_read_input_tokens") or raw_u.get("cacheReadTokens") or 0),
        }
    for key in ("result", "response", "text", "content", "message"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip(), usage
    return None


def _parse_json_cli_output(stdout: str, provider: str) -> tuple[str, dict[str, int]]:
    text = stdout.strip()
    if not text:
        return "", {}
    # Handle pretty-printed multi-line JSON objects (e.g. `grok -p ... --output-format json`).
    if text.startswith("{") and text.endswith("}"):
        try:
            whole = json.loads(text)
        except ValueError:
            logger.debug("Multi-line %s stdout was not a single JSON object", provider, exc_info=True)
            whole = None
        if isinstance(whole, Mapping):
            extracted = _extract_json_cli_payload(whole, provider)
            if extracted is not None:
                return extracted
    for candidate in reversed(text.splitlines()):
        line = candidate.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            logger.debug("Skipping non-JSON %s stdout line", provider, exc_info=True)
            continue
        if isinstance(data, Mapping):
            extracted = _extract_json_cli_payload(data, provider)
            if extracted is not None:
                return extracted
    return text, {}


def _stdout_is_streamable(stdout: Any) -> bool:
    """True for a real ``Popen`` text pipe; read-only doubles (StringIO, mocks) use ``communicate()``."""
    return isinstance(stdout, io.TextIOBase) and callable(getattr(stdout, "readline", None))


@dataclass
class CliSubscriptionModel:
    """`ModelPort` implementation backed by a locally installed subscription CLI."""

    model_id: str
    timeout_s: float = 180.0
    reasoning_effort: str = ""

    def __post_init__(self) -> None:
        if ":" not in self.model_id:
            raise ValueError(f"Invalid CLI subscription model id: {self.model_id!r}")
        self._provider, self._slug = self.model_id.split(":", 1)
        self._provider = self._provider.strip().lower()
        self._slug = self._slug.strip()

    @property
    def name(self) -> str:
        return self.model_id

    def profile(self, model_id: str) -> ModelProfile:
        return ModelProfile(model_id=model_id, provider=self._provider, context_window=200_000)

    def _build_command(self, prompt: str, *, system_prompt: str = "", effort: str | None = None) -> list[str]:
        from .reasoning_effort import clamp_reasoning_effort
        level = clamp_reasoning_effort(effort, provider=self._provider, model=self._slug)
        if self._provider == "codex":
            binary = _find_binary("codex")
            if not binary:
                raise RuntimeError("Codex CLI (`codex`) is not installed.")
            cmd = [binary, "exec", "--skip-git-repo-check", "-s", "read-only", "--json", "-C", tempfile.gettempdir()]
            if self._slug and self._slug != "default":
                cmd.extend(["-m", self._slug])
            if level:
                cmd.extend(["-c", f"model_reasoning_effort={json.dumps(level)}"])
            if system_prompt:
                cmd.extend(["-c", f"developer_instructions={json.dumps(system_prompt)}"])
            cmd.append(prompt)
            return cmd
        if self._provider in ("agy", "agy-gemini", "agy-claude"):
            binary = find_agy_binary()
            if not binary:
                raise RuntimeError("Antigravity CLI (`agy`) is not installed.")
            cmd = [binary, "-p", prompt, "--output-format", "stream-json", "--disable-slash-commands"]
            if self._slug and self._slug != "default":
                cmd.extend(["--model", resolve_agy_effort_slug(self._slug, effort)])
            return cmd
        if self._provider == "grok":
            binary = _find_binary("grok")
            if not binary:
                raise RuntimeError("Grok CLI (`grok`) is not installed.")
            cmd = [
                binary, "-p", prompt, "--output-format", "stream-json", "--include-partial-messages",
                "--tools", "", "--max-turns", "1", "--permission-mode", "plan", "--no-memory", "--no-subagents",
            ]
            if self._slug and self._slug != "default":
                cmd.extend(["-m", self._slug])
            if level:
                cmd.extend(["--reasoning-effort", level])
            return cmd
        if self._provider in ("claude", "gemini-cli"):
            claude = self._provider == "claude"
            binary = _find_binary("claude" if claude else "gemini")
            if not binary:
                raise RuntimeError("Claude Code CLI (`claude`) is not installed." if claude else "Gemini CLI (`gemini`) is not installed.")
            flags = (["--output-format", "json", "--tools", "", "--permission-mode", "plan", "--no-session-persistence"]
                     if claude else ["-o", "json", "--approval-mode", "plan", "--skip-trust"])
            cmd = [binary, "-p", prompt, *flags]
            if self._slug and self._slug != "default":
                cmd.extend(["--model" if claude else "-m", self._slug])
            return cmd
        raise ValueError(f"Unsupported CLI subscription provider: {self._provider!r}")

    def _consume_stream_line(
        self,
        raw_line: str,
        chunks: list[str],
        usage: dict[str, int],
        *,
        stream_filter: ToolTagStreamFilter | None = None,
    ) -> tuple[bool, str]:
        """Parse one NDJSON line from codex/agy/grok and emit live deltas. Returns (emitted_text, error_msg)."""
        def _emit_filtered(text: str) -> None:
            visible = stream_filter.feed(text) if stream_filter is not None else text
            if visible:
                _emit_delta("text", visible)

        line = raw_line.strip()
        if not line.startswith("{"):
            return False, ""
        if self._provider in ("agy", "agy-gemini", "agy-claude"):
            parsed = parse_agy_stream_line(line)
            if not parsed:
                return False, ""
            if parsed["kind"] == "text":
                chunks.append(parsed["text"])
                _emit_filtered(parsed["text"])
                return True, ""
            if parsed["kind"] == "thinking":
                _emit_delta("thinking", parsed["text"])
                return False, ""
            if parsed["kind"] == "result":
                if parsed.get("usage"):
                    usage.update(parsed["usage"])
                if not chunks and parsed.get("text"):
                    chunks.append(parsed["text"])
                    _emit_filtered(parsed["text"])
                    return True, ""
            return False, ""
        try:
            ev = json.loads(line)
        except ValueError:
            logger.debug("Skipping non-JSON streaming line for %s", self._provider, exc_info=True)
            return False, ""
        if not isinstance(ev, Mapping):
            return False, ""
        if self._provider == "codex":
            etype = ev.get("type")
            if etype == "item.completed":
                item = ev.get("item")
                if isinstance(item, Mapping) and item.get("type") == "agent_message":
                    txt = str(item.get("text") or "").strip()
                    if txt:
                        chunks.append(txt)
                        _emit_filtered(txt)
                        return True, ""
            elif etype == "turn.completed" and isinstance(ev.get("usage"), Mapping):
                u = ev["usage"]
                usage.update({
                    "prompt_tokens": int(u.get("input_tokens") or 0),
                    "completion_tokens": int(u.get("output_tokens") or 0),
                    "cached_tokens": int(u.get("cached_input_tokens") or 0),
                })
            elif etype == "turn.failed":
                err = ev.get("error")
                return False, str(err.get("message") or "") if isinstance(err, Mapping) else str(err or "")
            elif etype == "error":
                return False, str(ev.get("message") or "")
            return False, ""
        if self._provider == "grok":
            etype = ev.get("type")
            if etype == "thinking" and ev.get("subtype") == "delta":
                txt = str(ev.get("text") or "")
                if txt:
                    _emit_delta("thinking", txt)
                return False, ""
            if etype == "tool_call":
                return False, "grok_native_tool_conflict"
            if etype == "assistant":
                # Grok `--include-partial-messages` emits deltas alongside whole messages; deduplicate overlap.
                if chunks and "timestamp_ms" not in ev:
                    return False, ""
                msg = ev.get("message")
                parts = msg.get("content") if isinstance(msg, Mapping) else None
                emitted = False
                if isinstance(parts, list):
                    for part in parts:
                        if isinstance(part, Mapping) and part.get("type") == "text":
                            txt = str(part.get("text") or "")
                            acc = "".join(chunks)
                            if txt and acc and (txt == acc or (len(txt) >= 16 and txt in acc)):
                                continue
                            if txt and acc and txt.startswith(acc):
                                txt = txt[len(acc):]
                            if txt:
                                chunks.append(txt)
                                _emit_filtered(txt)
                                emitted = True
                return emitted, ""
            if etype == "result":
                if ev.get("is_error"):
                    return False, str(ev.get("result") or ev.get("error") or "grok stream error")
                raw_u = ev.get("usage")
                if isinstance(raw_u, Mapping):
                    usage.update({
                        "prompt_tokens": int(raw_u.get("input_tokens") or raw_u.get("inputTokens") or 0),
                        "completion_tokens": int(raw_u.get("output_tokens") or raw_u.get("outputTokens") or 0),
                        "cached_tokens": int(raw_u.get("cache_read_input_tokens") or raw_u.get("cacheReadTokens") or 0),
                    })
                res_txt = ev.get("result").strip() if isinstance(ev.get("result"), str) else ""
                if res_txt:
                    acc = "".join(chunks).strip()
                    if not acc:
                        chunks.append(res_txt)
                        _emit_filtered(res_txt)
                        return True, ""
                    if res_txt.startswith(acc) and len(res_txt) > len(acc):
                        suffix = res_txt[len(acc):]
                        chunks.append(suffix)
                        _emit_filtered(suffix)
                        return True, ""
                return False, ""
            if etype == "error":
                return False, str(ev.get("message") or ev.get("error") or "grok error")
        return False, ""

    def _parse_buffered_output(self, stdout: str, *, has_tools: bool) -> tuple[str, dict[str, int]]:
        if self._provider == "codex":
            content, usage = _parse_codex_ndjson(stdout)
        elif self._provider in ("agy", "agy-gemini", "agy-claude"):
            content, usage = parse_agy_json_output(stdout)
        else:
            content, usage = _parse_json_cli_output(stdout, self._provider)
        if content:
            vis = ToolTagStreamFilter()
            safe_text = vis.feed(content) + vis.flush()
            if safe_text:
                _emit_delta("text", safe_text)
        return content, usage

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
        _ = (temperature, max_tokens)
        check_cancelled(cancel_event)
        raw_sid = str(_kwargs.get("session_id") or "").strip() or None
        explicit_cache_key = str(_kwargs.get("prompt_cache_key") or raw_sid or "").strip() or None
        effort = str(_kwargs.get("reasoning_effort") or getattr(self, "reasoning_effort", "") or "").strip() or None
        tool_choice = str(_kwargs.get("tool_choice") or "").strip() or None
        if self._provider == "codex" and os.environ.get("JAEGER_CODEX_TRANSPORT", "").strip().lower() != "cli":
            try:
                res = complete_codex_oauth(
                    self.model_id,
                    self._slug or "gpt-6-sol",
                    messages,
                    tools=tools,
                    cancel_event=cancel_event,
                    timeout_s=self.timeout_s,
                    prompt_cache_key=explicit_cache_key,
                    session_id=raw_sid,
                    reasoning_effort=effort,
                    tool_choice=tool_choice,
                )
                res.setdefault("provider", "codex")
                res.setdefault("finish_reason", "tool_calls" if res.get("tool_calls") else "stop")
                return res
            except CodexOAuthFallbackError as exc:
                if getattr(exc, "emitted_delta", False):
                    raise PartialModelStreamError(str(exc)) from exc
                logger.warning("Direct ChatGPT/Codex OAuth failed for %s (%s); falling back to `codex exec` CLI", self.model_id, exc)
        if self._provider in ("agy", "agy-gemini", "agy-claude") and os.environ.get("JAEGER_AGY_TRANSPORT", "").strip().lower() == "acp":
            from .antigravity_acp import AntigravityAcpModel

            try:
                return AntigravityAcpModel(
                    self.model_id, timeout_s=self.timeout_s, reasoning_effort=effort or "",
                ).complete(
                    messages,
                    tools=tools,
                    cancel_event=cancel_event,
                    session_id=raw_sid or explicit_cache_key,
                    reasoning_effort=effort,
                )
            except ModelCallCancelled:
                raise
            except RuntimeError:
                logger.warning("`agy acp` failed for %s; falling back to `agy stream-json` CLI", self.model_id, exc_info=True)
        sys_parts = [
            str(m.get("content") or "").strip()
            for m in messages
            if str(m.get("role") or "").strip().lower() in ("system", "developer") and str(m.get("content") or "").strip()
        ]
        tool_block = render_tools_protocol_block(tools)
        if self._provider == "codex" and (sys_parts or tool_block):
            non_sys = [m for m in messages if str(m.get("role") or "").strip().lower() not in ("system", "developer")]
            prompt = _render_transcript_prompt(non_sys)
            dev_sys = "\n\n".join(p for p in (*sys_parts, tool_block) if p)
            cmd = self._build_command(prompt, system_prompt=dev_sys, effort=effort)
        else:
            prompt = _render_transcript_prompt(messages, tools=tools)
            cmd = self._build_command(prompt, effort=effort)
            if self._provider == "grok" and tools:
                # Only static protocol guidance belongs in rules, never user text or tool descriptions.
                cmd.extend([
                    "--rules",
                    "Jaeger is the host application. Its JAEGER TOOL PROTOCOL describes external tools, "
                    "not CLI tools. For a needed declared tool, emit a literal <jaeger_tool_calls> JSON "
                    "block instead of narrating a plan. Wait for the host result before answering.",
                ])
        env = scrub_subscription_cli_env()
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        can_stream = (
            self._provider in ("codex", "agy", "agy-gemini", "agy-claude", "grok")
            and proc.stdout is not None
            and _stdout_is_streamable(proc.stdout)
        )
        if can_stream:
            chunks, stderr_chunks, raw_lines = [], [], []
            usage: dict[str, int] = {}
            err_msg = ""
            done_evt, timed_out = threading.Event(), threading.Event()

            def _drain_stderr() -> None:
                if proc.stderr is None:
                    return
                try:
                    stderr_chunks.append(proc.stderr.read())
                except OSError:
                    logger.debug("CLI stderr drain ended for %s", self.model_id, exc_info=True)

            def _watchdog() -> None:
                deadline = time.monotonic() + self.timeout_s
                while not done_evt.wait(0.1):
                    if cancel_event is not None and cancel_event.is_set():
                        proc.kill()
                        return
                    if time.monotonic() >= deadline:
                        timed_out.set()
                        proc.kill()
                        return

            stream_filter = ToolTagStreamFilter()
            stderr_t = threading.Thread(target=_drain_stderr, daemon=True)
            watch_t = threading.Thread(target=_watchdog, daemon=True)
            stderr_t.start()
            watch_t.start()
            try:
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    raw_lines.append(raw_line)
                    emit_activity_heartbeat(f"cli_stream:{self._provider}")
                    _, maybe_err = self._consume_stream_line(raw_line, chunks, usage, stream_filter=stream_filter)
                    if maybe_err:
                        err_msg = maybe_err
                tail = stream_filter.flush()
                if tail:
                    _emit_delta("text", tail)
                proc.wait(timeout=5.0)
            finally:
                done_evt.set()
                stderr_t.join(timeout=1.0)
                watch_t.join(timeout=1.0)
            if timed_out.is_set():
                raise RuntimeError(f"{self.model_id} timed out after {self.timeout_s:.0f}s")
            check_cancelled(cancel_event)
            content = "".join(chunks).strip() if self._provider in ("agy", "agy-gemini", "agy-claude", "grok") else "\n\n".join(chunks).strip()
            stderr, stdout = "".join(stderr_chunks), "".join(raw_lines)
            if err_msg == "grok_native_tool_conflict" or (
                self._provider == "grok" and proc.returncode != 0 and "max turns reached" in (stderr + stdout).lower()
            ):
                raise RuntimeError(
                    f"{self.model_id} cannot run Jaeger tools via Grok CLI (intercepted by built-in CLI tools / max turns reached). "
                    "Switch to a native tool-calling model such as codex:gpt-6.3-astra, codex:gpt-6-sol, or xai-oauth:."
                )
            if err_msg:
                raise RuntimeError(f"{self._provider} subscription error: {err_msg}")
            if not content and stdout.strip():
                content, usage = self._parse_buffered_output(stdout, has_tools=bool(tools))
        else:
            done_ns = threading.Event()
            def _watch_cancel() -> None:
                while not done_ns.wait(0.15):
                    if cancel_event is not None and cancel_event.is_set():
                        try:
                            proc.kill()
                        except OSError:
                            logger.debug("Subprocess already exited before cancel kill", exc_info=True)
                        return
            watch_ns = threading.Thread(target=_watch_cancel, daemon=True) if cancel_event is not None else None
            if watch_ns is not None:
                watch_ns.start()
            try:
                stdout, stderr = proc.communicate(timeout=self.timeout_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise RuntimeError(f"{self.model_id} timed out after {self.timeout_s:.0f}s") from None
            finally:
                done_ns.set()
                if watch_ns is not None:
                    watch_ns.join(timeout=1.0)
            check_cancelled(cancel_event)
            content, usage = self._parse_buffered_output(stdout, has_tools=bool(tools))
        if proc.returncode != 0 and not content:
            detail = (stderr or stdout or "").strip().splitlines()
            tail = detail[-1] if detail else f"exit code {proc.returncode}"
            raise RuntimeError(f"{self.model_id} failed: {tail}")
        cleaned_content, parsed_tool_calls, parse_error = extract_structured_tool_calls_with_error(
            content, allowed_names=tool_schema_names(tools)
        )
        return {
            "content": cleaned_content,
            "tool_calls": parsed_tool_calls,
            "usage": usage,
            "model": self.model_id,
            "served_model": self._slug or self.model_id,
            "provider": self._provider,
            "finish_reason": "tool_calls" if parsed_tool_calls else "stop",
            **({"tool_call_parse_error": parse_error} if parse_error else {}),
        }
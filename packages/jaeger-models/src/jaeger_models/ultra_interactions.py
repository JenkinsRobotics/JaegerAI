"""Google AI plan transport for individual users. No project endpoint or key fallback."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
from jaeger_contracts import ModelProfile

from .google_ai_ultra import (
    GOOGLE_AI_ULTRA_MODELS,
    ULTRA_UNAVAILABLE,
    GoogleSubscriptionAuthError,
)
from .http_transport import ModelCallCancelled
from .intelligence_manager import IntelligenceUsageManager
from .providers import PartialModelStreamError, _emit_delta, check_cancelled
from .ultra_allowance import UltraAllowanceExhausted, handle_throttle
from .ultra_oauth import (
    USER_AGENT,
    access_token,
    balance,
    connected,
    method_missing,
    record_chat_access,
)

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions:createPerUserQuota"
PROVIDER = "google-ai-ultra"
# Keep the SDK's legacy model list stable and expose one picker entry per plan model.
PLAN_MODELS = {m["id"]: m for m in GOOGLE_AI_ULTRA_MODELS if not m["id"].endswith("-latest")}
PLAN_MODELS["google-ai-ultra:gemini-helium"] = {
    "id": "google-ai-ultra:gemini-helium", "label": "Gemini Helium",
    "thinking_levels": ("minimal", "low", "medium", "high", "xhigh"), "default_thinking": "high",
}


class PlanAccessDenied(GoogleSubscriptionAuthError):
    """Only expose fixed categories. Google error bodies can identify a project or account."""

    def __init__(self, status: int, reason: str):
        self.status_code = status
        self.reason = reason
        super().__init__(f"Google AI plan HTTP {status}. Check account and app eligibility.")


def _google_error(response: httpx.Response) -> dict:
    """A failed stream may return an array of errors instead of a single object."""
    try:
        raw = bytearray()
        for chunk in response.iter_bytes(chunk_size=4096):
            raw.extend(chunk)
            if len(raw) > 65536:
                return {}
        obj = json.loads(raw)
        if isinstance(obj, list) and len(obj) == 1:
            obj = obj[0]
        if isinstance(obj, dict) and isinstance(obj.get("error"), dict):
            return obj["error"]
    except (ValueError, httpx.HTTPError):
        logging.getLogger(__name__).debug("Google returned an unreadable error response")
    return {}


def _access_error(response: httpx.Response) -> PlanAccessDenied:
    status = response.status_code
    if status == 404:
        error = _google_error(response)
        if method_missing(error):
            return PlanAccessDenied(status, "ultra_method_missing")
        return PlanAccessDenied(status, "model_unavailable")
    if status == 403:
        details = _google_error(response).get("details")
        for detail in details if isinstance(details, list) else ():
            if not isinstance(detail, dict) or detail.get("reason") != "SERVICE_DISABLED":
                continue
            metadata = detail.get("metadata")
            if isinstance(metadata, dict) and metadata.get("service") == "generativelanguage.googleapis.com":
                return PlanAccessDenied(status, "gemini_service_disabled")
        return PlanAccessDenied(status, "plan_denied")
    return PlanAccessDenied(status, "credentials")


def _arguments(raw: Any) -> dict:
    args = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(args, dict):
        raise TypeError("Invalid Gemini tool arguments.")
    return args


def _signature(item: dict) -> str:
    extra = item.get("extra_content") or {}
    google = extra.get("google") or {}
    return (item.get("thought_signature") or google.get("thought_signature")
            or google.get("thoughtSignature") or extra.get("thought_signature") or "")


def _append_assistant(steps: list[dict], names: dict, msg: dict, text: str) -> None:
    seen = set()
    for item in [msg, *(msg.get("tool_calls") or [])]:
        sig = _signature(item)
        if sig and sig not in seen:
            steps.append({"type": "thought", "signature": sig})
            seen.add(sig)
        if item is msg:
            if text:
                steps.append({"type": "model_output", "content": [{"type": "text", "text": text}]})
            continue
        fn = item.get("function", item)
        cid = item.get("id") or item["call_id"]
        names[cid] = fn["name"]
        steps.append({"type": "function_call", "id": cid, "name": fn["name"],
                      "arguments": _arguments(fn.get("arguments") or {})})


def _input_steps(messages) -> tuple[list[dict], str]:
    steps: list[dict] = []
    instructions = []
    names = {}
    for msg in messages:
        role = msg["role"]
        text = msg.get("content") or ""
        if not isinstance(text, str):
            raise TypeError("Google AI plan currently accepts text and tool history only.")
        if role in ("system", "developer"):
            if text:
                instructions.append(text)
        elif role in {"tool", "function"}:
            cid = msg["tool_call_id"]
            result = {"type": "function_result", "call_id": cid, "result": text}
            if name := names.get(cid) or msg.get("name"):
                result["name"] = name
            steps.append(result)
        elif role == "user":
            if not text:
                continue
            block = {"type": "text", "text": text}
            if steps and steps[-1]["type"] == "user_input":
                steps[-1]["content"].append(block)
            else:
                steps.append({"type": "user_input", "content": [block]})
        elif role == "assistant":
            _append_assistant(steps, names, msg, text)
        else:
            raise ValueError("Unknown Google AI plan message role.")
    return steps, "\n".join(instructions).strip()


def _request(model_id, messages, tools, max_tokens, effort, choice) -> dict:
    spec = PLAN_MODELS[model_id]
    hidden = effort in ("none", "disabled")
    level = spec["thinking_levels"][0] if hidden else effort or spec["default_thinking"]
    if level not in spec["thinking_levels"]:
        raise ValueError("Unsupported Google AI plan reasoning level.")
    # Reasoning consumes the same budget as output. Respect an explicit caller limit.
    limit = 65_535 if max_tokens is None else int(max_tokens)
    if limit <= 0:
        raise ValueError("Google AI plan output limit must be positive.")
    config: dict[str, Any] = {"max_output_tokens": min(limit, 65_536), "thinking_level": level,
                              "thinking_summaries": "none" if hidden else "auto"}
    steps, instruction = _input_steps(messages)
    body: dict[str, Any] = {"input": steps, "model": model_id.partition(":")[2], "generation_config": config,
                            "store": False, "stream": True}
    if instruction:
        body["system_instruction"] = instruction
    if tools:
        body["tools"] = []
        for tool in tools:
            fn = tool.get("function", tool)
            decl = {"type": "function", "name": fn["name"]}
            if fn.get("description"):
                decl["description"] = fn["description"]
            schema = fn.get("parameters", fn.get("input_schema"))
            if isinstance(schema, dict):
                parameters = {key: value for key, value in schema.items() if key != "$schema"}
                if not parameters:
                    parameters["type"] = "object"
                if parameters.get("type") == "object":
                    parameters.setdefault("properties", {})
                decl["parameters"] = parameters
            body["tools"].append(decl)
        if isinstance(choice, dict):
            name = (choice.get("function") or {}).get("name") or choice.get("name")
            if name not in {fn["name"] for fn in body["tools"]}:
                raise ValueError("Unknown Google AI plan tool choice.")
            config["tool_choice"] = {"allowed_tools": {"mode": "any", "tools": [name]}}
        elif choice in ("auto", "none", "required", "any"):
            config["tool_choice"] = "any" if choice == "required" else choice
        elif choice is not None:
            raise ValueError("Unsupported Google AI plan tool choice.")
    return body


def _emit_summary(delta: dict) -> None:
    summary = delta.get("content") or {}
    if summary.get("type", "text") == "text":
        _emit_delta("thinking", summary.get("text") or "")


def _read_stream(response, cancel_event, text):
    steps, calls = {}, {}
    signature = ""
    for line in response.iter_lines():
        check_cancelled(cancel_event)
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        event = json.loads(data)
        if not isinstance(event, dict) or not event.get("event_type"):
            continue
        idx = event.get("index", 0)
        kind = event["event_type"]
        chunk = ""
        if kind == "step.start":
            step = event["step"]
            steps[idx] = step["type"]
            if step["type"] == "model_output":
                chunk = "".join(part["text"] for part in step.get("content", []) if part["type"] == "text")
            elif step["type"] == "thought":
                signature = step.get("signature", "")
            elif step["type"] == "function_call":
                calls[idx] = {"id": step["id"], "name": step["name"], "arguments": step.get("arguments") or ""}
                if signature:
                    calls[idx]["thought_signature"] = signature
        elif kind == "step.delta":
            delta = event["delta"]
            match delta["type"]:
                case "text" if steps.get(idx) == "model_output":
                    chunk = delta["text"]
                case "thought_summary":
                    _emit_summary(delta)
                case "thought_signature":
                    signature = delta["signature"]
                case "arguments_delta":
                    calls[idx]["arguments"] += delta["arguments"]
        elif kind == "error":
            raise RuntimeError("Google AI plan inference failed.")
        elif kind == "interaction.completed":
            interaction = event["interaction"]
            if interaction.get("status") not in ("completed", "requires_action"):
                raise RuntimeError("Google AI plan returned an incomplete interaction.")
            for call in calls.values():
                call["arguments"] = _arguments(call["arguments"] or {})
            if not text and not calls:
                raise RuntimeError("Empty Google AI plan response.")
            return list(calls.values()), interaction.get("usage") or {}
        if chunk:
            text.append(chunk)
            _emit_delta("text", chunk)
    raise RuntimeError("Incomplete Google AI plan stream.")


class UltraModel:
    def __init__(self, model_id: str, root: Path | None, timeout_s: float | None):
        if root is None or not connected(root):
            raise GoogleSubscriptionAuthError(ULTRA_UNAVAILABLE)
        if model_id not in PLAN_MODELS:
            raise ValueError("Unsupported Google AI plan model.")
        self.route_id = self.model_id = self.name = model_id
        self.reasoning_effort = PLAN_MODELS[model_id]["default_thinking"]
        self.root = root
        self.timeout = timeout_s if timeout_s is not None else httpx.Timeout(connect=15, read=3600, write=30, pool=30)

    def profile(self, model_id: str) -> ModelProfile:
        return ModelProfile(model_id=model_id, provider=PROVIDER, context_window=200_000)

    def complete(self, messages, *, tools=None, max_tokens=None, cancel_event=None, **options) -> dict:
        check_cancelled(cancel_event)
        if options.get("is_autonomous"):
            raise GoogleSubscriptionAuthError("Select a personal Google AI plan only for user-initiated requests.")
        body = _request(self.model_id, messages, tools, max_tokens, options.get("reasoning_effort") or self.reasoning_effort,
                        options.get("tool_choice"))
        usage = balance(self.root)
        if usage.get("remaining_percent") == 0:
            raise UltraAllowanceExhausted(usage.get("resets_at_epoch"))
        token = access_token(self.root)
        headers = {"Authorization": "Bearer " + token, "Accept": "text/event-stream",
                   "Content-Type": "application/json", "User-Agent": USER_AGENT}
        check_cancelled(cancel_event)
        manager = IntelligenceUsageManager(self.root / "intelligence_usage.sqlite3")

        manager.upsert_connection(PROVIDER, qualified=True, model_id=self.model_id, preserve_suspension=True,
                                  quota_remaining_pct=usage.get("remaining_percent"),
                                  quota_reset_at=usage.get("resets_at_epoch"),
                                  estimate_source="provider_live" if usage else "unknown")
        decision = manager.reserve(preferred_provider=PROVIDER, allow_failover=False)
        if not decision.allowed or not decision.reservation_id:
            raise GoogleSubscriptionAuthError("Google AI plan allowance unavailable.")
        try:
            try:
                result = self._send(body, headers, cancel_event)
            except PlanAccessDenied as exc:
                if exc.status_code != 401:
                    raise
                check_cancelled(cancel_event)
                renewed = access_token(self.root, rejected=token)
                if renewed == token:
                    raise
                check_cancelled(cancel_event)
                headers["Authorization"] = "Bearer " + renewed
                result = self._send(body, headers, cancel_event)
        except PlanAccessDenied as exc:
            manager.settle(decision.reservation_id, cancelled=True)
            if exc.reason == "ultra_method_missing":
                record_chat_access(self.root, headers["Authorization"].removeprefix("Bearer "), verified=False)
            raise
        except UltraAllowanceExhausted:
            manager.settle(decision.reservation_id, cancelled=True)
            # Mirror only the same grant. A provider-wide suspension would block
            # a newly connected account even after a successful balance check.
            empty = balance(self.root, token=headers["Authorization"].removeprefix("Bearer "))
            if empty.get("remaining_percent") == 0:
                manager.upsert_connection(PROVIDER, qualified=True, model_id=self.model_id, preserve_suspension=True,
                                          quota_remaining_pct=0, quota_reset_at=empty.get("resets_at_epoch"),
                                          estimate_source="provider_live")
            raise
        except BaseException:
            manager.settle(decision.reservation_id, cancelled=True)
            raise
        record_chat_access(self.root, headers["Authorization"].removeprefix("Bearer "), verified=True)
        counts = result["usage"]
        manager.settle(decision.reservation_id, tokens_in=counts["prompt_tokens"], tokens_out=counts["completion_tokens"])
        return result

    def _send(self, body, headers, cancel_event):
        text: list[str] = []
        try:
            with httpx.stream("POST", ENDPOINT, headers=headers, json=body, timeout=self.timeout,
                              follow_redirects=False, trust_env=False) as response:
                if response.status_code == 429:
                    handle_throttle(self.root, headers["Authorization"].removeprefix("Bearer "),
                                    _google_error(response), response.headers.get("Retry-After", ""))
                if response.status_code in (401, 403, 404):
                    raise _access_error(response)
                if response.status_code != 200:
                    raise RuntimeError(f"Google AI plan HTTP {response.status_code}")
                calls, usage = _read_stream(response, cancel_event, text)
        except (GoogleSubscriptionAuthError, ModelCallCancelled):
            raise
        except RuntimeError:
            if text:
                raise PartialModelStreamError("Interrupted Google AI plan response.") from None
            raise
        except (ValueError, TypeError, KeyError, httpx.HTTPError):
            error = PartialModelStreamError if text else RuntimeError
            raise error("Invalid or interrupted Google AI plan response.") from None
        check_cancelled(cancel_event)
        return {"content": "".join(text), "tool_calls": calls, "model": self.model_id,
                "served_model": body["model"], "provider": PROVIDER, "finish_reason": "tool_calls" if calls else "stop",
                "usage": {"prompt_tokens": usage.get("total_input_tokens", 0),
                          "completion_tokens": usage.get("total_output_tokens", 0) + usage.get("total_thought_tokens", 0),
                          "reasoning_tokens": usage.get("total_thought_tokens", 0),
                          "total_tokens": usage.get("total_tokens", 0)}}

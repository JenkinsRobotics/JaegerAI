"""Responses streaming transport for a ChatGPT plan. No API-key fallback."""
from __future__ import annotations

import json
import time
from typing import Any

import httpx

from .intelligence_manager import plan_context_budget
from .providers import _emit_delta, _to_openai_tools, check_cancelled


class PlanLimit(RuntimeError):
    def __init__(self, reset_at=None):
        super().__init__("Subscription usage paused. Check plan usage before resuming.")
        self.reset_at = reset_at


def request_body(model, messages, tools):
    items = []
    for row in messages:
        role, content = row.get("role"), row.get("content") or ""
        if not isinstance(content, str) or row.get("images") or row.get("audio"):
            raise ValueError("Plan access accepts text only. Keep original media on the Mac.")
        if role == "tool":
            items.append(dict(type="function_call_output", call_id=row["tool_call_id"], output=content))
            continue
        if role not in ("system", "developer", "user", "assistant"):
            raise ValueError("Unsupported conversation role")
        if content:
            items.append(dict(role="developer" if role == "system" else role, content=content))
        for call in row.get("tool_calls") or []:
            fn = call.get("function", call)
            args = fn.get("arguments", {})
            items.append(dict(type="function_call", call_id=call["id"], namespace="jaeger",
                              name=fn["name"], arguments=args if isinstance(args, str) else json.dumps(args)))
    body = dict(model=model, store=False, stream=True, input=items)
    if tools:
        functions = [dict(type="function", **tool["function"]) for tool in _to_openai_tools(tools)]
        body["tools"] = [dict(type="namespace", name="jaeger",
                              description="Tools executed locally by Jaeger after permission checks.",
                              tools=functions)]
    return body


def stream_plan(token, body, cancel_event=None, *, emit=True):
    headers = {"Authorization": "Bearer " + token, "Accept": "text/event-stream"}
    with httpx.stream("POST", "https://api.openai.com/v1/responses", json=body, headers=headers,
                      timeout=90, follow_redirects=False) as stream:
        if stream.status_code == 429:
            delay = stream.headers.get("retry-after", "")
            raise PlanLimit(time.time() + int(delay) if delay.isdigit() else None)
        stream.raise_for_status()
        for line in stream.iter_lines():
            check_cancelled(cancel_event)
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            event = json.loads(line[5:])
            kind = event.get("type")
            if kind in ("error", "response.failed", "response.incomplete"):
                err = (event.get("response") or {}).get("error") or event.get("error") or event
                if err.get("code") == "subscription_sharing_usage_limit_exceeded":
                    raise PlanLimit()
                raise RuntimeError("Subscription request did not complete.")
            if kind == "response.output_text.delta" and emit:
                _emit_delta("text", event["delta"])
            if kind == "response.completed":
                return event["response"]
    raise RuntimeError("Stream ended without a completed response.")


class PlanModel:
    """One reservation per actual inference, including tool continuations."""
    def __init__(self, model: str, manager: Any, access_token: Any):
        self.name = self.model_id = "chatgpt:" + model
        self._model = model
        self._manager = manager
        self._access_token = access_token

    def complete(self, messages, *, tools=None, cancel_event=None, **kwargs):
        check_cancelled(cancel_event)
        body = request_body(self._model, messages, tools)
        # Enforce a local estimate before dispatch. Keep tool calls together with
        # their outputs and let the agent's history compactor handle older turns.
        workload = str(kwargs.get("workload") or "conversation")
        budget = plan_context_budget(workload=workload, messages=messages, model_id=self.name)
        estimated = (len(json.dumps(body, ensure_ascii=False).encode()) + 2) // 3
        if estimated > budget["max_context_tokens"]:
            raise ValueError("Estimated plan context exceeded. Summarize earlier turns or reduce tool output.")
        connection = self._manager.get_connection("chatgpt")
        if not connection or connection["model_id"] != self.model_id:
            raise RuntimeError("Refresh the selected subscription model before continuing.")
        decision = self._manager.reserve(preferred_provider="chatgpt", workload=workload, allow_failover=False)
        if not decision.allowed:
            raise RuntimeError("Subscription unavailable: " + decision.reason)
        reservation = decision.reservation_id
        try:
            token = self._access_token()
            check_cancelled(cancel_event)
            response = stream_plan(token, body, cancel_event)
        except PlanLimit as exc:
            self._manager.settle(reservation, exhausted=True, reset_at=exc.reset_at)
            raise
        except BaseException:
            self._manager.settle(reservation, cancelled=True)
            raise
        usage = response.get("usage") or {}
        tokens_in, tokens_out = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
        self._manager.settle(reservation, tokens_in=tokens_in, tokens_out=tokens_out)
        text, calls = [], []
        for item in response.get("output", []):
            if item["type"] == "function_call":
                calls.append(dict(id=item["call_id"], name=item["name"], arguments=json.loads(item["arguments"])))
            if item["type"] == "message":
                text.extend(part["text"] for part in item["content"] if part["type"] == "output_text")
        if not (text or calls):
            raise RuntimeError("No answer or tool call returned by the subscription.")
        return dict(content="".join(text), tool_calls=calls, thinking="", model=self.model_id,
                    served_model=response.get("model"), streamed=True,
                    usage=dict(prompt_tokens=tokens_in, completion_tokens=tokens_out))

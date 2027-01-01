"""Optional chat-scoped planning and bounded execution using the existing worker lifecycle."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aiohttp import web

PROVIDERS = {"codex", "grok", "agy-gemini", "agy-claude", "google-ai-ultra"}


async def validate_pair(request, body):
    from ..routes_models import validate_chat_selection

    pair = body.get("worker_pair")
    if pair is None:
        return None
    if (not isinstance(pair, dict) or set(pair) - {"provider", "model", "effort", "calls", "tokens"}
            or body.get("scope") != "chat" or not body.get("session_id")
            or body.get("provider") not in PROVIDERS
            or not isinstance(pair.get("provider"), str) or pair["provider"] not in PROVIDERS
            or not isinstance(pair.get("model"), str) or pair["model"] == body["model"]
            or "orchestrator" in str(body["model"]) or "orchestrator" in pair["model"]
            or type(pair.get("calls")) is not int or not 1 <= pair["calls"] <= 40
            or type(pair.get("tokens")) is not int or not 1000 <= pair["tokens"] <= 500000):
        return web.json_response({"ok": False, "error": "Choose two separate subscription models and valid worker limits."}, status=422)
    return await validate_chat_selection(request, {**pair, "scope": "chat", "session_id": body["session_id"]})


def planner_note(meta, model_id, tools, local_only):
    if (local_only or not meta.get("worker_pair") or model_id != meta.get("model")
            or "delegate_task" not in tools):
        return ""
    return (
        "\nYou are planning this chat. Answer simple questions directly. For substantive multi-step work, "
        "set acceptance checks, use delegate_task for one bounded execution step and yield for its report. "
        "Review actual evidence on return. If blocked or a check fails, revise the plan before resuming. "
        "Never repeat a completed effect. Stop for owner approval or exhausted budgets.\n"
    )


def admitted_pair(rt, session, ctx, bot):
    if not session or (bot and bot.model_override.strip()):
        return None
    row = rt.store.get_session(session) or {}
    meta = row.get("metadata") or {}
    pair = meta.get("worker_pair")
    if not pair:
        return None
    if (meta.get("kind") in {"guest", "group"} or meta.get("restricted") or meta.get("local_only")
            or meta.get("privacy_scope") == "local_only" or ctx.get("session_id") != session
            or not (ctx.get("owner_authenticated") or ctx.get("reactive_wake"))
            or (ctx.get("active_model_info") or {}).get("model_id") != meta.get("model")
            or pair.get("provider") not in PROVIDERS or not pair["model"].startswith(pair["provider"] + ":")):
        raise ValueError("Planner or chat policy changed. Review the worker settings before dispatch.")
    return dict(pair)


def worker_receipt(result, meta):
    usage = result.get("usage") or {}
    served = result.get("served_model") or meta.get("served_model")
    summary = {
        "selected_model": meta.get("model_id", ""),
        "served_model": served or "",
        "usage": {key: int(usage.get(key) or 0) for key in ("model_calls", "prompt_tokens", "completion_tokens")},
        "review_reason": meta.get("review_reason", ""),
        "contract": result.get("contract", {}),
    }
    if "executor_calls" in meta:
        summary["usage"]["model_calls"] = meta["executor_calls"]
    meta["execution"] = summary
    result["execution"] = summary
    return summary


def validate_worker(result, meta, workspace, files, schema):
    from .delegation_contract import settle
    if not meta.get("worktree"):
        reject_unexecuted_diff(result, meta)
    if reason := meta.get("review_reason"):
        result.update(ok=False, verdict="incomplete", content=reason, error=reason,
                      verification={"status": "blocked", "issues": [reason]})
    elif result.get("ok") is not False and result.get("verdict", "complete") in ("complete", "completed", ""):
        settle(result, workspace, files, schema, meta.get("initial_files"))
    worker_receipt(result, meta)


def reject_unexecuted_diff(result, meta):
    from .assignment_coordinator import extract_turn_evidence
    from .reactive_wake_coordinator import detect_unexecuted_prose_diff
    if result.get("ok") is False or meta.get("read_only", True):
        return
    content = str(result.get("content") or "")
    if "NEEDS_OWNER_DECISION:" in content.upper() or "NEEDS INPUT:" in content.upper():
        return
    error = detect_unexecuted_prose_diff(content, read_only=False,
                                         mutating_tool_calls=extract_turn_evidence(result).mutating_tool_calls)
    if error:
        result.update(ok=False, verdict="incomplete", error=error, content=error,
                      verification={"status": "failed", "error": error})


def validate_assignment(rt, result, *, workspace=None, completion=None):
    """Give board and specialist runs the same pre-publication receipt as chat workers."""
    from ..work_completion import verify_workspace_completion
    meta = rt._subagent_meta[result["agent_id"]]
    reject_unexecuted_diff(result, meta)
    content = str(result.get("content") or "").upper()
    if (completion and result.get("ok") is not False and result.get("verdict") == "complete"
            and "NEEDS_OWNER_DECISION:" not in content and "NEEDS INPUT:" not in content):
        proof = verify_workspace_completion(workspace, completion)
        result["verification"] = proof
        result["contract"] = {"status": proof["status"], "receipts": proof.get("artifacts", [])}
        if proof["status"] != "verified":
            result.update(ok=False, verdict="incomplete", error=proof["error"], content=proof["error"])
    worker_receipt(result, meta)


class WorkerProgress:
    """Use reported token usage as a stop threshold. The next generation is never started past it."""

    def __init__(self, meta: dict[str, Any]):
        self.meta = meta
        self.calls = self.tokens = 0

    def on_tool_call(self, ctx, tool_name, arguments, call_next):
        return call_next(tool_name, arguments)

    def on_model_call(self, ctx, call_next) -> Mapping[str, Any]:
        pair = self.meta.get("pair")
        recent = ctx.tool_history[-2:] if pair else []
        reason = ""
        if pair and (self.calls >= pair["calls"] or self.tokens >= pair["tokens"]):
            reason = "Executor budget reached. Report progress and ask before allocating more."
        elif len(recent) == 2 and all(item.get("ok") is False for item in recent):
            reason = "Repeated tool or verification failures. Review the evidence and revise the plan."
        elif pair and self.calls and self.calls % 8 == 0:
            reason = "Progress review due. Check completed work and decide whether to resume."
        if reason:
            self.meta["review_reason"] = reason
            self.meta["executor_calls"] = self.calls
            return {"content": reason, "tool_calls": []}
        self.calls += 1
        self.meta["live_calls"] = self.calls
        response = call_next(ctx)
        if isinstance(response, Mapping):
            usage = response.get("usage") or {}
            self.tokens += max(0, int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0))
            self.tokens += max(0, int(usage.get("completion_tokens") or usage.get("output_tokens") or 0))
            self.meta["live_tokens"] = self.tokens
            if response.get("served_model"):
                self.meta["served_model"] = response["served_model"]
        return response

"""Persisted session-scoped task continuity for follow-up tool & project-instruction routing."""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from jaeger_cognition import compile_project_context_block
from jaeger_loop.toolsets import DomainToolsetRouter, ToolsetPlan

_TOPIC_SHIFT_RE = re.compile(
    r"(?:^|\b)(?:new\s+topic|switch\s+topic|change\s+topic|different\s+topic|"
    r"unrelated\s*:|never\s+mind|forget\s+(?:that|about\s+that|the\s+last)|"
    r"start\s+fresh|stop\s+working\s+on|done\s+with\s+(?:that|this)\s+(?:task|bug|fix))(?:\b|$)",
    re.IGNORECASE,
)


def is_explicit_topic_shift(prompt_text: str) -> bool:
    """Return True when the user explicitly signals a topic reset away from the active task."""
    return bool(_TOPIC_SHIFT_RE.search(prompt_text or ""))


def _latest_user_message_id(store: Any, session_id: str) -> int:
    if store is None or not hasattr(store, "list_messages"):
        return 0
    try:
        rows = store.list_messages(session_id, latest=True, limit=6)
    except TypeError:
        rows = store.list_messages(session_id)
    for row in reversed(rows or ()):
        if str(row.get("role") or "") == "user":
            return int(row.get("id") or 0)
    return 0


def resolve_turn_toolset_and_context(
    *,
    store: Any,
    session_id: str,
    prompt: str,
    turn_workspace: Path,
    available_tools: Iterable[str],
    guest: bool,
    needs_target: bool,
    request_id: str = "",
    base_router: DomainToolsetRouter | None = None,
    max_active: int = 24,
) -> tuple[ToolsetPlan, str, dict[str, Any] | None]:
    """Select active tools and reload workspace instructions with persisted task-continuity hints.

    Security invariants:
    - Never persists or reuses permissions, tool grants, approvals, or cached AGENTS.md.
    - Always filters through the current turn's `available_tools` and reloads AGENTS.md from disk.
    - Clears continuity on explicit topic shift or conflicting workspace binding.
    """
    router = base_router if base_router is not None else DomainToolsetRouter()
    ws_str = str(turn_workspace)
    active_task: dict[str, Any] | None = None
    if store is not None and hasattr(store, "get_active_task") and not guest:
        active_task = store.get_active_task(session_id)

    raw_domains = router.classify_domains(prompt)
    topic_shift = is_explicit_topic_shift(prompt)
    hint_domains: tuple[str, ...] = ()

    if active_task is not None:
        bound_ws = str(active_task.get("workspace") or "")
        bound_domain = str(active_task.get("domain") or "")
        stale_ws = bool(bound_ws and bound_ws != ws_str)
        switched_domain = bool(
            raw_domains != ("core_chat",) and bound_domain and bound_domain not in raw_domains
        )
        if topic_shift or stale_ws or switched_domain:
            if store is not None and hasattr(store, "clear_active_task"):
                store.clear_active_task(
                    session_id,
                    expected_task_id=str(active_task.get("task_id") or "") or None,
                )
            active_task = None
        elif not needs_target and raw_domains == ("core_chat",) and bound_domain:
            hint_domains = (bound_domain,)

    plan = router.select(
        prompt,
        available_tools=available_tools,
        max_active=max_active,
        hint_domains=hint_domains,
    )

    # Persist or refresh coding_workspace continuity for non-guest owner turns (CAS-guarded).
    if (
        not guest
        and not needs_target
        and not topic_shift
        and "coding_workspace" in plan.domains
        and store is not None
        and hasattr(store, "set_active_task")
    ) and (active_task is None or active_task.get("domain") != "coding_workspace"):
        orig_mid = _latest_user_message_id(store, session_id)
        cur_rev = int(active_task["task_revision"]) if active_task is not None else None
        new_task = {
            "task_id": f"task_{uuid.uuid4().hex[:10]}",
            "domain": "coding_workspace",
            "workspace": ws_str,
            "originating_request_id": request_id,
            "originating_message_id": orig_mid,
            "status": "active",
            "updated_at": time.time(),
        }
        ok, rev = store.set_active_task(
            session_id,
            new_task,
            expected_task_revision=cur_rev,
        )
        if ok:
            active_task = {**new_task, "task_revision": rev}

    project_context_block = ""
    if not guest and not needs_target:
        from .project_plan_tools import resolve_project_summary_for_context

        proj_summary = resolve_project_summary_for_context(store, None, turn_workspace, session_id=session_id)
        if "coding_workspace" in plan.domains:
            project_context_block = compile_project_context_block(turn_workspace, project_summary=proj_summary)
        elif proj_summary is not None:
            from jaeger_cognition.project_context import compile_project_plan_context

            project_context_block = compile_project_plan_context(proj_summary)
    return plan, project_context_block, active_task


class ScopedToolsetRouter:
    """Wrap DomainToolsetRouter to promote turn-eligible tools & preserve task continuity hints."""

    def __init__(
        self,
        base: DomainToolsetRouter,
        promoted: tuple[str, ...] = (),
        hint_domains: tuple[str, ...] = (),
    ) -> None:
        self._base = base
        self._promoted = tuple(p for p in promoted if p)
        self._hint_domains = tuple(d for d in hint_domains if d)

    def select(
        self,
        prompt_text: str,
        *,
        available_tools: Any,
        max_active: int = 24,
        max_domains: int = 2,
    ) -> Any:
        plan = self._base.select(
            prompt_text,
            available_tools=available_tools,
            max_active=max_active,
            max_domains=max_domains,
            hint_domains=self._hint_domains,
        )
        if not self._promoted:
            return plan
        excluded_tools = tuple(getattr(plan, "excluded_tools", ()) or ())
        excluded_set = {str(nm) for nm, _reason in excluded_tools}
        avail = [
            str(t).strip()
            for t in available_tools
            if str(t or "").strip() and str(t).strip() not in excluded_set
        ]
        avail_set = set(avail)
        active = list(plan.active_tools)
        cap = max(6, min(int(max_active), 32))
        for name in self._promoted:
            if name in excluded_set:
                continue
            if name in avail_set and name not in active:
                if len(active) >= cap:
                    evict_idx = next(
                        (
                            i
                            for i in range(len(active) - 1, -1, -1)
                            if active[i] not in ("tool_search", "tool_describe", "tool_call")
                        ),
                        None,
                    )
                    if evict_idx is not None:
                        active.pop(evict_idx)
                if len(active) < cap:
                    active.append(name)
        active_set = set(active)
        deferred = tuple(t for t in avail if t not in active_set)
        return type(plan)(
            domains=plan.domains,
            active_tools=tuple(active),
            deferred_tools=deferred,
            excluded_tools=excluded_tools,
        )


def build_compact_tool_trace(raw_tcs: Any) -> list[dict[str, Any]]:
    """Build bounded, cross-turn execution summaries from a completed turn's tool_calls."""
    if not isinstance(raw_tcs, list) or not raw_tcs:
        return []
    compact_trace: list[dict[str, Any]] = []
    for tc in raw_tcs[:10]:
        if not isinstance(tc, dict) and not hasattr(tc, "get"):
            continue
        tname = str(tc.get("tool") or tc.get("name") or "").strip()
        if not tname:
            continue
        targs = tc.get("arguments") or tc.get("args")
        if hasattr(targs, "items"):
            arg_s = ", ".join(f"{k}={str(v)[:60]}" for k, v in list(targs.items())[:4])[:160]
        else:
            arg_s = str(targs or "")[:160]
        out_s = " ".join(str(tc.get("error") or tc.get("summary") or tc.get("output") or "").split())[:220]
        compact_trace.append({
            "name": tname,
            "args": arg_s,
            "ok": bool(tc.get("ok", True)),
            "summary": out_s,
        })
    return compact_trace


def format_prior_tool_trace(store: Any, row: Any) -> str:
    """Render a compact cross-turn execution block for an assistant message, falling back to requests DB."""
    meta_obj = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    trace = meta_obj.get("tool_trace")
    if not trace and meta_obj.get("request_id") and hasattr(store, "get_request"):
        req_rec = store.get_request(str(meta_obj["request_id"]))
        req_res = req_rec.get("result") if isinstance(req_rec, dict) else None
        raw_tcs = req_res.get("tool_calls") if isinstance(req_res, dict) else None
        trace = build_compact_tool_trace(raw_tcs)[:8]
    if not isinstance(trace, list) or not trace:
        return ""
    lines: list[str] = []
    for entry in trace[:8]:
        if not isinstance(entry, dict):
            continue
        nm = str(entry.get("name") or "").strip()
        if not nm:
            continue
        status = "ok" if entry.get("ok", True) else "error"
        arg_txt = str(entry.get("args") or "").strip()
        sum_txt = str(entry.get("summary") or "").strip()
        line = f"- {nm}({arg_txt}) -> {status}" + (f": {sum_txt}" if sum_txt else "")
        lines.append(line[:240])
    if not lines:
        return ""
    return "\n[Prior turn tool executions]\n" + "\n".join(lines)[:1200]


__all__ = [
    "ScopedToolsetRouter",
    "build_compact_tool_trace",
    "format_prior_tool_trace",
    "is_explicit_topic_shift",
    "resolve_turn_toolset_and_context",
]

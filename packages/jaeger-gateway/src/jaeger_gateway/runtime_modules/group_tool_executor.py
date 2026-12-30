"""Governed AgentLoop tool execution for authenticated local Group Chat turns (JAI-004).

Keeps group chat execution strictly fail-closed:
- Only owner-authenticated local turns with tools enabled and no Round Table locks get tools.
- Relayed peer/channel messages (owner_authenticated=False) NEVER receive tool privileges.
- Specialists receive workspace/audit/board tools without Main-Chat-only or private-DM recall.
- Broadcast turns guard against duplicate concurrent file mutations by secondary responders.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from jaeger_events import EventBus
from jaeger_loop import AgentLoop
from jaeger_loop.toolsets import DomainToolsetRouter
from jaeger_models import estimate_local_model_gb, infer_local_model_backend
from jaeger_models.invocation import complete_model
from jaeger_orchestration import PriorityTier
from jaeger_reliability import ReliabilityEngine

from ..client_controls import ClientControls, ClientToolGate, offline_tools
from ..sse_middleware import _TRUSTED_SUPERVISED_SESSION
from ..stream import SessionEventHub
from .subagent_loop_builder import guard_local_model_port
from .tool_dispatcher import tools_for_workspace, workspace_for_session

logger = logging.getLogger(__name__)

# Tools that must NEVER be exposed inside group chat turns (Main-Chat-only or private DM recall).
_GROUP_FORBIDDEN_TOOLS = frozenset({
    "chat_tasks",
    "chat_task_control",
    "session_search",
    "session_reset",
})

# Coordination/delegation tools reserved for the primary coordinator (jaeger/Ares) in group chats.
_PRIMARY_ONLY_GROUP_TOOLS = frozenset({
    "delegate_task",
    "spawn_agent",
    "coordinate_bots",
    "execute_with_tools",
})

_MUTATING_TOOL_NAMES = frozenset({
    "write_file",
    "edit_file",
    "apply_patch",
    "delete_file",
    "shell",
    "execute_code",
})


def _resolve_group_workspace_and_tools(rt: Any, session_id: str, offline: str) -> tuple[Path | None, Any]:
    workspace: Path | None = None
    try:
        workspace = workspace_for_session(rt, session_id, require_bound=False)
    except Exception:  # noqa: BLE001
        logger.debug("workspace_for_session fallback in group chat for %s", session_id, exc_info=True)
    if workspace is None:
        raw_ws = getattr(rt, "workspace", None)
        if raw_ws is not None:
            workspace = Path(raw_ws)
    tools: Any = None
    if workspace is not None:
        try:
            tools = (
                offline_tools(rt, workspace, offline, session_id=session_id)
                if offline
                else tools_for_workspace(rt, workspace)
            )
        except Exception:  # noqa: BLE001
            logger.debug("tools_for_workspace fallback in group chat for %s", session_id, exc_info=True)
    if tools is None:
        tools = getattr(rt, "tools", None)
    return workspace, tools


def can_use_group_tools(
    rt: Any,
    run_ctx: Mapping[str, Any],
    client_controls: ClientControls,
    *,
    locks: Any,
    session_id: str,
    offline: str,
) -> bool:
    """Return True only for authenticated local owner group turns with a real executable tool registry."""
    if locks is not None:
        return False
    if run_ctx.get("owner_authenticated") is not True:
        return False
    if run_ctx.get("reactive_wake") or client_controls.system_prompt:
        return False
    if not client_controls.tools_enabled:
        return False
    _ws, tools = _resolve_group_workspace_and_tools(rt, session_id, offline)
    if tools is None or not callable(getattr(tools, "execute", None)):
        return False
    list_fn = getattr(tools, "list_tools", None)
    if not callable(list_fn):
        return False
    return bool(list_fn())


def _member_tool_scope(tools: Any, *, is_primary: bool, disabled: tuple[str, ...]) -> frozenset[str]:
    names: set[str] = set()
    disabled_set = set(disabled)
    for row in tools.list_tools() or ():
        if not isinstance(row, Mapping):
            continue
        name = str(row.get("name") or "").strip()
        if not name or name in _GROUP_FORBIDDEN_TOOLS or name in disabled_set:
            continue
        if not is_primary and name in _PRIMARY_ONLY_GROUP_TOOLS:
            continue
        names.add(name)
    return frozenset(names)


def _format_group_loop_prompt(
    turn_history: list[dict[str, str]],
    prior_actions: list[str],
    *,
    peer_followup_from: str = "",
) -> str:
    if not turn_history:
        return ""
    latest = str(turn_history[-1].get("content") or "").strip()
    prior_lines = [
        str(row.get("content") or "").strip()
        for row in turn_history[:-1][-12:]
        if str(row.get("content") or "").strip()
    ]
    sections: list[str] = []
    if prior_lines:
        sections.append("<recent_group_transcript>\n" + "\n".join(prior_lines) + "\n</recent_group_transcript>")
    if prior_actions:
        sections.append(
            "<this_turn_teammate_actions>\n"
            + "\n".join(prior_actions)
            + "\nDo not repeat edits, commands, or assignments already completed above; "
            "independently verify or handle only remaining work.\n"
            "</this_turn_teammate_actions>"
        )
    if peer_followup_from:
        sections.append(
            f"<peer_followup>\n{peer_followup_from} directly addressed you in this room. "
            "Answer their concrete question, blocker, or handoff concisely and take only the specific "
            "action needed next. Do not repeat full status tables already posted to the owner.\n</peer_followup>"
        )
    sections.append(latest)
    return "\n\n".join(sections)


_PEER_MENTION_RE = re.compile(r"(?<![A-Za-z0-9._-])@([A-Za-z0-9][A-Za-z0-9_-]{0,48})")
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```|`[^`]+`")


def extract_peer_followup_targets(
    reply_text: str,
    *,
    speaker: Any,
    members: Sequence[Any],
) -> list[Any]:
    """Return distinct group members explicitly @mentioned by another member for a direct follow-up."""
    cleaned = _CODE_BLOCK_RE.sub(" ", str(reply_text or ""))
    tokens = [m.group(1).strip().lower() for m in _PEER_MENTION_RE.finditer(cleaned)]
    if not tokens:
        return []
    speaker_id = str(getattr(speaker, "member_id", "") or "").strip().lower()
    targets: list[Any] = []
    seen: set[str] = {speaker_id}
    for tok in tokens:
        for member in members:
            mid = str(getattr(member, "member_id", "") or "").strip().lower()
            if not mid or mid in seen:
                continue
            dname = str(getattr(member, "display_name", "") or "").strip().lower()
            aliases = {mid, dname}
            if getattr(member, "is_primary", False):
                aliases.update({"jaeger", "chief"})
            if tok in aliases:
                seen.add(mid)
                targets.append(member)
                break
    return targets


def enqueue_peer_followups(
    queue: list[tuple[Any, int, str]],
    *,
    reply_text: str,
    member: Any,
    members: Sequence[Any],
    hop: int,
    max_hops: int,
    turns_per_member: Mapping[str, int],
    max_turns_per_member: int,
    replies_count: int,
    max_total_turns: int,
) -> None:
    """Append bounded peer follow-up turns when a reply explicitly @mentions another member."""
    if hop >= max_hops or reply_text.startswith("(Could not reply"):
        return
    queued_ids = {q[0].member_id for q in queue}
    for target in extract_peer_followup_targets(reply_text, speaker=member, members=members):
        if (
            target.member_id not in queued_ids
            and turns_per_member.get(target.member_id, 0) < max_turns_per_member
            and replies_count + len(queue) < max_total_turns
        ):
            queue.append((target, hop + 1, member.display_name))
            queued_ids.add(target.member_id)


def resolve_group_turn_model_or_error(
    rt: Any,
    member: Any,
    *,
    resolver: Any,
    prompt: str,
    client_controls: ClientControls,
    session_model_override: str,
    offline: str,
    has_replies: bool,
    provider_failure_fn: Any,
    failure_fn: Any,
    unconfigured_cls: type,
) -> tuple[Any, str, dict[str, Any] | None]:
    """Resolve one group member's model or return a fatal failure dict when no replies exist yet."""
    try:
        turn_model, model_id = resolver(
            rt, member, prompt=prompt, client_controls=client_controls,
            session_model_override=session_model_override, offline=offline,
        )
    except (ImportError, OSError, ValueError, RuntimeError, PermissionError) as exc:
        if not has_replies:
            return None, "", provider_failure_fn(exc)
        logger.warning("Group member %s model resolution failed: %s", member.member_id, exc)
        return None, "", None
    if turn_model is None and model_id == "local_model_required":
        return (None, "", failure_fn("local_model_required")) if not has_replies else (None, "", None)
    if isinstance(turn_model, unconfigured_cls):
        err = "model_unavailable" if client_controls.model else "setup_required"
        return (None, "", failure_fn(err)) if not has_replies else (None, "", None)
    return turn_model, model_id, None


def _session_mailbox(rt: Any, session_id: str) -> Any:
    coord = getattr(rt, "coordinator", None)
    mailboxes = getattr(coord, "_mailboxes", None)
    if isinstance(mailboxes, Mapping):
        return mailboxes.get(session_id)
    return None


def _channel_recall_enabled(rt: Any, offline: str) -> bool:
    if offline:
        return False
    store = getattr(rt, "store", None)
    awake = getattr(store, "awake", None)
    if awake is None or not callable(getattr(awake, "chat_settings", None)):
        return False
    try:
        return awake.chat_settings().get("chat_recall") is True
    except Exception:  # noqa: BLE001
        logger.debug("chat_settings check failed in group tool executor", exc_info=True)
        return False


def _extract_tool_counts(tool_calls: list[dict[str, Any]]) -> tuple[int, int, int]:
    ok_calls = 0
    failed_calls = 0
    mutating_calls = 0
    for tc in tool_calls:
        if not isinstance(tc, Mapping):
            continue
        ok = tc.get("ok") is not False
        if ok:
            ok_calls += 1
            if str(tc.get("tool") or "").strip() in _MUTATING_TOOL_NAMES:
                mutating_calls += 1
        else:
            failed_calls += 1
    return ok_calls, failed_calls, mutating_calls


def run_group_member_with_tools(
    rt: Any,
    *,
    session_id: str,
    generation: int,
    hub: SessionEventHub,
    member: Any,
    turn_model: Any,
    sys_prompt: str,
    turn_history: list[dict[str, str]],
    prior_actions: list[str],
    prior_mutating_calls: int,
    explicit_mention: bool,
    client_controls: ClientControls,
    offline: str,
    stopped: Any,
    peer_followup_from: str = "",
    complete_fn: Any = complete_model,
) -> dict[str, Any]:
    """Execute one group member turn through a governed, live-streamed AgentLoop."""
    workspace, base_tools = _resolve_group_workspace_and_tools(rt, session_id, offline)
    is_primary = bool(getattr(member, "is_primary", False))
    # Guard against duplicate concurrent file mutations by an unmentioned secondary responder,
    # and keep peer-initiated specialist follow-ups fail-closed read-only.
    member_controls = client_controls
    if (prior_mutating_calls > 0 and not explicit_mention) or (peer_followup_from and not is_primary):
        member_controls = replace(client_controls, read_only_tools=True)
    scope = _member_tool_scope(
        base_tools,
        is_primary=is_primary,
        disabled=member_controls.disabled_tools,
    )
    channel_agent = member.member_id if _channel_recall_enabled(rt, offline) else ""
    tool_gate = ClientToolGate(
        member_controls,
        base_tools,
        scope=scope,
        offline=offline,
        session_id=session_id,
        channel_agent=channel_agent,
        owner_recall=False,
    )

    bus = EventBus()

    def _on_tool_start(ev: Any) -> None:
        payload = dict(ev.payload or {})
        hub.publish(
            session_id,
            "tool.started",
            {
                "tool": str(payload.get("tool") or ""),
                "sender_id": member.member_id,
                "sender_name": member.display_name,
            },
            generation=generation,
        )

    def _on_tool_result(ev: Any) -> None:
        payload = dict(ev.payload or {})
        hub.publish(
            session_id,
            "tool.completed",
            {
                "tool": str(payload.get("tool") or ""),
                "ok": bool(payload.get("ok", False)),
                "sender_id": member.member_id,
                "sender_name": member.display_name,
            },
            generation=generation,
        )

    bus.subscribe("tool.start", _on_tool_start)
    bus.subscribe("tool.result", _on_tool_result)

    loop = AgentLoop(
        model=turn_model,
        tools=tool_gate,
        reliability=ReliabilityEngine(repeat_threshold=3),
        events=bus,
        system_prompt=sys_prompt,
        session_id=session_id,
        name=f"group:{member.member_id}",
        progressive_tools=True,
        toolset_router=DomainToolsetRouter(),
        max_active_tools=24,
        workspace=workspace,
    )
    loop_prompt = _format_group_loop_prompt(
        turn_history,
        prior_actions,
        peer_followup_from=peer_followup_from,
    )
    sup_tok = _TRUSTED_SUPERVISED_SESSION.set(session_id) if is_primary else None
    try:
        raw = loop.run_turn(
            loop_prompt,
            max_steps=16,
            max_tool_calls=40,
            mailbox=_session_mailbox(rt, session_id),
            pre_slice_guard=stopped,
        )
    finally:
        if sup_tok is not None:
            _TRUSTED_SUPERVISED_SESSION.reset(sup_tok)
    tool_calls = list(raw.get("tool_calls") or [])
    ok_calls, failed_calls, mutating_calls = _extract_tool_counts(tool_calls)
    return {
        "content": str(raw.get("content") or "").strip(),
        "usage": dict(raw.get("usage") or {}),
        "verdict": str(raw.get("verdict") or "complete"),
        "tool_calls": tool_calls,
        "ok_tool_calls": ok_calls,
        "failed_tool_calls": failed_calls,
        "mutating_tool_calls": mutating_calls,
        "verification": raw.get("verification") if isinstance(raw.get("verification"), Mapping) else {},
    }


def invoke_group_member(
    rt: Any,
    *,
    session_id: str,
    generation: int,
    hub: SessionEventHub,
    member: Any,
    turn_model: Any,
    model_id: str,
    sys_prompt: str,
    turn_history: list[dict[str, str]],
    prior_actions: list[str],
    prior_mutating_calls: int,
    explicit_mention: bool,
    use_tools: bool,
    client_controls: ClientControls,
    offline: str,
    stopped: Any,
    peer_followup_from: str = "",
    complete_fn: Any = complete_model,
) -> dict[str, Any]:
    """Acquire local model slot if needed and invoke a group member (with governed tools or text-only)."""
    acquired = False
    try:
        local_backend = infer_local_model_backend(model_id)
        if local_backend is not None:
            base_mod = getattr(turn_model, "active_model", getattr(turn_model, "primary", turn_model))
            acquired, reason = rt.governor.acquire_heavy_model(
                model_id,
                tier=PriorityTier.OWNER_WORK,
                owner_tag=session_id,
                estimated_gb=estimate_local_model_gb(model_id, model=base_mod),
                backend=local_backend,
            )
            if not acquired:
                raise RuntimeError(f"Local chat model slot unavailable: {reason}.")
        elif hasattr(turn_model, "local_model") or hasattr(turn_model, "fallbacks"):
            turn_model = guard_local_model_port(
                turn_model,
                governor=rt.governor,
                owner_tag=session_id,
                is_autonomous=False,
            )

        if use_tools:
            return run_group_member_with_tools(
                rt,
                session_id=session_id,
                generation=generation,
                hub=hub,
                member=member,
                turn_model=turn_model,
                sys_prompt=sys_prompt,
                turn_history=turn_history,
                prior_actions=prior_actions,
                prior_mutating_calls=prior_mutating_calls,
                explicit_mention=explicit_mention,
                client_controls=client_controls,
                offline=offline,
                stopped=stopped,
                peer_followup_from=peer_followup_from,
            )
        model_messages = [{"role": "system", "content": sys_prompt}, *turn_history]
        if peer_followup_from:
            model_messages.append({
                "role": "user",
                "content": f"{peer_followup_from} addressed you directly. Reply concisely to their specific point.",
            })
        return dict(complete_fn(turn_model, model_messages, max_tokens=480, temperature=0.6) or {})
    finally:
        if acquired and model_id:
            rt.governor.release_heavy_model(model_id)


def format_member_action_summary(member: Any, res: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int, str]:
    """Extract tool calls, mutating count, and concise teammate ledger line from one member result."""
    member_tools = list(res.get("tool_calls") or []) if isinstance(res, Mapping) else []
    if not member_tools:
        return [], 0, ""
    mut_count = int(res.get("mutating_tool_calls") or 0)
    used_names = ", ".join(dict.fromkeys(str(tc.get("tool") or "") for tc in member_tools if tc.get("tool")))
    line = (
        f"- {member.display_name} (@{member.member_id}) ran: {used_names} "
        f"({int(res.get('ok_tool_calls') or 0)} ok, {int(res.get('failed_tool_calls') or 0)} failed)"
    )
    return member_tools, mut_count, line


def build_group_turn_result(
    *,
    stopped: bool,
    persisted_any: bool,
    replies: list[dict[str, Any]],
    streamed_chunks: list[str],
    group_id: str,
    all_tool_calls: list[dict[str, Any]],
    last_model_id: str,
    total_prompt_tokens: int,
    total_completion_tokens: int,
) -> dict[str, Any]:
    """Build the final structured return payload for an executed group turn."""
    if stopped:
        return {
            "ok": False,
            "verdict": "error",
            "error": "group_interrupted",
            "content": "Group conversation interrupted.",
            "group_messages_persisted": persisted_any,
        }
    if not replies:
        return {
            "ok": False,
            "verdict": "error",
            "content": "None of the group members were able to respond.",
            "error": "no_group_replies",
        }
    return {
        "ok": True,
        "verdict": "complete",
        "content": "\n\n---\n\n".join(streamed_chunks),
        "group_id": group_id,
        "group_messages_persisted": persisted_any,
        "group_replies": replies,
        "tool_calls": all_tool_calls,
        "model_id": last_model_id,
        "usage": {
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "model_calls": len(replies),
        },
    }

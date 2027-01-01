"""Phase 3 — Genuine Agent Independence for JaegerAI Group Chat.

Ensures every agent in a shared room maintains its own:
- Identity, character, and personality
- Perspective-transformed conversation context (own turns = `assistant`, peers/owner = `user`)
  preventing voice bleed and supporting blind independent rounds
- Private personal memory (`memory_snapshot_block` for primary; `SpecialistMemoryStore` +
  `specialist_workspace` for specialists — never leaked across agents unless shared in chat)
- Individual tool permissions (`read_only`, `tool_scope`, `disabled_tools`, `approval_level`)
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jaeger_cognition import IdentityProfile, compile_layered_system_prompt
from jaeger_loop.prompt_compiler import PromptSection, compile_prompt

from ..agent_registry import resolve_agent_id
from ..group_settings import GroupRoomSettings
from .character_catalog_service import resolve_run_character_and_agent
from .specialist_memory_identity import render_specialist_memory_block

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GroupMemberProfile:
    member_id: str
    display_name: str
    role: str
    instructions: str
    model_override: str
    aliases: tuple[str, ...]
    is_primary: bool
    read_only: bool = False
    disabled_tools: tuple[str, ...] = ()
    tool_scope: tuple[str, ...] = ()
    approval_level: str = "standard"
    recommended_tier: str = "auto"


def normalize_member_token(raw: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "", str(raw or "").strip().lower())


def resolve_independent_member_profile(
    rt: Any,
    raw_member_id: str,
    fallback_display: str = "",
) -> GroupMemberProfile | None:
    """Resolve an agent's complete independent identity, capabilities, and permissions."""
    raw = str(raw_member_id or "").strip()
    if not raw:
        return None
    low = raw.lower()
    ident = rt.identity.get() if hasattr(rt, "identity") else IdentityProfile()
    primary_name = str(getattr(ident, "ai_name", "") or "").strip() or "Jaeger"

    if low in ("jaeger", "default", "chief", "primary") or (primary_name and low == primary_name.lower()):
        aliases = tuple(
            dict.fromkeys(
                tok
                for tok in ("jaeger", "default", "chief", normalize_member_token(primary_name))
                if tok
            )
        )
        return GroupMemberProfile(
            member_id="jaeger",
            display_name=primary_name,
            role="Primary Agent & Coordinator",
            instructions="",
            model_override="",
            aliases=aliases,
            is_primary=True,
            read_only=False,
        )

    canonical_id = resolve_agent_id(low) or low
    direct_bot = None
    if getattr(rt, "bot_roster", None) is not None:
        direct_bot = rt.bot_roster.get(canonical_id) or rt.bot_roster.get(low)
        if direct_bot is not None and not getattr(direct_bot, "enabled", True):
            return None

    spec_agent = None
    try:
        _, spec_agent = resolve_run_character_and_agent(rt, character_id="default", agent_id=canonical_id)
    except Exception:
        logger.debug("Could not resolve native specialist identity for %s", canonical_id, exc_info=True)

    display_name = ""
    role = "Specialist Agent"
    instructions_parts: list[str] = []
    aliases_set: set[str] = {normalize_member_token(raw), normalize_member_token(canonical_id)}
    disabled_tools: set[str] = set()
    read_only = False
    tool_scope: tuple[str, ...] = ()
    approval_level = "standard"
    recommended_tier = "auto"

    if direct_bot is not None:
        display_name = str(getattr(direct_bot, "name", "") or "").strip()
        spec_text = str(getattr(direct_bot, "specialty", "") or "").strip()
        if spec_text:
            role = spec_text
        instr = str(getattr(direct_bot, "instructions", "") or "").strip()
        if instr:
            instructions_parts.append(instr)
        for alias in getattr(direct_bot, "aliases", ()) or ():
            tok = normalize_member_token(str(alias))
            if tok:
                aliases_set.add(tok)
        for dt in getattr(direct_bot, "disabled_tools", ()) or ():
            if str(dt).strip():
                disabled_tools.add(str(dt).strip())
        approval_level = str(getattr(direct_bot, "approval_level", "standard") or "standard").strip().lower()
        if approval_level == "read_only":
            read_only = True

    if spec_agent is not None:
        if not display_name:
            display_name = str(getattr(spec_agent, "name", "") or "").strip()
        if role == "Specialist Agent" and getattr(spec_agent, "role", ""):
            role = str(spec_agent.role).strip()
        discipline = str(getattr(spec_agent, "discipline", "") or "").strip()
        if discipline and discipline not in instructions_parts:
            instructions_parts.append(discipline)
        aliases_set.add(normalize_member_token(spec_agent.name))
        if getattr(spec_agent, "read_only", False) and direct_bot is None:
            read_only = True
        raw_scope = getattr(spec_agent, "tool_scope", ()) or ()
        if isinstance(raw_scope, (list, tuple)):
            tool_scope = tuple(str(t).strip() for t in raw_scope if str(t).strip())
        recommended_tier = str(getattr(spec_agent, "recommended_tier", "auto") or "auto").strip().lower()

    if not display_name:
        display_name = fallback_display.strip() or raw.replace("_", " ").title()
    aliases_set.add(normalize_member_token(display_name))
    aliases_set.discard("")

    return GroupMemberProfile(
        member_id=canonical_id,
        display_name=display_name,
        role=role,
        instructions="\n".join(instructions_parts).strip(),
        model_override=str(getattr(direct_bot, "model_override", "") or "").strip() if direct_bot is not None else "",
        aliases=tuple(sorted(aliases_set)),
        is_primary=False,
        read_only=read_only,
        disabled_tools=tuple(sorted(disabled_tools)),
        tool_scope=tool_scope,
        approval_level=approval_level,
        recommended_tier=recommended_tier,
    )


def _coalesce_alternating_messages(entries: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    """Coalesce consecutive same-role messages so strict alternating LLM providers never fail."""
    coalesced: list[dict[str, str]] = []
    for item in entries:
        role = str(item.get("role") or "user")
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        if coalesced and coalesced[-1]["role"] == role:
            coalesced[-1]["content"] = f"{coalesced[-1]['content']}\n\n{content}"
        else:
            coalesced.append({"role": role, "content": content})
    return coalesced


def build_member_independent_history(
    rt: Any,
    session_id: str,
    *,
    member: GroupMemberProfile,
    settings: GroupRoomSettings,
    owner_label: str,
    primary_name: str,
    effective_prompt: str,
    raw_prompt: str,
    current_request_id: str = "",
    current_round_replies: Sequence[Mapping[str, Any]] = (),
    blind_round: bool = False,
    reply_to: Mapping[str, Any] | None = None,
    limit: int = 24,
) -> list[dict[str, str]]:
    """Build an agent's perspective-specific conversation history.

    - Own prior messages become `role="assistant"` (unprefixed, preventing self-prefixing & voice bleed).
    - Owner and teammate messages become `role="user"` with explicit speaker tags.
    - Respects context compaction boundaries (`get_context_reset_after_id`).
    - When `blind_round=True` (`independent` / `consensus` deliberation), omits `current_round_replies`
      from peers so agents think independently without seeing teammates' current-round drafts.
    """
    store = getattr(rt, "store", None)
    rows: list[dict[str, Any]] = []
    if store is not None and callable(getattr(store, "list_messages", None)):
        after_id = 0
        if callable(getattr(store, "get_context_reset_after_id", None)):
            try:
                after_id = int(store.get_context_reset_after_id(session_id) or 0)
            except Exception:
                logger.debug("Could not query compaction cursor for %s", session_id, exc_info=True)
        try:
            if after_id > 0:
                rows = list(store.list_messages(session_id, after_id=after_id, limit=max(limit * 2, 40)) or [])[-limit:]
            else:
                rows = list(store.list_messages(session_id, latest=True, limit=limit) or [])
        except TypeError:
            rows = list(store.list_messages(session_id, limit=limit) or [])[-limit:]

    if current_request_id:
        rows = [row for row in rows if (row.get("metadata") or {}).get("request_id") != current_request_id]
    # Drop the already-persisted trailing user row if it matches the current turn's raw_prompt
    if not current_request_id and rows and str(rows[-1].get("role") or "").lower() == "user":
        last_body = str(rows[-1].get("content") or "").strip()
        if raw_prompt.strip() and (last_body == raw_prompt.strip() or raw_prompt.strip() in last_body):
            rows = rows[:-1]

    entries: list[dict[str, str]] = []
    for row in rows:
        role = str(row.get("role") or "").strip().lower()
        content = str(row.get("content") or "").strip()
        if role not in ("user", "assistant", "system") or not content:
            continue
        meta = data if isinstance(data := row.get("metadata"), Mapping) else {}
        if meta.get("source") == "compaction_summary" or role == "system":
            entries.append({"role": "user", "content": f"[Room Context Summary]: {content}"})
            continue
        if role == "user":
            quote = _format_reply_quote(meta.get("reply_to") if isinstance(meta.get("reply_to"), Mapping) else None)
            entries.append({"role": "user", "content": f"[{owner_label}]{quote}: {content}"})
            continue

        sender_id = str(meta.get("sender_id") or meta.get("agent_id") or "").strip().lower()
        speaker = str(meta.get("sender_name") or meta.get("agent_name") or sender_id or primary_name).strip()
        is_self = (
            sender_id == member.member_id.lower()
            or (member.is_primary and sender_id in ("jaeger", "default", "chief", ""))
            or speaker.lower() == member.display_name.lower()
        )
        if is_self:
            entries.append({"role": "assistant", "content": content})
        elif settings.shared_room_history:
            entries.append({"role": "user", "content": f"[Teammate {speaker} (@{sender_id or 'peer'})]: {content}"})

    quote_prefix = _format_reply_quote(reply_to)

    if not blind_round and settings.shared_room_history:
        for rep in current_round_replies:
            rep_sender = str(rep.get("sender_id") or "").strip().lower()
            rep_name = str(rep.get("sender_name") or rep_sender).strip()
            rep_body = str(rep.get("content") or "").strip()
            if not rep_body:
                continue
            if rep_sender == member.member_id.lower():
                entries.append({"role": "assistant", "content": rep_body})
            else:
                entries.append({"role": "user", "content": f"[Teammate {rep_name} (@{rep_sender})]: {rep_body}"})

    entries.append({"role": "user", "content": f"[{owner_label}]{quote_prefix}: {effective_prompt}"})
    return _coalesce_alternating_messages(entries)


def _format_reply_quote(reply_to: Mapping[str, Any] | None) -> str:
    if not isinstance(reply_to, Mapping):
        return ""
    author = str(reply_to.get("sender_name") or reply_to.get("sender_id") or "").strip()
    excerpt = " ".join(str(reply_to.get("excerpt") or reply_to.get("content") or "").split())[:140]
    if not author and not excerpt:
        return ""
    return f" (replying to {author or 'message'}: \"{excerpt}\")" if excerpt else f" (replying to {author})"


def _load_private_agent_memory_block(rt: Any, member: GroupMemberProfile) -> str:
    """Load private personal memory strictly scoped to `member` (never shared across agents)."""
    blocks: list[str] = []
    if member.is_primary:
        try:
            from .memory_wiki_service import memory_snapshot_block

            if rt.store.awake.chat_settings().get("chat_recall") is not True:
                return ""

            snap = memory_snapshot_block(rt)
            if snap:
                blocks.append(f"<private_agent_memory agent=\"@{member.member_id}\">\n{snap}\n</private_agent_memory>")
        except Exception:
            logger.debug("Primary private memory block unavailable", exc_info=True)
        return "\n\n".join(blocks)

    spec_mem = getattr(rt, "specialist_memory", None)
    if spec_mem is None:
        try:
            from .subagent_memory_tools import _specialist_memory_store

            spec_mem = _specialist_memory_store(rt)
        except Exception:
            logger.debug("Lazy specialist memory store lookup skipped", exc_info=True)
    if spec_mem is not None:
        try:
            rendered = render_specialist_memory_block(spec_mem, member.member_id, limit=10, max_chars=1_800)
            if rendered:
                blocks.append(
                    f"<private_agent_memory agent=\"@{member.member_id}\">\n{rendered}\n"
                    "(Private to you unless you choose to reference a relevant technical fact.)\n"
                    "</private_agent_memory>"
                )
        except Exception:
            logger.debug("Specialist private memory lookup failed for %s", member.member_id, exc_info=True)

    roster = getattr(rt, "bot_roster", None)
    direct_bot = roster.get(member.member_id) if roster is not None and callable(getattr(roster, "get", None)) else None
    if direct_bot is not None:
        try:
            from ..specialist_workspace import direct_context

            ws_ctx = direct_context(rt, direct_bot, False)
            if ws_ctx and ws_ctx.strip():
                blocks.append(ws_ctx.strip())
        except Exception:
            logger.debug("Specialist workspace context unavailable for %s", member.member_id, exc_info=True)
    return "\n\n".join(blocks)


_MODE_GUIDANCE: dict[str, str] = {
    "natural": "Organic conversation: speak naturally in your own voice, add value without repeating teammates, and pass or react when nothing new is needed.",
    "casual": "Relaxed, personable conversation: natural banter, warmth, and distinct personality are welcome.",
    "round_robin": "Structured round-robin turn: give your clear, concise perspective for your turn in sequence.",
    "independent": "Independent blind opinion: you have NOT seen teammates' answers for this prompt. Form your own authentic, independent judgment.",
    "debate": "Constructive debate: rigorously defend your position and respectfully challenge assumptions or weak arguments with evidence.",
    "consensus": "Consensus deliberation: contribute your strongest analysis and concrete trade-offs so the room converges on one unified recommendation.",
    "collaboration": "Active collaboration: coordinate tasks directly with teammates (@mention a teammate when handing off a concrete step) without asking the owner to relay messages.",
    "lead_reviewer": "Lead & Reviewer discipline: the Lead executes/proposes; the Reviewer independently verifies evidence, edge cases, and regressions.",
    "mention_only": "Mention-only discipline: answer the specific question directed at you concisely and accurately.",
    "custom": "Follow the room's configured participation and custom conversation rules.",
}


def build_independent_system_prompt(
    rt: Any,
    member: GroupMemberProfile,
    *,
    group_name: str,
    group_description: str = "",
    all_members: Sequence[GroupMemberProfile],
    settings: GroupRoomSettings,
    effective_mode: str,
    owner_label: str,
    tools_enabled: bool = False,
    allow_owner_recall: bool = False,
    can_pass: bool = False,
    role_directive: str = "",
    workspace_path: Path | None = None,
) -> str:
    """Compile a single agent's layered identity, private memory, and mode-aware group contract."""
    ident = rt.identity.get() if hasattr(rt, "identity") else IdentityProfile()
    if member.is_primary:
        base = compile_layered_system_prompt(ident, character=None, agent=None)
    else:
        spec_agent = None
        try:
            _, spec_agent = resolve_run_character_and_agent(rt, character_id="default", agent_id=member.member_id)
        except Exception:
            logger.debug("Specialist prompt resolution fallback for %s", member.member_id, exc_info=True)
        member_identity = IdentityProfile(ai_name=member.display_name, owner_name=ident.owner_name)
        base = compile_layered_system_prompt(member_identity, character=None, agent=spec_agent)
        if member.instructions:
            base += f"\n\n[Specialist Profile: {member.display_name} (@{member.member_id})]\n{member.instructions}"

    agent_cfg = settings.agent_config(member.member_id)
    if agent_cfg.personality and agent_cfg.personality != "balanced":
        base += f"\n\n[Room Personality Style]: Adopt a {agent_cfg.personality} conversational cadence while staying true to your expertise."

    if settings.individual_agent_memory and (
        not member.is_primary or (allow_owner_recall and settings.cross_room_memory == "on")
    ):
        priv_mem = _load_private_agent_memory_block(rt, member)
        if priv_mem:
            base += f"\n\n{priv_mem}"

    roster_lines = "\n".join(
        f"- {m.display_name} (@{m.member_id}) — {m.role}"
        + (" [you]" if m.member_id == member.member_id else "")
        + (" [muted]" if settings.agent_config(m.member_id).muted else "")
        + (" [room lead]" if settings.default_leader and settings.default_leader.lower() == m.member_id.lower() else "")
        for m in all_members
    )
    tool_rule = (
        "- You have live governed tools enabled according to your individual permissions. Use tools directly to inspect or verify before claiming execution results.\n"
        if tools_enabled
        else "- Tools are disabled for your turn (text-only/read-locked). Do not claim to have run commands or modified files.\n"
    )
    disagreement_rule = (
        "- Respectful disagreement is encouraged when you spot a flaw, trade-off, or better alternative—do not rubber-stamp teammates.\n"
        if settings.allow_disagreements
        else "- Keep responses aligned and constructive.\n"
    )
    silence_rule = (
        "- Silence is a legitimate decision: if a teammate already answered completely and you have no genuinely new insight, correction, or action to add, output ONLY `[PASS]` (or `[REACT:👍]` / `[REACT:✅]` / `[REACT:👀]` to react without adding text noise).\n"
        if can_pass and settings.allow_silence
        else ""
    )
    shared_proj = ""
    if settings.shared_project_knowledge:
        parts: list[str] = []
        if group_description.strip():
            parts.append(f"Room purpose: {group_description.strip()}")
        if workspace_path is not None:
            parts.append(f"Shared workspace: {workspace_path}")
        if settings.custom_rules.strip():
            parts.append(f"Custom room rules: {settings.custom_rules.strip()}")
        if parts:
            shared_proj = "\n" + "\n".join(parts) + "\n"

    mode_line = _MODE_GUIDANCE.get(effective_mode, _MODE_GUIDANCE["natural"])
    directive_line = f"Turn assignment: {role_directive}\n" if role_directive else ""

    group_block = (
        f"\n\n<group_chat_context>\n"
        f"Room: {group_name}\n"
        f"Owner in room: {owner_label}\n"
        f"Conversation mode: {effective_mode}\n"
        f"Mode policy: {mode_line}\n"
        f"{directive_line}"
        f"{shared_proj}"
        f"Active members in this group chat ({len(all_members)}):\n"
        f"{roster_lines}\n\n"
        f"Group chat rules:\n"
        f"- You are speaking as **{member.display_name}** (@{member.member_id}). Stay authentically in your own voice and specialty.\n"
        f"- Acknowledge the room and your teammates naturally; NEVER write dialogue on behalf of another agent.\n"
        f"- Do NOT prefix your reply with your own name (the UI displays your speaker badge).\n"
        "- Answer simple questions directly. Stop investigating once you have enough evidence. "
        "Distinguish what you verified from teammate reports and open questions.\n"
        f"{tool_rule}"
        f"{disagreement_rule}"
        f"{silence_rule}"
        f"</group_chat_context>"
    )
    compiled = compile_prompt(
        "group",
        base_sections=[
            PromptSection(name="member_identity", text=base, kind="instance"),
            PromptSection(name="group_chat_context", text=group_block.strip(), kind="dynamic"),
        ],
        tools_enabled=tools_enabled,
        milestone_updates=False,
    )
    return compiled.text


__all__ = [
    "GroupMemberProfile",
    "build_independent_system_prompt",
    "build_member_independent_history",
    "normalize_member_token",
    "resolve_independent_member_profile",
]

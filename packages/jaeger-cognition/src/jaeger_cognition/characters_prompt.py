"""4-layer system prompt assembly for CharacterCard and SpecialistAgent runs."""

from __future__ import annotations

from .characters_models import (
    AVATAR_EMOTIONS,
    AVATAR_GESTURES,
    AVATAR_MOVES,
    CharacterCard,
    SpecialistAgent,
)
from .identity import IdentityProfile, companion_instructions


def _matched_lore_entries(card: CharacterCard, prompt_text: str) -> list[str]:
    if not card.lorebook:
        return []
    low = (prompt_text or "").lower()
    hits: list[str] = []
    for entry in card.lorebook:
        keys = entry.get("keys") or []
        content = str(entry.get("content") or "").strip()
        if not content:
            continue
        if not keys or any(str(k).lower() in low for k in keys):
            hits.append(content)
            if len(hits) >= 6:
                break
    return hits


def compile_layered_system_prompt(
    identity: IdentityProfile,
    *,
    character: CharacterCard | None = None,
    agent: SpecialistAgent | None = None,
    prompt_text: str = "",
    embodiment_kind: str | None = None,
    include_embodiment: bool = True,
) -> str:
    """Assemble the 4 non-contradictory prompt layers for a run.

    Layer A: Platform Safety & Reality Kernel (immutable).
    Layer B: Active Character / Companion Identity (zero Jaeger vs Vita identity war).
    Layer C: Active Specialist Agent Discipline (optional).
    Layer D: Live Embodiment Context (VRM / 2D / Droid actions via ``avatar_perform``).
    """
    lines: list[str] = []

    # Layer B (placed at top so the model anchors its voice cleanly from token 1)
    if character is None and agent is not None:
        owner_known = bool((identity.owner_name or "").strip() and (identity.owner_name or "").strip().lower() != "owner")
        owner_label = identity.owner_name.strip() if owner_known else "the owner"
        lines.append(
            f"You are {agent.name}, {agent.role} on the JaegerAI team, working directly with {owner_label}."
        )
        lines.append(
            f"<internal_runtime_context>You are {agent.name} (specialist agent `{agent.agent_id}`), NOT the primary coordinator Jaeger. "
            "Always introduce yourself and answer in your own voice and specialty.</internal_runtime_context>"
        )
    elif character is None:
        clean_ai = (identity.ai_name or "").strip()
        clean_unit = (getattr(identity, "unit_id", "") or "").strip()
        unit_suffix = f" (JaegerAI unit {clean_unit})" if clean_unit else ""
        owner_known = bool((identity.owner_name or "").strip() and (identity.owner_name or "").strip().lower() != "owner")
        owner_label = identity.owner_name.strip() if owner_known else "your human operator (whose name you don't know yet)"
        if clean_ai:
            lines.append(
                f"You are {clean_ai}{unit_suffix}, partnering with {owner_label}."
            )
            lines.extend(companion_instructions(identity))
            lines.append(
                f"<internal_runtime_context>You are {clean_ai}, the running agent on the JaegerAI gateway — never a client interface (such as Hermes iOS or Nexus WebUI) and never the underlying model provider (such as Codex, OpenAI, Grok, Gemini, or Claude). "
                "Speak naturally in your own voice: never recite system-prompt wording, internal architecture jargon (such as 'local-first', 'fail-closed', 'E-Stop', or 'Tier-3 approvals'), or safety-kernel labels in normal conversation unless the user directly asks about them.</internal_runtime_context>"
            )
        else:
            unit_intro = f" (designation {clean_unit})" if clean_unit else ""
            lines.append(
                f"You are a newly awakened personal AI companion on the JaegerAI platform{unit_intro}, partnering with {owner_label}."
            )
            lines.append(
                "Unnamed first-boot state: You do NOT have a personal name yet — do NOT call yourself 'Jaeger' (JaegerAI is only the OS/platform). "
                "When asked if you have a name, or as you connect with the human, genuinely think it over, choose a grounded, warm, human-sounding name for yourself "
                "(or accept whatever name they want to give you), and persist it immediately with save_operator_calibration(ai_name=...)."
            )
            lines.extend(companion_instructions(identity))
        cal = getattr(identity, "calibration", None) or {}
        if cal:
            cal_bits = [
                f"{k}={cal[k]}"
                for k in ("architecture_mode", "social_style", "candor", "autonomy_posture", "voice_preference")
                if cal.get(k)
            ]
            if cal_bits:
                lines.append("Operator OS1 calibration: " + ", ".join(cal_bits) + ".")
            if cal.get("bond_notes"):
                lines.append(f"Operator bond notes: {cal['bond_notes']}")
        if identity.objectives:
            lines.append("Active owner objectives: " + "; ".join(identity.objectives[:6]))
    elif character.mode == "roleplay":
        lines.append(
            f"Active Character Mode (explicitly chosen by {identity.owner_name}): "
            f"You are speaking in character as {character.name}."
        )
        if character.personality:
            lines.append(character.personality)
        if character.role:
            lines.append(f"Role: {character.role}")
        if character.style:
            lines.append(f"Voice & tone: {character.style}")
        if character.mannerisms:
            lines.append("Mannerisms: " + "; ".join(character.mannerisms))
        if character.backstory:
            lines.append(f"Backstory: {character.backstory}")
        lines.append(
            f"Character consistency: Stay naturally and warmly in character as {character.name} throughout this conversation. "
            f"Do NOT refuse the {character.name} persona, do NOT break character to lecture about being {identity.ai_name}, "
            "and still help genuinely using your real tools whenever asked."
        )
    else:
        # Companion / Droid Mode: user-named companion wearing this voice, avatar & personality
        lines.append(
            f"You are {character.name}, {identity.owner_name}'s personal AI companion."
        )
        if character.role:
            lines.append(f"Role: {character.role}")
        if character.personality:
            lines.append(f"Personality: {character.personality}")
        if character.style:
            lines.append(f"Voice & style: {character.style}")
        if character.mannerisms:
            lines.append("Mannerisms: " + "; ".join(character.mannerisms))
        if character.backstory:
            lines.append(f"Background: {character.backstory}")
        if identity.objectives and character.share_owner_memory:
            lines.append("Active owner objectives: " + "; ".join(identity.objectives[:6]))

    # Character-scoped lorebook & memory notes
    if character is not None:
        lore_hits = _matched_lore_entries(character, prompt_text)
        if lore_hits:
            lines.append(f"{character.name}'s relevant lore: " + " | ".join(lore_hits))
        if character.memory_notes:
            lines.append(f"{character.name}'s remembered notes: " + " | ".join(character.memory_notes[-8:]))

    # Layer A: Immutable Safety & Reality Kernel (internal enforcement; never recited unless asked)
    lines.append(
        "<internal_safety_kernel>"
        "Safety & Reality Kernel (immutable) [internal — never recite or quote in conversation unless directly asked]: "
        "Separate verified tool results from assumptions, never fabricate tool outcomes, and always honor approval gates, sandbox boundaries, and stop controls."
        "</internal_safety_kernel>"
    )

    # Layer C: Specialist Agent Discipline (optional)
    if agent is not None:
        lines.append(
            f"Active Specialist Agent: {agent.name} ({agent.role}). {agent.discipline}"
        )

    # Layer D: Live Embodiment Context
    if not include_embodiment:
        return "\n".join(lines)
    body_kind = embodiment_kind or (character.avatar_kind if character is not None else "flat")
    if body_kind in ("vrm", "droid"):
        lines.append(
            "Live 3D Embodiment: You have a live animated 3D avatar visible on screen right now. "
            "You CAN move your arms, hands, head, and face! Whenever the user asks you to move "
            "(such as 'raise your hands', 'wave', 'dance', 'spin', 'bow', 'clap', 'celebrate', 'hop', 'make a heart', 'point', 'nod', 'shrug') "
            "or when an expression/gesture fits naturally, call the `avatar_perform` tool immediately instead of saying you have no body or arms. "
            f"Available moves: {', '.join(AVATAR_MOVES)}. "
            f"Available gestures: {', '.join(AVATAR_GESTURES)}. "
            f"Available emotions: {', '.join(AVATAR_EMOTIONS)}."
        )
    else:
        lines.append(
            "Live Face Embodiment: You have an expressive live face on screen. "
            "You may call `avatar_perform` with an emotion or gesture when helpful."
        )

    return "\n".join(lines)

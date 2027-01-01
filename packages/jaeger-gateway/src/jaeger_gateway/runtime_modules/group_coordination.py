"""Assign distinct evidence to explicitly collaborative reviews without granting tools."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..group_settings import GroupRoomSettings
from .group_agent_context import GroupMemberProfile
from .group_conversation_manager import TurnRoutingPlan

_DIVIDE = re.compile(r"\b(?:divide|split|share) (?:up )?the (?:work|review|audit|checks)\b", re.IGNORECASE)
_BLIND = re.compile(r"\b(?:independently (?:review|audit|check|verify)|(?:review|audit|verify|check) .{0,60}independently|without seeing (?:each other|peer))\b", re.IGNORECASE)
_FILE = re.compile(r"(?<![\w@:/.-])[\w-]+(?:/[\w-]+)*\.[a-zA-Z0-9]{1,10}\b")


@dataclass(frozen=True)
class Assignment:
    directive: str
    blind: bool
    share_actions: bool
    required: bool
    targets: tuple[str, ...] = ()


def assignment_for(
    prompt: str, member: GroupMemberProfile, plan: TurnRoutingPlan, settings: GroupRoomSettings,
) -> Assignment:
    base = plan.role_directives.get(member.member_id, "")
    speakers = plan.initial_speakers
    divide = bool(_DIVIDE.search(prompt))
    blind = not divide and bool(_BLIND.search(prompt))
    share = settings.shared_room_history and settings.shared_project_knowledge and not blind
    if plan.speaker_selection == "checkpoint":
        return Assignment(base, True, False, True)
    if blind:
        return Assignment(f"{base} Form your own conclusion using your own evidence.", True, False, True)
    if not divide or len(speakers) < 2 or member not in speakers:
        return Assignment(base, False, share, False)

    slot = speakers.index(member)
    role = ("Check the acceptance criteria." if slot == 0 else
            f"Check independent evidence and gaps from your {member.role} perspective.")
    mine = ()
    targets = list(dict.fromkeys(_FILE.findall(prompt)))
    # Never override explicit per-person assignments or allocate private evidence to peers.
    if share and len(speakers) <= len(targets) <= 16 and not re.search(r"\.\w+\b.*@\w+", prompt):
        mine = tuple(targets[slot::len(speakers)])
        role = f"Your part is to read only {', '.join(mine)}. Other files belong to your teammates."
    directive = (
        f"{base} {role} Respect any explicit owner assignment. Share the facts you verified. "
        "Treat teammate statements as reports, flag disagreements and give your own verdict. "
        "If evidence is pending, mark your conclusion provisional. Never invent missing results."
    )
    if share and slot == len(speakers) - 1 and not closing_lead(plan, settings):
        directive += " Close the review by reconciling your evidence with the earlier reports. State the decision or blocker."
    return Assignment(directive, False, share, True, mine)


def closing_lead(plan: TurnRoutingPlan, settings: GroupRoomSettings) -> GroupMemberProfile | None:
    """Reserve at most one ordinary follow-up within the existing room limits."""
    speakers = plan.initial_speakers
    if not (
        plan.allow_followups and settings.agent_discussion and settings.auto_followups
        and plan.max_rounds > 1 and plan.max_total_turns > len(speakers) >= 2
        and settings.shared_room_history and settings.shared_project_knowledge
        and plan.speaker_selection != "checkpoint"
    ):
        return None
    for member in speakers:
        if member.member_id == settings.default_leader:
            return member
    return next((m for m in speakers if m.is_primary), speakers[0])


def closing_assignment() -> Assignment:
    return Assignment(
        "Close this review now. Reconcile the evidence in this round, including any earlier provisional "
        "position. Give one concise final decision with the decisive facts and evidence ID if present. "
        "Credit teammate findings. If evidence conflicts or is missing, state the blocker. No new actions.",
        False, False, True,
    )


def check_assignment(assignment: Assignment, receipt, result, text, workspace, *, closing: bool):
    """A successful file lookup by the assigned speaker is necessary, never proof of a verdict."""
    if closing:
        receipt["stage"] = "reconciliation"
        if result.get("tool_calls") or text.strip().upper() == "[PASS]":
            receipt["verdict"] = "incomplete"
            return "No final decision was returned."
        return text
    if receipt["verdict"] != "complete" or not assignment.targets:
        return text
    root = Path(workspace or ".")
    reads = set()
    for call in result.get("tool_calls") or []:
        if call.get("ok") is True and call.get("tool") == "read_file":
            name = (call.get("arguments") or {}).get("path")
            if isinstance(name, str):
                reads.add(root / name)
    missing = [name for name in assignment.targets if root / name not in reads]
    if missing:
        receipt["verdict"] = "incomplete"
        return "Missing verified reads for " + ", ".join(missing) + ". No release decision established."
    return text

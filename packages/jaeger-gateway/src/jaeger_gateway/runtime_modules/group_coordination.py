"""Assign distinct evidence to explicitly collaborative reviews without granting tools."""

from __future__ import annotations

import re
from dataclasses import dataclass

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
    targets = list(dict.fromkeys(_FILE.findall(prompt)))
    # Never override explicit per-person assignments or allocate private evidence to peers.
    if share and len(speakers) <= len(targets) <= 16 and not re.search(r"\.\w+\b.*@\w+", prompt):
        mine = ", ".join(targets[slot::len(speakers)])
        role = f"Your part is to read only {mine}. Other files belong to your teammates."
    directive = (
        f"{base} {role} Respect any explicit owner assignment. Share the facts you verified. "
        "Treat teammate statements as reports, flag disagreements and give your own verdict. "
        "If evidence is pending, mark your conclusion provisional. Never invent missing results."
    )
    return Assignment(directive, False, share, True)

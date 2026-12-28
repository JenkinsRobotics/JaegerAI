"""CharacterCard, SpecialistAgent data models, avatar vocabulary, and built-in specialist roster."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping

AVATAR_MOVES: tuple[str, ...] = (
    "raise_hands",
    "celebrate",
    "dance",
    "spin",
    "hop",
    "clap",
    "bow",
    "heart",
    "point",
)

AVATAR_GESTURES: tuple[str, ...] = (
    "wave",
    "nod",
    "shake",
    "wink",
    "shrug",
    "tilt",
    "bounce",
    "gasp",
    "sigh",
    "think",
)

AVATAR_EMOTIONS: tuple[str, ...] = (
    "neutral",
    "joy",
    "excited",
    "love",
    "sad",
    "angry",
    "surprised",
    "scared",
    "thinking",
    "confused",
    "shy",
    "smug",
    "sleepy",
    "laughing",
    "singing",
)

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def slugify_character_id(raw: str) -> str:
    clean = _SLUG_RE.sub("_", (raw or "").strip().lower()).strip("_-")
    return clean[:48] or f"char_{int(time.time())}"


@dataclass(slots=True)
class CharacterCard:
    character_id: str
    name: str
    mode: str = "companion"  # "companion" | "roleplay"
    role: str = ""
    personality: str = ""
    style: str = ""
    mannerisms: list[str] = field(default_factory=list)
    backstory: str = ""
    first_message: str = ""
    lorebook: list[dict[str, Any]] = field(default_factory=list)
    memory_notes: list[str] = field(default_factory=list)
    share_owner_memory: bool = True
    voice_id: str = "af_heart"
    avatar_kind: str = "flat"  # "vrm" | "flat" | "image" | "droid"
    avatar_pack: str = ""
    model_url: str = ""
    portrait: str = ""
    tags: list[str] = field(default_factory=list)
    source: str = "user"  # "builtin" | "vrm_pack" | "user" | "imported_v2" | "imported_v3"
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "CharacterCard":
        cid = slugify_character_id(str(raw.get("character_id") or raw.get("id") or raw.get("name") or "companion"))
        mode = str(raw.get("mode") or "companion").strip().lower()
        if mode not in ("companion", "roleplay"):
            mode = "companion"
        avatar_kind = str(raw.get("avatar_kind") or "flat").strip().lower()
        if avatar_kind == "portrait":
            avatar_kind = "image"
        if avatar_kind not in ("vrm", "flat", "image", "video", "droid"):
            avatar_kind = "flat"
        mannerisms_raw = raw.get("mannerisms") or []
        if isinstance(mannerisms_raw, str):
            mannerisms = [s.strip() for s in mannerisms_raw.split(";") if s.strip()]
        else:
            mannerisms = [str(s).strip() for s in mannerisms_raw if str(s).strip()]
        lore_raw = raw.get("lorebook") or []
        lorebook: list[dict[str, Any]] = []
        if isinstance(lore_raw, list):
            for entry in lore_raw:
                if not isinstance(entry, Mapping):
                    continue
                content = str(entry.get("content") or "").strip()
                if not content:
                    continue
                keys = [str(k).strip() for k in (entry.get("keys") or []) if str(k).strip()]
                lorebook.append({"keys": keys, "content": content})
        notes = [str(n).strip() for n in (raw.get("memory_notes") or []) if str(n).strip()][:40]
        tags = [str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()][:12]
        now = time.time()
        return cls(
            character_id=cid,
            name=str(raw.get("name") or cid).strip() or cid,
            mode=mode,
            role=str(raw.get("role") or "").strip(),
            personality=str(raw.get("personality") or "").strip(),
            style=str(raw.get("style") or "").strip(),
            mannerisms=mannerisms[:12],
            backstory=str(raw.get("backstory") or raw.get("description") or "").strip(),
            first_message=str(raw.get("first_message") or raw.get("first_mes") or "").strip(),
            lorebook=lorebook[:64],
            memory_notes=notes,
            share_owner_memory=bool(raw.get("share_owner_memory", True)),
            voice_id=str(raw.get("voice_id") or "af_heart").strip() or "af_heart",
            avatar_kind=avatar_kind,
            avatar_pack=str(raw.get("avatar_pack") or "").strip(),
            model_url=str(raw.get("model_url") or "").strip(),
            portrait=str(raw.get("portrait") or "").strip(),
            tags=tags,
            source=str(raw.get("source") or "user").strip() or "user",
            created_at=float(raw.get("created_at") or now),
            updated_at=float(raw.get("updated_at") or now),
        )


@dataclass(frozen=True, slots=True)
class SpecialistAgent:
    agent_id: str
    name: str
    role: str
    description: str
    discipline: str
    recommended_tier: str = "auto"  # "local" | "cloud" | "auto"
    tool_scope: tuple[str, ...] = ()
    read_only: bool = False
    icon: str = "cpu"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


BUILTIN_SPECIALIST_AGENTS: tuple[SpecialistAgent, ...] = (
    SpecialistAgent(
        agent_id="systems_principal",
        name="Systems Principal",
        role="Implementation & Architecture",
        description="Plans clean diffs, writes production code, and verifies every change with tests.",
        discipline=(
            "Focus on clean architecture, small verified diffs, strict package boundaries, and concrete tests. "
            "Verify every claim against actual files and test runs."
        ),
        recommended_tier="cloud",
        tool_scope=("workspace", "shell", "git", "tests"),
        read_only=False,
        icon="code",
    ),
    SpecialistAgent(
        agent_id="reliability_auditor",
        name="Reliability Auditor",
        role="Security, Testing & Incident RCA",
        description="Finds regressions, security risks, and root causes with reproducible evidence.",
        discipline=(
            "Prioritize failing tests, security posture, severity, and blast radius. "
            "Never treat urgency as permission to bypass Tier-3 approvals or E-Stop."
        ),
        recommended_tier="cloud",
        tool_scope=("workspace_read", "tests", "diagnostics"),
        read_only=True,
        icon="shield",
    ),
    SpecialistAgent(
        agent_id="research_strategist",
        name="Research Strategist",
        role="Web Research, Synthesis & Trade-offs",
        description="Compares options, audits external tools/repos, and separates evidence from inference.",
        discipline=(
            "Compare concrete options, name real trade-offs, cite primary sources, "
            "and clearly separate verified facts from hypotheses."
        ),
        recommended_tier="auto",
        tool_scope=("web_search", "web_fetch", "youtube", "memory"),
        read_only=True,
        icon="compass",
    ),
    SpecialistAgent(
        agent_id="robotics_architect",
        name="Robotics & Droid Operator",
        role="Physical Droid, Camera & Hardware",
        description="Operates connected cameras, gimbals, avatars, and embedded hardware safely.",
        discipline=(
            "Work physical-first with exact hardware readings, timing, and E-Stop safety. "
            "Never invent sensor state; call droid_look or hardware tools to verify."
        ),
        recommended_tier="local",
        tool_scope=("droid", "camera", "avatar_perform", "hardware"),
        read_only=False,
        icon="bot",
    ),
    SpecialistAgent(
        agent_id="creative_producer",
        name="Creative Producer",
        role="Scripts, Storyboards & Media Studio",
        description="Crafts scripts, channel strategy, episode plans, and local media assets.",
        discipline=(
            "Deliver crisp, production-ready creative drafts grounded in the owner's voice, "
            "real research notes, and concrete shot/edit structure."
        ),
        recommended_tier="auto",
        tool_scope=("media", "youtube", "memory", "workspace"),
        read_only=False,
        icon="clapperboard",
    ),
)


# --- Standard chara_card_v2 / chara_card_v3 PNG & JSON parser/exporter ---



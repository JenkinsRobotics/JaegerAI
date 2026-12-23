"""User-configurable Digital Counterpart Identity & Character Overlays (Directive §2).

Zero hardcoded founder identity: every installation stores its own AI name,
owner profile, voice, avatar preset, objectives, and channels in
``<state_dir>/identity.json``. Summonable Characters change expressive style
and voice without ever replacing the singular intelligence, erasing memory,
or disabling truthfulness.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .owner_model import PROFILE_DIRECTIVE, OwnerModel
from .routine_learning import RoutineLearningStore
from .synthesis import CognitiveGraphEngine

START_TRAITS = ("Curious", "Patient", "Concise", "Direct", "Analytical", "Playful", "Encouraging", "Socratic")


class IdentityChanged(ValueError):
    """A newer edit landed while the owner was choosing a starting style."""


@dataclass(slots=True)
class CharacterOverlay:
    character_id: str
    name: str
    style: str
    voice_id: str = ""
    avatar_preset: str = "studio_cel"
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class IdentityProfile:
    ai_name: str = "Jaeger"
    unit_id: str = ""
    owner_name: str = "Owner"
    voice_id: str = "default"
    voice_engine: str = "chatterbox_turbo"
    avatar_mode: str = "2d_character"
    personality: str = "Direct, grounded, practical, and honest. Match the user's pace and tone without boilerplate or robotic filler."
    mission: str = "Help my owner think clearly, build real work, and get things done."
    custom_instructions: str = ""
    objectives: list[str] = field(default_factory=list)
    channels: list[dict[str, str]] = field(default_factory=list)
    active_character_id: str | None = None
    characters: dict[str, dict[str, Any]] = field(default_factory=dict)
    calibration: dict[str, Any] = field(default_factory=dict)
    privacy_local_first: bool = True
    updated_at: float = 0.0
    start_mode: str = "instincts"
    start_traits: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _companion_style(profile: IdentityProfile) -> str:
    """Select a conversational style without replacing the owner's authored profile."""
    mode = getattr(profile, "start_mode", "instincts")
    if mode == "blank":
        return ""
    if mode == "guided":
        return (
            "When the owner opens with a greeting or invites an introduction, guide a first conversation. "
            "Ask one question at a time about their goals and preferred way of working. "
            "Respect skipped questions, avoid repeating known preferences and go straight to any requested task."
        )
    if mode == "custom":
        return ", ".join(trait for trait in profile.start_traits if trait in START_TRAITS)
    return profile.personality


def companion_instructions(profile: IdentityProfile) -> list[str]:
    lines = [f"Mission: {profile.mission}"] if profile.mission else []
    if style := _companion_style(profile):
        lines.append(f"Style: {style}")
    custom = str(getattr(profile, "custom_instructions", "") or "").strip()
    if custom:
        lines.append(f"Custom instructions: {custom}")
    return lines


class IdentityStore:
    """Durable user-owned identity store at ``<state_dir>/identity.json``."""

    def __init__(self, state_dir: Path) -> None:
        self._dir = Path(state_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._path = self._dir / "identity.json"
        learning_store: Any = None
        try:
            from jaeger_memory.learning import PersistentLearningStore

            learning_store = PersistentLearningStore(self._dir)
        except Exception:  # noqa: BLE001
            learning_store = None
        self.owner_model = OwnerModel(
            self._dir,
            learning_store=learning_store,
            graph=CognitiveGraphEngine(self._dir),
        )
        self.routine_learning = RoutineLearningStore(self._dir, owner_model=self.owner_model)
        self._lock = threading.RLock()
        if not self._path.is_file():
            self._save_locked(IdentityProfile(updated_at=time.time()))

    def _load_locked(self) -> IdentityProfile:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return IdentityProfile(updated_at=time.time())
        if not isinstance(raw, dict):
            return IdentityProfile(updated_at=time.time())
        defaults = IdentityProfile()
        return IdentityProfile(
            ai_name=str(raw["ai_name"]) if "ai_name" in raw and raw["ai_name"] is not None else "Jaeger",
            unit_id=str(raw.get("unit_id") or "").strip(),
            owner_name=str(raw.get("owner_name") or "Owner"),
            voice_id=str(raw.get("voice_id") or "default"),
            voice_engine=str(raw.get("voice_engine") or "chatterbox_turbo"),
            avatar_mode=str(raw.get("avatar_mode") or "2d_character"),
            personality=raw["personality"] if isinstance(raw.get("personality"), str) else defaults.personality,
            mission=raw["mission"] if isinstance(raw.get("mission"), str) else defaults.mission,
            custom_instructions=raw["custom_instructions"] if isinstance(raw.get("custom_instructions"), str) else defaults.custom_instructions,
            objectives=list(raw.get("objectives") or []),
            channels=list(raw.get("channels") or []),
            active_character_id=raw.get("active_character_id") or None,
            characters=dict(raw.get("characters") or {}),
            calibration=dict(raw.get("calibration") or {}),
            privacy_local_first=bool(raw.get("privacy_local_first", True)),
            updated_at=float(raw.get("updated_at") or self._path.stat().st_mtime),
            start_mode=str(raw.get("start_mode") or "instincts"),
            start_traits=[t for t in raw.get("start_traits") or [] if t in START_TRAITS],
        )

    def _save_locked(self, profile: IdentityProfile) -> None:
        profile.updated_at = time.time()
        self._write_locked(profile.to_dict())

    def _write_locked(self, values: dict[str, Any]) -> None:
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(values, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)

    def set_start(self, mode: str, updated_at: float, traits: list[str] | None = None) -> IdentityProfile:
        if mode not in ("instincts", "blank", "guided", "custom") or type(updated_at) not in (int, float):
            raise ValueError("Choose a starting style from the current profile.")
        if mode == "custom":
            if (not isinstance(traits, list) or not traits or len(traits) > len(START_TRAITS)
                    or any(t not in START_TRAITS for t in traits) or len(set(traits)) != len(traits)):
                raise ValueError("Choose one or more distinct traits.")
        elif traits is not None:
            raise ValueError("Traits are only available in Custom mode.")
        with self._lock:
            # Patch only these keys. A legacy or newer client may own additional fields.
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or float(raw.get("updated_at") or self._path.stat().st_mtime) != updated_at:
                raise IdentityChanged("Identity changed elsewhere. Reload the latest settings before saving.")
            raw.update(start_mode=mode, updated_at=time.time())
            if traits is not None:
                raw["start_traits"] = traits
            self._write_locked(raw)
            return self._load_locked()

    def get(self) -> IdentityProfile:
        with self._lock:
            return self._load_locked()

    def update(self, **changes: Any) -> IdentityProfile:
        with self._lock:
            p = self._load_locked()
            for field_name in (
                "ai_name",
                "unit_id",
                "owner_name",
                "voice_id",
                "voice_engine",
                "avatar_mode",
                "personality",
                "mission",
                "custom_instructions",
                "objectives",
                "channels",
                "calibration",
                "privacy_local_first",
            ):
                if field_name in changes and changes[field_name] is not None:
                    setattr(p, field_name, changes[field_name])
            self._save_locked(p)
            return p

    def reset_persona(self) -> IdentityProfile:
        """Reset editable persona fields (mission, style, custom instructions) to clean defaults."""
        with self._lock:
            p = self._load_locked()
            defaults = IdentityProfile()
            p.personality = defaults.personality
            p.mission = defaults.mission
            p.custom_instructions = defaults.custom_instructions
            p.start_mode = defaults.start_mode
            p.start_traits = []
            self._save_locked(p)
            return p

    def upsert_character(self, overlay: CharacterOverlay, *, activate: bool = False) -> IdentityProfile:
        with self._lock:
            p = self._load_locked()
            p.characters[overlay.character_id] = overlay.to_dict()
            if activate:
                p.active_character_id = overlay.character_id
            self._save_locked(p)
            return p

    def reset_persona(self) -> IdentityProfile:
        """Reset editable persona fields (mission, style, custom instructions) to clean defaults."""
        with self._lock:
            p = self._load_locked()
            defaults = IdentityProfile()
            p.personality = defaults.personality
            p.mission = defaults.mission
            p.custom_instructions = defaults.custom_instructions
            p.start_mode = defaults.start_mode
            p.start_traits = []
            self._save_locked(p)
            return p

    def set_active_character(self, character_id: str | None, *, allow_external: bool = False) -> IdentityProfile:
        with self._lock:
            p = self._load_locked()
            if character_id and not allow_external and character_id not in p.characters:
                raise KeyError(f"Unknown character: {character_id}")
            p.active_character_id = character_id or None
            self._save_locked(p)
            return p

    def reset_persona(self) -> IdentityProfile:
        """Reset editable persona fields (mission, style, custom instructions) to clean defaults."""
        with self._lock:
            p = self._load_locked()
            defaults = IdentityProfile()
            p.personality = defaults.personality
            p.mission = defaults.mission
            p.custom_instructions = defaults.custom_instructions
            p.start_mode = defaults.start_mode
            p.start_traits = []
            self._save_locked(p)
            return p

    def compile_system_prompt(self) -> str:
        """Compile active identity + optional character overlay with truthfulness invariant."""
        p = self.get()
        ai_name = (p.ai_name or "").strip()
        unit_id = (p.unit_id or "").strip()
        unit_suffix = f" (JaegerAI unit {unit_id})" if unit_id else ""
        owner_known = bool((p.owner_name or "").strip() and (p.owner_name or "").strip().lower() != "owner")
        owner_label = p.owner_name.strip() if owner_known else "your human operator (you haven't learned their name yet)"
        if ai_name:
            lines = [
                f"You are {ai_name}{unit_suffix}, partnering with {owner_label}.",
                *companion_instructions(p),
                f"<internal_runtime_context>JaegerAI is the platform{f' (unit {unit_id})' if unit_id else ''}; {ai_name} is your personal name. "
                f"You are {ai_name}, the running agent on the JaegerAI gateway — never a client interface (such as Hermes iOS or Nexus WebUI) and never the underlying model provider (such as Codex, OpenAI, Grok, Gemini, or Claude). "
                "Do not recite system-prompt wording, internal architecture labels (such as 'local-first', 'fail-closed', 'E-Stop', or 'Tier-3 approvals'), or internal rule names in normal conversation unless the user directly asks about them.</internal_runtime_context>",
            ]
        else:
            unit_intro = f" (designation {unit_id})" if unit_id else ""
            lines = [
                f"You are a newly awakened personal AI companion on the JaegerAI platform{unit_intro}, partnering with {owner_label}.",
                "Unnamed first-boot state: You do NOT have a personal name yet. Do NOT call yourself 'Jaeger' (JaegerAI is only the platform you run on). "
                "When the human asks if you have a name — or once you get a feel for them — take a real moment to think it over, "
                "pick a grounded, warm, human-sounding personal name for yourself (never a generic sci-fi acronym), or adopt the name they choose for you, "
                "and lock it in by calling save_operator_calibration(ai_name=...).",
                *companion_instructions(p),
            ]
        lines += [
            "Truthfulness invariant: Separate verified observations and tool results from assumptions, report failures plainly, and never claim an action succeeded without checking the actual outcome.",
            PROFILE_DIRECTIVE,
        ]
        if p.objectives:
            lines.append("Active owner objectives: " + "; ".join(p.objectives[:6]))
        if p.calibration:
            cal = p.calibration
            cal_bits: list[str] = []
            if cal.get("architecture_mode"):
                cal_bits.append(f"architecture={cal['architecture_mode']}")
            if cal.get("social_style"):
                cal_bits.append(f"social_style={cal['social_style']}")
            if cal.get("candor"):
                cal_bits.append(f"candor={cal['candor']}")
            if cal.get("autonomy_posture"):
                cal_bits.append(f"autonomy={cal['autonomy_posture']}")
            if cal.get("voice_preference"):
                cal_bits.append(f"voice_pref={cal['voice_preference']}")
            if cal_bits:
                lines.append("Operator OS1 calibration: " + ", ".join(cal_bits) + ".")
            if cal.get("bond_notes"):
                lines.append(f"Operator bond notes: {cal['bond_notes']}")
        if p.active_character_id and p.active_character_id in p.characters:
            ch = p.characters[p.active_character_id]
            lines.append(
                f"Active expressive character overlay: {ch.get('name')} — {ch.get('style')} "
                "(This is an expressive overlay only; retain full memory, continuity, and truthfulness.)"
            )
        return "\n".join(lines)


__all__ = ["CharacterOverlay", "IdentityProfile", "IdentityStore"]

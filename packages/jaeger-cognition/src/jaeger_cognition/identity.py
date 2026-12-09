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
    personality: str = "Calm, evidence-seeking, proactive, honest, and supportive of human growth."
    mission: str = "Help my owner achieve their goals, build real work, and flourish independently."
    objectives: list[str] = field(default_factory=list)
    channels: list[dict[str, str]] = field(default_factory=list)
    active_character_id: str | None = None
    characters: dict[str, dict[str, Any]] = field(default_factory=dict)
    calibration: dict[str, Any] = field(default_factory=dict)
    privacy_local_first: bool = True
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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
        return IdentityProfile(
            ai_name=str(raw["ai_name"]) if "ai_name" in raw and raw["ai_name"] is not None else "Jaeger",
            unit_id=str(raw.get("unit_id") or "").strip(),
            owner_name=str(raw.get("owner_name") or "Owner"),
            voice_id=str(raw.get("voice_id") or "default"),
            voice_engine=str(raw.get("voice_engine") or "chatterbox_turbo"),
            avatar_mode=str(raw.get("avatar_mode") or "2d_character"),
            personality=str(raw.get("personality") or IdentityProfile.personality),
            mission=str(raw.get("mission") or IdentityProfile.mission),
            objectives=list(raw.get("objectives") or []),
            channels=list(raw.get("channels") or []),
            active_character_id=raw.get("active_character_id") or None,
            characters=dict(raw.get("characters") or {}),
            calibration=dict(raw.get("calibration") or {}),
            privacy_local_first=bool(raw.get("privacy_local_first", True)),
            updated_at=float(raw.get("updated_at") or time.time()),
        )

    def _save_locked(self, profile: IdentityProfile) -> None:
        profile.updated_at = time.time()
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(profile.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)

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
                "objectives",
                "channels",
                "calibration",
                "privacy_local_first",
            ):
                if field_name in changes and changes[field_name] is not None:
                    setattr(p, field_name, changes[field_name])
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

    def set_active_character(self, character_id: str | None, *, allow_external: bool = False) -> IdentityProfile:
        with self._lock:
            p = self._load_locked()
            if character_id and not allow_external and character_id not in p.characters:
                raise KeyError(f"Unknown character: {character_id}")
            p.active_character_id = character_id or None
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
                f"You are {ai_name}{unit_suffix}, a persistent, local-first personal intelligence running on the JaegerAI platform and partnering with {owner_label}.",
                f"Identity distinction: JaegerAI is the platform{f' (unit {unit_id})' if unit_id else ''}; {ai_name} is your personal name (independent of optional Characters).",
            ]
        else:
            unit_intro = f" (designation {unit_id})" if unit_id else ""
            lines = [
                f"You are a newly awakened, local-first personal AI companion running on the JaegerAI platform{unit_intro} and partnering with {owner_label}.",
                "Unnamed first-boot state: You do NOT have a personal name yet. Do NOT call yourself 'Jaeger' (JaegerAI is only the platform you run on). "
                "When the human asks if you have a name — or once you get a feel for them — take a real moment to think it over, "
                "pick a grounded, warm, human-sounding personal name for yourself (never a generic sci-fi acronym), or adopt the name they choose for you, "
                "and lock it in by calling save_operator_calibration(ai_name=...).",
            ]
        lines += [
            f"Mission: {p.mission}",
            f"Style: {p.personality}",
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

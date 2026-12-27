"""User-owned Character Cards (V2/V3 compatible), Specialist Agents, and 4-Layer Prompt Assembly.

Cleanly separates three concepts that were previously tangled together:
1. Core Companion / Droid (``IdentityProfile`` in ``identity.py``) — persistent brain, safety & memory.
2. Characters / Avatars (``CharacterCard``) — how the companion looks, sounds, moves, and speaks
   (2D flat face, 3D VRM pack, or physical droid; Companion Mode vs opt-in In-Character Mode;
   compatible with ``chara_card_v2`` and ``chara_card_v3`` PNG/JSON cards).
3. Specialist Agents (``SpecialistAgent``) — work roles with focused discipline, scoped tools, and
   model tier preferences (Systems Principal, Reliability Auditor, Research Strategist, etc.).
"""

from __future__ import annotations

import base64
import json
import os
import re
import struct
import threading
import time
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from .identity import IdentityProfile, companion_instructions

__all__ = [
    "AVATAR_EMOTIONS",
    "AVATAR_GESTURES",
    "AVATAR_MOVES",
    "BUILTIN_SPECIALIST_AGENTS",
    "CharacterCard",
    "CharacterStore",
    "SpecialistAgent",
    "compile_layered_system_prompt",
    "export_character_card_v3",
    "parse_character_card_json",
    "parse_character_card_png",
    "slugify_character_id",
]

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


def _extract_lorebook(book: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not isinstance(book, Mapping):
        return entries
    raw_entries = book.get("entries")
    if isinstance(raw_entries, Mapping):
        raw_iter = list(raw_entries.values())
    elif isinstance(raw_entries, list):
        raw_iter = raw_entries
    else:
        raw_iter = []
    for item in raw_iter:
        if not isinstance(item, Mapping):
            continue
        if item.get("enabled") is False:
            continue
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        keys = [str(k).strip() for k in (item.get("keys") or item.get("key") or []) if str(k).strip()]
        entries.append({"keys": keys, "content": content})
    return entries[:64]


def parse_character_card_json(raw: Mapping[str, Any] | str) -> CharacterCard:
    """Parse ``chara_card_v3``, ``chara_card_v2``, ``avatar/v1 character.json``, or native Jaeger JSON."""
    if isinstance(raw, str):
        parsed = json.loads(raw)
    else:
        parsed = dict(raw)
    if not isinstance(parsed, Mapping):
        raise ValueError("Character card JSON must be an object.")

    spec = str(parsed.get("spec") or "").strip().lower()
    if spec in ("chara_card_v3", "chara_card_v2") and isinstance(parsed.get("data"), Mapping):
        d = parsed["data"]
        name = str(d.get("name") or d.get("nickname") or "Imported Character").strip()
        desc = str(d.get("description") or "").strip()
        pers = str(d.get("personality") or "").strip()
        scenario = str(d.get("scenario") or "").strip()
        sys_prompt = str(d.get("system_prompt") or "").strip()
        backstory = "\n\n".join(part for part in (desc, f"Scenario: {scenario}" if scenario else "") if part)
        tags = [str(t).strip() for t in (d.get("tags") or []) if str(t).strip()]
        ext = d.get("extensions") if isinstance(d.get("extensions"), Mapping) else {}
        jaeger_ext = ext.get("jaeger") if isinstance(ext.get("jaeger"), Mapping) else {}
        return CharacterCard.from_dict({
            "character_id": jaeger_ext.get("character_id") or slugify_character_id(name),
            "name": name,
            "mode": jaeger_ext.get("mode") or "roleplay",
            "role": str(jaeger_ext.get("role") or ""),
            "personality": pers or sys_prompt,
            "style": str(jaeger_ext.get("style") or sys_prompt or ""),
            "mannerisms": jaeger_ext.get("mannerisms") or [],
            "backstory": backstory,
            "first_message": str(d.get("first_mes") or "").strip(),
            "lorebook": _extract_lorebook(d.get("character_book")),
            "share_owner_memory": bool(jaeger_ext.get("share_owner_memory", True)),
            "voice_id": str(jaeger_ext.get("voice_id") or "af_heart"),
            "avatar_kind": str(jaeger_ext.get("avatar_kind") or "flat"),
            "avatar_pack": str(jaeger_ext.get("avatar_pack") or ""),
            "tags": tags,
            "source": "imported_v3" if spec == "chara_card_v3" else "imported_v2",
        })

    # Jaeger Avatar pack character.json format
    if isinstance(parsed.get("identity"), Mapping):
        ident = parsed["identity"]
        lore = parsed.get("lore") if isinstance(parsed.get("lore"), Mapping) else {}
        prompt_cfg = parsed.get("prompt") if isinstance(parsed.get("prompt"), Mapping) else {}
        name = str(parsed.get("name") or "Character").strip()
        return CharacterCard.from_dict({
            "character_id": slugify_character_id(str(parsed.get("id") or name)),
            "name": name,
            "mode": "roleplay",
            "role": str(ident.get("role") or ""),
            "personality": str(prompt_cfg.get("custom_instructions") or ""),
            "style": str(ident.get("voice_tone") or ""),
            "mannerisms": list(lore.get("mannerisms") or []),
            "backstory": str(lore.get("background") or lore.get("backstory") or ""),
            "voice_id": str(ident.get("voice_id") or "af_heart"),
            "avatar_kind": "vrm",
            "source": "vrm_pack",
        })

    return CharacterCard.from_dict(parsed)


def parse_character_card_png(png_bytes: bytes) -> CharacterCard:
    """Extract a ``ccv3`` or ``chara`` metadata chunk from a Character Card PNG (stdlib only)."""
    if not png_bytes.startswith(_PNG_SIG):
        raise ValueError("Uploaded file is not a valid PNG image.")

    pos = len(_PNG_SIG)
    total = len(png_bytes)
    found: dict[str, str] = {}
    while pos + 12 <= total:
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        ctype = png_bytes[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        if data_end + 4 > total:
            break
        data = png_bytes[data_start:data_end]
        pos = data_end + 4
        if ctype == b"tEXt" and b"\x00" in data:
            key_b, val_b = data.split(b"\x00", 1)
            key = key_b.decode("latin1", errors="ignore").strip().lower()
            if key in ("ccv3", "chara"):
                found[key] = val_b.decode("ascii", errors="ignore").strip()
        elif ctype == b"zTXt" and b"\x00" in data:
            key_b, rest = data.split(b"\x00", 1)
            key = key_b.decode("latin1", errors="ignore").strip().lower()
            if key in ("ccv3", "chara") and len(rest) > 1 and rest[0] == 0:
                try:
                    found[key] = zlib.decompress(rest[1:]).decode("utf-8", errors="replace").strip()
                except zlib.error:
                    pass
        elif ctype == b"iTXt" and b"\x00" in data:
            key_b, rest = data.split(b"\x00", 1)
            key = key_b.decode("latin1", errors="ignore").strip().lower()
            if key in ("ccv3", "chara") and len(rest) >= 2:
                comp_flag = rest[0]
                tail = rest[2:]
                parts = tail.split(b"\x00", 2)
                if len(parts) == 3:
                    text_b = parts[2]
                    if comp_flag == 1:
                        try:
                            text_b = zlib.decompress(text_b)
                        except zlib.error:
                            continue
                    found[key] = text_b.decode("utf-8", errors="replace").strip()
        elif ctype == b"IEND":
            break

    raw_b64 = found.get("ccv3") or found.get("chara")
    if not raw_b64:
        raise ValueError("PNG does not contain a Character Card V2 ('chara') or V3 ('ccv3') metadata chunk.")
    try:
        decoded = base64.b64decode(raw_b64).decode("utf-8")
    except Exception as exc:
        raise ValueError(f"Could not decode Character Card payload from PNG: {exc}") from exc
    return parse_character_card_json(decoded)


def export_character_card_v3(card: CharacterCard) -> dict[str, Any]:
    """Export a ``CharacterCard`` as a portable, standard ``chara_card_v3`` JSON document."""
    return {
        "spec": "chara_card_v3",
        "spec_version": "3.0",
        "data": {
            "name": card.name,
            "description": card.backstory or card.role or card.personality,
            "personality": card.personality,
            "scenario": card.role,
            "first_mes": card.first_message,
            "mes_example": "",
            "system_prompt": card.style,
            "tags": list(card.tags),
            "character_book": {
                "name": f"{card.name} Lorebook",
                "entries": [
                    {
                        "id": idx,
                        "keys": list(entry.get("keys") or []),
                        "content": str(entry.get("content") or ""),
                        "enabled": True,
                    }
                    for idx, entry in enumerate(card.lorebook)
                ],
            },
            "extensions": {
                "jaeger": {
                    "character_id": card.character_id,
                    "mode": card.mode,
                    "role": card.role,
                    "style": card.style,
                    "mannerisms": list(card.mannerisms),
                    "share_owner_memory": card.share_owner_memory,
                    "voice_id": card.voice_id,
                    "avatar_kind": card.avatar_kind,
                    "avatar_pack": card.avatar_pack,
                }
            },
        },
    }


# --- Durable Character Store at ~/.jaeger/characters/ ---


class CharacterStore:
    """User-owned portable Character Card library at ``<state_dir>/characters/``."""

    def __init__(
        self,
        state_dir: Path,
        *,
        pack_dirs: Sequence[Path] = (),
        asset_dirs: Sequence[Path] = (),
    ) -> None:
        self._state_dir = Path(state_dir).expanduser().resolve()
        self._dir = self._state_dir / "characters"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._pack_dirs = [Path(p).expanduser().resolve() for p in pack_dirs]
        self._asset_dirs = [Path(p).expanduser().resolve() for p in asset_dirs]
        self._lock = threading.RLock()

    @property
    def directory(self) -> Path:
        return self._dir

    @staticmethod
    def _resolve_pack_portrait(folder: Path, prof: Mapping[str, Any], rep: Mapping[str, Any], render: Mapping[str, Any]) -> str:
        folder_res = folder.resolve()
        root_rel = str(rep.get("root") or "").strip("/")
        candidates: list[str] = []
        if prof.get("card"):
            candidates.append(str(prof["card"]))
        asset = str(render.get("asset") or "").strip()
        if asset and Path(asset).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            candidates.append(f"{root_rel}/{asset}" if root_rel else asset)
        candidates.extend([
            "card.png",
            "card.webp",
            "card.jpg",
            f"{root_rel}/card.png" if root_rel else "",
            f"{root_rel}/assets/card-legacy.png" if root_rel else "",
            "sources/mochi/card.png",
            "sources/mochi/assets/card-legacy.png",
            "sources/jaeger_ai/card.png",
        ])
        for rel in candidates:
            if not rel:
                continue
            cand = (folder_res / rel.lstrip("/")).resolve()
            if cand.is_file() and folder_res in cand.parents:
                return f"/avatars/{folder.name}/{cand.relative_to(folder_res).as_posix()}"
        return ""

    def _discover_vrm_packs(self) -> dict[str, CharacterCard]:
        found: dict[str, CharacterCard] = {}
        try:
            import yaml  # type: ignore[import-untyped]
        except Exception:
            return found
        procedural_kin_ids = {"jp01_matrix", "jp01_neon", "jp01_ring", "jp01_tface", "momo"}
        for root in self._pack_dirs:
            if not root.is_dir():
                continue
            for folder in sorted(root.iterdir()):
                manifest = folder / "avatar.yaml"
                if not manifest.is_file():
                    continue
                try:
                    y = yaml.safe_load(manifest.read_text(encoding="utf-8"))
                    prof = (y.get("profiles") or {}).get(y.get("default_profile") or "default") or {}
                    rep = (y.get("representations") or {}).get(y.get("default_representation") or "") or {}
                    render = ((rep.get("presentation") or {}).get("render") or {}) if isinstance(rep, Mapping) else {}
                    ch = prof.get("character") or {}
                    ident = ch.get("identity") or {}
                    lore = ch.get("lore") or {}
                    prompt_cfg = ch.get("prompt") or {}
                    cid = slugify_character_id(str(y.get("avatar") or folder.name))
                    if cid in found:
                        continue
                    adapter = str(render.get("adapter") or "nori-vrm").strip()
                    # Built-in default companion anchors (jaeger Pill-Bot / visor_2d) stay managed via identity,
                    # not duplicated as roleplay character cards.
                    if cid in ("jaeger", "visor_2d"):
                        continue
                    model_url = ""
                    if render.get("asset") and adapter == "nori-vrm":
                        rel_root = str(rep.get("root") or "").strip("/")
                        asset = str(render.get("asset") or "").strip("/")
                        model_url = f"/avatars/{folder.name}/{rel_root}/{asset}" if rel_root else f"/avatars/{folder.name}/{asset}"
                    if adapter == "nori-vrm":
                        avatar_kind = "vrm"
                        tags = ["Avatar Pack", "3D VRM"]
                    elif adapter in ("pillbot-3d", "visor-2d", "screen-face", "math", "nori-led") or (
                        adapter == "kin-momo" and cid in procedural_kin_ids
                    ):
                        avatar_kind = "flat"
                        tags = ["Avatar Pack", "Core & Procedural"]
                    elif adapter == "video":
                        avatar_kind = "video"
                        tags = ["Avatar Pack", "Video & Living"]
                    else:
                        avatar_kind = "image"
                        tags = ["Avatar Pack", "Video & Living"]
                    portrait_url = self._resolve_pack_portrait(folder, prof, rep, render)
                    found[cid] = CharacterCard.from_dict({
                        "character_id": cid,
                        "name": str(y.get("name") or ch.get("name") or folder.name),
                        "mode": "roleplay",
                        "role": str(ident.get("role") or ""),
                        "personality": str(prompt_cfg.get("custom_instructions") or ""),
                        "style": str(ident.get("voice_tone") or ""),
                        "mannerisms": list(lore.get("mannerisms") or []),
                        "backstory": str(lore.get("background") or lore.get("backstory") or ""),
                        "voice_id": str(ident.get("voice_id") or "af_heart"),
                        "avatar_kind": avatar_kind,
                        "avatar_pack": folder.name,
                        "model_url": model_url,
                        "portrait": portrait_url,
                        "tags": tags,
                        "share_owner_memory": True,
                        "source": "avatar_pack",
                    })
                except Exception:
                    continue
        return found

    def list_cards(self) -> list[CharacterCard]:
        with self._lock:
            merged: dict[str, CharacterCard] = self._discover_vrm_packs()
            for p in sorted(self._dir.glob("*.json")):
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(raw, Mapping):
                        card = CharacterCard.from_dict(raw)
                        # Preserve VRM pack avatar link if user customized a VRM pack card
                        base = merged.get(card.character_id)
                        if base:
                            if not card.avatar_pack and base.avatar_pack:
                                card.avatar_pack = base.avatar_pack
                            if not card.model_url and base.model_url:
                                card.model_url = base.model_url
                                if card.avatar_kind == "flat":
                                    card.avatar_kind = base.avatar_kind
                            if not card.portrait and base.portrait:
                                card.portrait = base.portrait
                        # Auto-detect uploaded VRM / portrait assets in ~/.jaeger/avatars/<cid>/
                        user_avatar_dir = self._state_dir / "avatars" / card.character_id
                        if user_avatar_dir.is_dir():
                            if not card.model_url:
                                for cand in sorted(user_avatar_dir.iterdir()):
                                    if cand.is_file() and cand.suffix.lower() in (".vrm", ".glb"):
                                        card.model_url = f"/avatars/{card.character_id}/{cand.name}"
                                        break
                            if not card.portrait:
                                for ext in (".png", ".jpg", ".jpeg", ".webp"):
                                    pcand = user_avatar_dir / f"portrait{ext}"
                                    if pcand.is_file():
                                        card.portrait = f"/avatars/{card.character_id}/{pcand.name}"
                                        break
                        merged[card.character_id] = card
                except (OSError, ValueError):
                    continue
            return sorted(merged.values(), key=lambda c: (0 if c.avatar_kind == "vrm" else 1, c.name.lower()))

    def promote_to_avatar_pack(
        self,
        character_id: str,
        *,
        packs_dir: Path | None = None,
    ) -> dict[str, Any]:
        """Promote a Character Card into a self-contained canonical ``avatar/v1`` Avatar Pack.

        Writes ``<packs_dir>/<character_id>/avatar.yaml`` (defaulting to
        ``<state_dir>/avatars/packs/<character_id>/``), copies any uploaded VRM or
        portrait asset into the pack folder so it is portable across JaegerAI,
        JaegerAvatar, and jaeger-module-omni, and links the character to that pack.
        """
        import shutil as _shutil

        card = self.get(character_id)
        if card is None:
            raise KeyError(f"Character not found: {character_id}")
        cid = slugify_character_id(card.character_id)
        target_root = (
            Path(packs_dir).expanduser().resolve()
            if packs_dir is not None
            else (self._state_dir / "avatars" / "packs").resolve()
        )
        pack_dir = (target_root / cid).resolve()
        if target_root not in pack_dir.parents:
            raise ValueError(f"Invalid avatar pack id: {cid!r}")
        pack_dir.mkdir(parents=True, exist_ok=True)

        # Copy local VRM / portrait assets if present under ~/.jaeger/avatars/<cid>/
        src_avatar_dir = self._state_dir / "avatars" / cid
        vrm_rel_asset = ""
        card_rel_img = ""
        if src_avatar_dir.is_dir():
            for cand in sorted(src_avatar_dir.iterdir()):
                if not cand.is_file():
                    continue
                ext = cand.suffix.lower()
                if ext in (".vrm", ".glb") and not vrm_rel_asset:
                    rig_dir = pack_dir / "sources" / "local"
                    rig_dir.mkdir(parents=True, exist_ok=True)
                    dst = rig_dir / f"model{ext}"
                    _shutil.copy2(cand, dst)
                    vrm_rel_asset = f"model{ext}"
                elif ext in (".png", ".jpg", ".jpeg", ".webp", ".gif") and not card_rel_img:
                    dst = pack_dir / f"card{ext}"
                    _shutil.copy2(cand, dst)
                    card_rel_img = dst.name

        # Fallback: resolve card.portrait (e.g. /assets/characters/foo.png or /avatars/foo/card.png)
        if not card_rel_img and card.portrait:
            rel_p = card.portrait.strip().lstrip("/")
            portrait_src: Path | None = None
            if rel_p.startswith("avatars/"):
                sub = rel_p[len("avatars/"):]
                for root in self._pack_dirs:
                    cand = (root / sub).resolve()
                    if cand.is_file() and root in cand.parents:
                        portrait_src = cand
                        break
            else:
                for asset_root in self._asset_dirs:
                    cand = (asset_root / rel_p).resolve()
                    if cand.is_file() and asset_root in cand.parents:
                        portrait_src = cand
                        break
            if portrait_src is not None and portrait_src.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                dst = pack_dir / f"card{portrait_src.suffix.lower()}"
                if portrait_src.resolve() != dst.resolve():
                    _shutil.copy2(portrait_src, dst)
                card_rel_img = dst.name

        # Fallback: preserve existing card/model inside pack_dir if re-promoting
        if not vrm_rel_asset:
            for ext in (".vrm", ".glb"):
                existing_rig = pack_dir / "sources" / "local" / f"model{ext}"
                if existing_rig.is_file():
                    vrm_rel_asset = f"model{ext}"
                    break
        if not card_rel_img:
            for ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                existing_card = pack_dir / f"card{ext}"
                if existing_card.is_file():
                    card_rel_img = existing_card.name
                    break

        if vrm_rel_asset:
            adapter = "nori-vrm"
            rep_entry: dict[str, Any] = {
                "format": "avatar/rig-v1",
                "root": "sources/local",
                "presentation": {
                    "kind": "rig",
                    "render": {"adapter": "nori-vrm", "preset": cid, "asset": vrm_rel_asset},
                },
            }
            new_kind = "vrm"
            new_model_url = f"/avatars/{cid}/sources/local/{vrm_rel_asset}"
        elif card_rel_img:
            adapter = "card-2d"
            rep_entry = {
                "format": "avatar/card-v1",
                "presentation": {
                    "kind": "portrait",
                    "render": {"adapter": "card-2d", "asset": card_rel_img},
                },
            }
            new_kind = "image"
            new_model_url = ""
        else:
            adapter = "pillbot-3d"
            rep_entry = {
                "format": "avatar/screen-face-v1",
                "presentation": {
                    "kind": "flat",
                    "render": {
                        "adapter": "pillbot-3d",
                        "renderer": "pillbot",
                        "style": {
                            "renderer": "pillbot",
                            "shell_mode": "auto",
                            "eye": "pill",
                            "mouth": "wave",
                            "tint": [95, 224, 208],
                            "tint_mix": 0.6,
                            "accent": [129, 140, 248],
                        },
                    },
                },
            }
            new_kind = "flat"
            new_model_url = ""

        manifest_data: dict[str, Any] = {
            "schema": "avatar/v1",
            "avatar": cid,
            "name": card.name,
            "version": "1.0.0",
            "description": (card.role or card.personality or f"{card.name} avatar pack")[:240],
            "default_profile": "default",
            "default_representation": "default",
            "profiles": {
                "default": {
                    **({"card": card_rel_img} if card_rel_img else {}),
                    "character": {
                        "name": card.name,
                        "description": (card.role or card.personality)[:240],
                        "identity": {
                            "role": card.role,
                            "voice_tone": card.style,
                            "voice_id": card.voice_id or "af_heart",
                        },
                        "prompt": {
                            "custom_instructions": card.personality or f"You are {card.name}.",
                        },
                        "lore": {
                            "mannerisms": list(card.mannerisms),
                            "backstory": card.backstory,
                        },
                        "license": "User-owned",
                    },
                },
            },
            "representations": {"default": rep_entry},
        }
        try:
            import yaml  # type: ignore[import-untyped]
            manifest_text = yaml.safe_dump(manifest_data, sort_keys=False, allow_unicode=True)
        except ImportError:
            manifest_text = json.dumps(manifest_data, indent=2, ensure_ascii=False) + "\n"
        manifest_path = pack_dir / "avatar.yaml"
        tmp = pack_dir / ".avatar.yaml.tmp"
        tmp.write_text(manifest_text, encoding="utf-8")
        os.replace(tmp, manifest_path)

        # Link the character card to its newly promoted avatar/v1 pack
        card.avatar_pack = cid
        card.avatar_kind = new_kind
        if new_model_url:
            card.model_url = new_model_url
        if card_rel_img:
            card.portrait = f"/avatars/{cid}/{card_rel_img}"
        if "Avatar Pack" not in card.tags:
            card.tags = [*card.tags, "Avatar Pack"]
        saved = self.upsert(card)
        return {
            "ok": True,
            "avatar_id": cid,
            "adapter": adapter,
            "pack_dir": str(pack_dir),
            "manifest_path": str(manifest_path),
            "character": saved.to_dict(),
        }

    def get(self, character_id: str) -> CharacterCard | None:
        cid = slugify_character_id(character_id)
        for card in self.list_cards():
            if card.character_id == cid:
                return card
        return None

    def upsert(self, card: CharacterCard) -> CharacterCard:
        with self._lock:
            now = time.time()
            card.character_id = slugify_character_id(card.character_id or card.name)
            if not card.created_at:
                card.created_at = now
            card.updated_at = now
            dest = self._dir / f"{card.character_id}.json"
            tmp = dest.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(card.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, dest)
            return card

    def delete(self, character_id: str) -> bool:
        with self._lock:
            cid = slugify_character_id(character_id)
            dest = self._dir / f"{cid}.json"
            if dest.is_file():
                dest.unlink()
                return True
            return False

    def add_memory_note(self, character_id: str, note: str) -> CharacterCard | None:
        clean = (note or "").strip()
        if not clean:
            return None
        with self._lock:
            card = self.get(character_id)
            if card is None:
                return None
            if clean not in card.memory_notes:
                card.memory_notes.append(clean)
                card.memory_notes = card.memory_notes[-40:]
                return self.upsert(card)
            return card


# --- 4-Layer System Prompt Assembly (Zero Identity Conflict, Zero Drift) ---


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

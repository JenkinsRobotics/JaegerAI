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

import logging
logger = logging.getLogger(__name__)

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

from .characters_models import (
    AVATAR_EMOTIONS,
    AVATAR_GESTURES,
    AVATAR_MOVES,
    BUILTIN_SPECIALIST_AGENTS,
    CharacterCard,
    SpecialistAgent,
    _PNG_SIG,
    slugify_character_id,
)
from .characters_prompt import (
    _matched_lore_entries,
    compile_layered_system_prompt,
)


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
                except zlib.error as exc:
                    logger.debug("parse_character_card_png: suppressed %s: %s", type(exc).__name__, exc)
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
                        except zlib.error as exc:
                            logger.debug("parse_character_card_png: suppressed %s: %s", type(exc).__name__, exc)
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
        except Exception as exc:
            logger.debug("_discover_vrm_packs: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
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
                except Exception as exc:
                    logger.debug("_discover_vrm_packs: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
                    continue
        return found

    def resolve_avatar_file(self, relative: str) -> tuple[Path, str] | None:
        """Resolve only assets explicitly advertised by a local character card."""
        parts = relative.split("/")
        if len(parts) < 2 or any(not part or part in {".", ".."} or "\\" in part for part in parts):
            return None
        types = {".vrm": "model/gltf-binary", ".glb": "model/gltf-binary", ".png": "image/png",
                 ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
        mime = types.get(Path(relative).suffix.lower())
        if not mime or not any("/avatars/" + relative in (card.model_url, card.portrait)
                               for card in self.list_cards()):
            return None
        for root in [*self._pack_dirs, self._state_dir / "avatars"]:
            try:
                candidate = root.joinpath(*parts)
                resolved = candidate.resolve(strict=True)
                if resolved == candidate and resolved.is_file() and resolved.is_relative_to(root):
                    return resolved, mime
            except (OSError, RuntimeError, ValueError):
                logger.debug("Avatar candidate unavailable", exc_info=True)
        return None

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
                except (OSError, ValueError) as exc:
                    logger.debug("list_cards: suppressed %s: %s", type(exc).__name__, exc)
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



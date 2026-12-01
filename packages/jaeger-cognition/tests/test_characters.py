"""Tests for jaeger_cognition.characters (V2/V3 cards, PNG import, 4-layer prompt, agents)."""

from __future__ import annotations

import base64
import json
import struct
import zlib

import pytest

from jaeger_cognition import (
    BUILTIN_SPECIALIST_AGENTS,
    CharacterCard,
    CharacterStore,
    IdentityProfile,
    compile_layered_system_prompt,
    export_character_card_v3,
    parse_character_card_json,
    parse_character_card_png,
)


def _make_png_with_chunk(chunk_key: str, payload_obj: dict) -> bytes:
    """Build a minimal valid 1x1 PNG containing a Character Card tEXt metadata chunk."""
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    b64 = base64.b64encode(json.dumps(payload_obj).encode("utf-8"))
    text = chunk_key.encode("ascii") + b"\x00" + b64
    return sig + chunk(b"IHDR", ihdr) + chunk(b"tEXt", text) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def test_v2_v3_json_and_png_import_export_roundtrip() -> None:
    card = CharacterCard(
        character_id="nova_pilot",
        name="Nova",
        mode="roleplay",
        role="Orbital navigation co-pilot",
        personality="Crisp, optimistic, and calm under pressure.",
        style="Warm and concise",
        mannerisms=["Checks telemetry twice", "Celebrates clean launches"],
        backstory="Trained on deep-space telemetry archives.",
        lorebook=[{"keys": ["docking", "orbit"], "content": "Always verify docking clamps before depressurizing."}],
        share_owner_memory=False,
        voice_id="af_heart",
        avatar_kind="vrm",
        tags=["Space", "Co-Pilot"],
    )
    exported = export_character_card_v3(card)
    assert exported["spec"] == "chara_card_v3"
    assert exported["data"]["name"] == "Nova"

    reparsed = parse_character_card_json(exported)
    assert reparsed.character_id == "nova_pilot"
    assert reparsed.mode == "roleplay"
    assert reparsed.share_owner_memory is False
    assert reparsed.avatar_kind == "vrm"
    assert len(reparsed.lorebook) == 1

    # PNG with ccv3 tEXt chunk
    png_bytes = _make_png_with_chunk("ccv3", exported)
    from_png = parse_character_card_png(png_bytes)
    assert from_png.name == "Nova"
    assert from_png.source == "imported_v3"
    assert from_png.lorebook[0]["keys"] == ["docking", "orbit"]

    # Legacy V2 PNG with chara chunk
    v2_payload = {
        "spec": "chara_card_v2",
        "data": {
            "name": "Mochi Bot",
            "description": "Tiny desk companion robot.",
            "personality": "Curious and helpful.",
            "first_mes": "Hi! Ready to build something?",
        },
    }
    from_v2 = parse_character_card_png(_make_png_with_chunk("chara", v2_payload))
    assert from_v2.character_id == "mochi_bot"
    assert from_v2.source == "imported_v2"


def test_four_layer_prompt_prevents_identity_war_and_adds_embodiment() -> None:
    ident = IdentityProfile(ai_name="Jaeger", owner_name="Alex")
    vita = CharacterCard(
        character_id="vita",
        name="Vita",
        mode="roleplay",
        role="Energetic cyber singer",
        personality="Bright, warm, playful.",
        mannerisms=["Flicks her cat ears when excited"],
        lorebook=[{"keys": ["concert", "stage"], "content": "Vita's dream venue is the Neon Dome."}],
        avatar_kind="vrm",
    )
    auditor = next(a for a in BUILTIN_SPECIALIST_AGENTS if a.agent_id == "reliability_auditor")

    prompt = compile_layered_system_prompt(
        ident,
        character=vita,
        agent=auditor,
        prompt_text="Raise your hands for the concert!",
    )
    assert "speaking in character as Vita" in prompt
    assert "Do NOT refuse the Vita persona" in prompt
    assert "Neon Dome" in prompt
    assert "Safety & Reality Kernel (immutable)" in prompt
    assert "Reliability Auditor" in prompt
    assert "avatar_perform" in prompt
    assert "raise_hands" in prompt


def test_character_store_persistence_and_memory_notes(tmp_path) -> None:
    store = CharacterStore(tmp_path)
    saved = store.upsert(CharacterCard(character_id="orion", name="Orion", mode="companion"))
    assert store.get("orion") is not None
    assert saved.name == "Orion"

    updated = store.add_memory_note("orion", "Owner prefers concise checklists.")
    assert updated is not None
    assert "Owner prefers concise checklists." in updated.memory_notes

    assert store.delete("orion") is True
    assert store.get("orion") is None


def test_promote_to_avatar_pack_resolves_asset_portrait_and_unifies_adapters(tmp_path) -> None:
    public_dir = tmp_path / "public"
    chars_dir = public_dir / "assets" / "characters"
    chars_dir.mkdir(parents=True)
    png_bytes = _make_png_with_chunk("chara", {"spec": "chara_card_v2", "data": {"name": "Mirror"}})
    (chars_dir / "mirror.png").write_bytes(png_bytes)

    packs_root = tmp_path / "state" / "avatars" / "packs"
    store = CharacterStore(tmp_path / "state", pack_dirs=[packs_root], asset_dirs=[public_dir])
    store.upsert(
        CharacterCard(
            character_id="mirror-gate",
            name="Mirror",
            mode="roleplay",
            role="Keeper of the Gate",
            personality="Calm, wry, exact.",
            voice_id="bm_george",
            avatar_kind="image",
            portrait="/assets/characters/mirror.png",
        )
    )
    res = store.promote_to_avatar_pack("mirror-gate")
    assert res["ok"] is True
    assert res["adapter"] == "card-2d"
    assert (packs_root / "mirror-gate" / "card.png").is_file()
    assert (packs_root / "mirror-gate" / "avatar.yaml").is_file()
    reloaded = store.get("mirror-gate")
    assert reloaded is not None
    assert reloaded.avatar_pack == "mirror-gate"
    assert reloaded.avatar_kind == "image"
    assert reloaded.portrait == "/avatars/mirror-gate/card.png"

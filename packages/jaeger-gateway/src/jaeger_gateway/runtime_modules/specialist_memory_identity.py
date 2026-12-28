"""Canonical specialist identity for per-specialist memory (F-020).

Workers may run under a legacy roster id ('coder') or callsign ('rivet') while the
owner API addresses the same specialist by its canonical id ('systems_principal').
All memory reads/writes go through canonical_specialist_id, and reads also include
notes stored earlier under any alias so nothing written before this change is lost.
"""

from __future__ import annotations

from typing import Any

from jaeger_memory import SpecialistMemoryNote, normalize_specialist_id

from ..agent_registry import CANONICAL_CALLSIGN_ALIASES, LEGACY_ROLE_ALIASES, resolve_role_or_agent_id


def canonical_specialist_id(raw: str) -> str:
    """Return the canonical specialist id for a roster id, legacy role, or callsign."""
    slug = normalize_specialist_id(raw)
    resolved = resolve_role_or_agent_id(slug) or slug
    return normalize_specialist_id(resolved)


def specialist_id_aliases(raw: str) -> tuple[str, ...]:
    """Canonical id first, then every legacy role / callsign that maps onto it."""
    canonical = canonical_specialist_id(raw)
    aliases = [canonical]
    for table in (LEGACY_ROLE_ALIASES, CANONICAL_CALLSIGN_ALIASES):
        for alias, target in table.items():
            if target == canonical and alias not in aliases:
                aliases.append(alias)
    return tuple(aliases)


def recall_specialist_notes(
    store: Any,
    raw_id: str,
    *,
    query: str = "",
    category: str = "",
    limit: int = 20,
) -> list[SpecialistMemoryNote]:
    """Recall notes for a specialist across its canonical id and aliases, newest first."""
    lim = max(1, min(int(limit), 200))
    merged: dict[str, SpecialistMemoryNote] = {}
    for sid in specialist_id_aliases(raw_id):
        for note in store.recall(sid, query=query, category=category, limit=lim):
            merged.setdefault(note.note_id, note)
    notes = sorted(merged.values(), key=lambda n: n.updated_at, reverse=True)
    return notes[:lim]


def delete_specialist_note(store: Any, raw_id: str, note_id_or_key: str) -> bool:
    """Delete a note from the canonical namespace or any alias namespace."""
    deleted = False
    for sid in specialist_id_aliases(raw_id):
        if store.delete(sid, note_id_or_key):
            deleted = True
    return deleted


def render_specialist_memory_block(store: Any, raw_id: str, *, limit: int = 12, max_chars: int = 2_400) -> str:
    """Bounded prompt block of a specialist's own notes (canonical id + aliases)."""
    notes = recall_specialist_notes(store, raw_id, limit=limit)
    if not notes:
        return ""
    canonical = canonical_specialist_id(raw_id)
    header = f"[Specialist Memory (@{canonical})]"
    lines = [header]
    used = len(header)
    for note in notes:
        prefix = f"- [{note.category}]"
        if note.key:
            prefix += f" {note.key}:"
        body = " ".join(note.content.split())[:280]
        line = f"{prefix} {body}"
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines) if len(lines) > 1 else ""


def owner_memory_overview(store: Any) -> list[dict[str, Any]]:
    """Owner visibility: note counts per canonical specialist across aliases."""
    grouped: dict[str, dict[str, Any]] = {}
    for item in store.list_specialists():
        canonical = canonical_specialist_id(str(item["specialist_id"]))
        entry = grouped.setdefault(
            canonical,
            {"specialist_id": canonical, "note_count": 0, "last_updated_at": 0.0, "stored_ids": []},
        )
        entry["note_count"] += int(item["note_count"])
        entry["last_updated_at"] = max(float(entry["last_updated_at"]), float(item["last_updated_at"]))
        entry["stored_ids"].append(str(item["specialist_id"]))
    return sorted(grouped.values(), key=lambda e: e["last_updated_at"], reverse=True)

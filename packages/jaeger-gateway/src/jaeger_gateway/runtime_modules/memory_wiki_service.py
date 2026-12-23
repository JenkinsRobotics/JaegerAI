"""Memory facts, MEMORY.md sync, and unified skill discovery/loading."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from jaeger_memory import export_memory_markdown, sync_memory_markdown
from jaeger_skills import WorkspaceSkillStore, scan_skill_cached
from jaeger_skills.workspace import SkillStoreError, legacy_auto_capture


def list_memory_facts(rt: Any, *, subject: str | None = None, query: str = "", limit: int = 50) -> dict[str, Any]:
    cap = max(1, min(int(limit or 50), 200))
    q = (query or "").strip().lower()
    with rt.memory._connect() as conn:  # noqa: SLF001
        if subject:
            rows = conn.execute(
                "SELECT subject, key, value, category, updated_at FROM facts WHERE subject = ? ORDER BY updated_at DESC LIMIT ?",
                (subject, cap * 2),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT subject, key, value, category, updated_at FROM facts ORDER BY updated_at DESC LIMIT ?",
                (cap * 2,),
            ).fetchall()
    facts = [
        {"subject": r[0], "key": r[1], "value": r[2], "category": r[3], "updated_at": r[4]}
        for r in rows
        if not q or q in str(r[1]).lower() or q in str(r[2]).lower() or q in str(r[3] or "").lower()
    ][:cap]
    return {"facts": facts, "count": len(facts)}


def memory_snapshot_block(rt: Any, *, max_chars: int = 1800) -> str:
    """Frozen, deterministically sorted snapshot of persisted SQLite memory (Hermes MEMORY.md pattern)."""
    try:
        data = list_memory_facts(rt, limit=40)
        facts = list(data.get("facts") or [])
    except Exception:  # noqa: BLE001
        return ""
    if not facts:
        return ""
    facts.sort(key=lambda f: (str(f.get("subject") or ""), str(f.get("key") or "")))
    lines = [
        "\n[Persisted Long-Term Memory (authoritative cross-session facts; update via `memory_remember` or remove via `memory_forget`):]"
    ]
    used = len(lines[0])
    for f in facts:
        subj = str(f.get("subject") or "user")
        key = str(f.get("key") or "")
        val = str(f.get("value") or "")
        cat = f" ({f['category']})" if f.get("category") else ""
        row = f"- [{subj}]{cat} {key}: {val}"
        if used + len(row) + 1 > max_chars:
            lines.append("- ...(additional facts available via `memory_list` / `memory_recall`)")
            break
        lines.append(row)
        used += len(row) + 1
    return "\n".join(lines)


def forget_memory_fact(rt: Any, *, key: str, subject: str = "user") -> dict[str, Any]:
    clean_key = (key or "").strip()
    if not clean_key:
        raise ValueError("key is required")
    with rt.memory._connect() as conn:  # noqa: SLF001
        cur = conn.execute("DELETE FROM facts WHERE subject = ? AND key = ?", (subject, clean_key))
    export_memory_markdown(rt.memory, rt.state_dir, identity_profile=rt.identity.get().to_dict())
    return {"deleted": clean_key, "subject": subject, "removed_rows": cur.rowcount}


def sync_memory_md(rt: Any) -> dict[str, Any]:
    return sync_memory_markdown(rt.memory, rt.state_dir, identity_profile=rt.identity.get().to_dict())


def read_auto_skill(rt: Any, name: str) -> str | None:
    try:
        return WorkspaceSkillStore(rt.state_dir).load(name=name)
    except Exception:  # noqa: BLE001
        return None


def save_auto_skill(rt: Any, name: str, markdown: str) -> Any:
    store = WorkspaceSkillStore(rt.state_dir)
    try:
        return store.save(name=name, markdown=markdown)
    except Exception:
        existing = read_auto_skill(rt, name)
        if existing is not None and ("auto-captured" in existing or "autodream" in existing):
            return store.evolve(name=name, markdown=markdown)
        raise


def evolve_auto_skill(rt: Any, name: str, markdown: str) -> Any:
    return WorkspaceSkillStore(rt.state_dir).evolve(name=name, markdown=markdown)


def load_unified_skill(rt: Any, *, name: str, workspace: Path | None = None) -> str:
    for root, allow_symlinks in (
        (rt.state_dir, False),
        (workspace or rt.workspace, False),
        (_shared_skills_parent(), True),
    ):
        try:
            text = WorkspaceSkillStore(root, allow_symlinks=allow_symlinks).load(name=name)
            if not legacy_auto_capture(text):
                return text
        except Exception:  # noqa: BLE001
            continue
    raise FileNotFoundError(f"Skill not found in state, workspace, or shared stores: {name}")


def _shared_skills_parent() -> Path:
    raw = os.environ.get("JAEGER_SHARED_SKILLS_DIR", "").strip()
    if raw:
        p = Path(raw).expanduser()
        return p.parent if p.name == "skills" else p
    return Path.home() / ".agents"


def _iter_skill_mds(root: Path, *, limit: int = 150) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    if not root.is_dir():
        return found
    for child in sorted(root.iterdir()):
        cand = child / "SKILL.md"
        if child.is_dir() and cand.is_file():
            key = str(cand)
            if key not in seen:
                seen.add(key)
                found.append(cand)
                if len(found) >= limit:
                    return found
    for md in sorted(root.rglob("SKILL.md")):
        key = str(md)
        if key not in seen:
            seen.add(key)
            found.append(md)
            if len(found) >= limit:
                break
    return found


def search_unified_skills(rt: Any, *, query: str, limit: int = 5, workspace: Path | None = None) -> dict[str, Any]:
    seen: set[str] = set()
    ws_hits: list[dict[str, Any]] = []
    for source_label, root, allow_symlinks in (
        ("state", rt.state_dir, False),
        ("workspace", workspace or rt.workspace, False),
        ("shared", _shared_skills_parent(), True),
    ):
        try:
            for s in WorkspaceSkillStore(root, allow_symlinks=allow_symlinks).search(query=query, limit=limit):
                if s.name in seen:
                    continue
                seen.add(s.name)
                ws_hits.append({"name": s.name, "description": s.description, "path": s.path, "source": source_label})
        except Exception:  # noqa: BLE001
            continue
    minecraft_skills = getattr(rt, "minecraft_skills", None)
    mc_hits = [
        {
            "name": s.name,
            "description": s.description,
            "path": f"minecraft://{s.name}",
            "source": "minecraft",
            "verified_runs": s.verified_runs,
        }
        for s in minecraft_skills.retrieve(query, top_k=max(1, limit))
    ] if minecraft_skills is not None else []
    combined = (ws_hits + mc_hits)[: max(1, min(int(limit), 50))]
    return {"results": combined, "count": len(combined)}


def discover_skills(rt: Any) -> list[dict[str, Any]]:
    shared_root = _shared_skills_parent() / "skills"
    skills_dirs = [
        ("state", rt.state_dir / "skills"),
        ("workspace", rt.workspace / "skills"),
        ("shared", shared_root),
    ]
    scan_cache_dir = rt.state_dir / "skill-scan-cache"
    sig_parts: list[tuple[str, float, int]] = []
    md_entries: list[tuple[str, Path]] = []
    for source_label, root in skills_dirs:
        if not root.is_dir():
            continue
        for md in _iter_skill_mds(root, limit=150):
            if md.parent.name.startswith("auto-"):
                try:
                    text = WorkspaceSkillStore(root.parent).load(name=md.parent.name)
                except (ValueError, OSError, SkillStoreError) as exc:
                    logging.getLogger(__name__).debug("Omitting unreadable generated skill (%s)", type(exc).__name__)
                    continue
                if legacy_auto_capture(text):
                    continue
            try:
                st = md.stat()
                sig_parts.append((str(md), st.st_mtime, st.st_size))
            except OSError:
                sig_parts.append((str(md), 0.0, 0))
            md_entries.append((source_label, md))
    minecraft_skills = getattr(rt, "minecraft_skills", None)
    mc_list = list(minecraft_skills.list_skills()[:50]) if minecraft_skills is not None else []
    cache_sig = (tuple(sig_parts), tuple(m.name for m in mc_list))
    cached = getattr(rt, "_discover_skills_cache", None)
    if cached is not None and cached[0] == cache_sig:
        return [dict(item) for item in cached[1]]

    found: list[dict[str, Any]] = []
    for source_label, md in md_entries:
        verdict = "safe"
        try:
            verdict = scan_skill_cached(md.parent, source="community", cache_dir=scan_cache_dir)[0].verdict
        except Exception:  # noqa: BLE001
            verdict = "unknown"
        found.append({
            "name": md.parent.name,
            "path": str(md),
            "source": source_label,
            "security_verdict": verdict,
        })
    for mc_skill in mc_list:
        found.append({
            "name": mc_skill.name,
            "path": f"minecraft://{mc_skill.name}",
            "source": "minecraft",
            "description": mc_skill.description,
            "security_verdict": "verified_local",
        })
    rt._discover_skills_cache = (cache_sig, tuple(dict(item) for item in found))
    return found

"""Memory facts, MEMORY.md sync, and unified skill discovery/loading."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from jaeger_memory import export_memory_markdown, sync_memory_markdown
from jaeger_skills import (
    WorkspaceSkillStore,
    build_skills_index_prompt,
    is_boilerplate_auto_skill,
    scan_skill_cached,
    validate_procedural_skill_draft,
)
from jaeger_skills.workspace import SkillStoreError, legacy_auto_capture

logger = logging.getLogger(__name__)


def _transparency_service(rt: Any) -> Any:
    from jaeger_memory.transparency import MemoryTransparencyService

    svc = getattr(rt, "memory_transparency", None)
    if svc is not None:
        return svc
    return MemoryTransparencyService(
        memory_store=getattr(rt, "memory", None),
        learning_store=getattr(rt, "learning", None),
        wiki_store=getattr(rt, "wiki", None),
        state_dir=getattr(rt, "state_dir", None),
    )


def _normalize_workspace_path(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        return str(Path(text).expanduser().resolve())
    except (OSError, ValueError):
        return text


def _lookup_project_repo_scope(
    rt: Any,
    *,
    session_id: str | None = None,
    ws_str: str = "",
) -> tuple[str, str | None] | None:
    """Resolve memory scope from ProjectsRepository (session link first, then workspace root_path)."""
    try:
        repo = getattr(rt, "projects_repo", None)
        if repo is None:
            store = getattr(rt, "store", None)
            if store is not None and hasattr(store, "_connect"):
                with store._connect() as conn:
                    row = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'"
                    ).fetchone()
                if row is not None:
                    from ..projects_repo import ProjectsRepository

                    repo = ProjectsRepository(store)
        if repo is None:
            return None

        sid = str(session_id or "").strip()
        if not sid:
            from ..coordinator import ACTIVE_RUN_CONTEXT

            sid = str((ACTIVE_RUN_CONTEXT.get() or {}).get("session_id") or "").strip()

        matched: Mapping[str, Any] | None = None
        if sid:
            linked = repo.projects_for_session(sid)
            if linked:
                matched = linked[0]
        if matched is None and ws_str:
            ws_norm = _normalize_workspace_path(ws_str)
            for proj in repo.list_projects(limit=200):
                root = str(proj.get("root_path") or "").strip()
                if not root:
                    continue
                if root == ws_str or _normalize_workspace_path(root) == ws_norm:
                    matched = proj
                    break
        if matched is None:
            return None

        raw_scope = str(matched.get("memory_scope") or "shared").strip().lower()
        proj_id = str(matched.get("project_id") or "").strip() or (ws_str or None)
        if raw_scope in ("off", "project_only"):
            return raw_scope, proj_id
        if raw_scope in ("shared", "default"):
            return "default", proj_id
    except Exception:
        logger.debug("Could not query project memory scope from ProjectsRepository", exc_info=True)
    return None


def effective_project_memory_scope(
    rt: Any,
    *,
    session_id: str | None = None,
    workspace: str | Path | None = None,
) -> tuple[str, str | None]:
    """Return ``(mode, project_id)`` where mode is 'default', 'project_only', or 'off'."""
    ws = workspace if workspace is not None else getattr(rt, "workspace", None)
    ws_str = str(ws).strip() if ws is not None else ""

    repo_scope = _lookup_project_repo_scope(rt, session_id=session_id, ws_str=ws_str)
    if repo_scope is not None:
        return repo_scope

    candidates: list[str] = []
    if ws_str:
        candidates.append(ws_str)
        name = Path(ws_str).name
        if name and name != ws_str:
            candidates.append(name)
    try:
        svc = _transparency_service(rt)
        for cand in candidates:
            info = svc.get_project_memory_scope(cand)
            mode = str(info.get("mode") or "default")
            if mode in ("off", "project_only"):
                return mode, cand
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("Could not query project memory scope from transparency service", exc_info=True)
    state_dir = getattr(rt, "state_dir", None)
    if state_dir is not None:
        try:
            import json

            cfg_path = Path(state_dir) / "memory_transparency_config.json"
            if cfg_path.is_file():
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                mode = str((cfg or {}).get("project_memory_scope") or "default")
                if mode in ("off", "project_only"):
                    return mode, (ws_str or None)
        except (OSError, ValueError, TypeError):
            logger.debug("Could not read memory_transparency_config.json", exc_info=True)
    return "default", (ws_str or None)


def list_memory_facts(
    rt: Any,
    *,
    subject: str | None = None,
    query: str = "",
    limit: int = 50,
    include_learning: bool = False,
    explain_id: str | None = None,
    scope: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    if explain_id and str(explain_id).strip():
        svc = _transparency_service(rt)
        return {"ok": True, "explanation": svc.explain_record(str(explain_id).strip()).to_dict()}
    cap = max(1, min(int(limit or 50), 200))
    q = (query or "").strip().lower()
    with rt.memory._connect() as conn:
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
    out: dict[str, Any] = {"facts": facts, "count": len(facts)}
    if include_learning or scope or project_id:
        svc = _transparency_service(rt)
        recs = svc.list_records(
            scope=scope or None,
            project_id=project_id or None,
            query=query or None,
            limit=cap,
            respect_project_mode=bool(project_id),
        )
        out["records"] = [r.to_dict() for r in recs]
        out["records_count"] = len(recs)
    return out


def memory_snapshot_block(rt: Any, *, max_chars: int = 1800) -> str:
    """Frozen, deterministically sorted snapshot of persisted SQLite memory (Hermes MEMORY.md pattern)."""
    mode, pid = effective_project_memory_scope(rt)
    if mode == "off":
        return ""
    try:
        if mode == "project_only":
            if not pid:
                return ""
            svc = _transparency_service(rt)
            recs = svc.list_records(scope="project", project_id=pid, respect_project_mode=True, limit=40)
            facts = []
            for r in recs:
                if r.kind in ("fact", "user") and ":" in r.key:
                    subj, fkey = r.key.split(":", 1)
                    facts.append({"subject": subj, "key": fkey, "value": r.text, "category": r.category})
        else:
            data = list_memory_facts(rt, limit=40)
            facts = list(data.get("facts") or [])
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("Could not assemble memory snapshot block", exc_info=True)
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
    if clean_key.startswith(("learning:", "fact:", "wiki:")) or clean_key.startswith("mem_"):
        record_id = f"learning:{clean_key}" if clean_key.startswith("mem_") else clean_key
        svc = _transparency_service(rt)
        res = svc.forget_record(record_id, cascade=True)
        if record_id.startswith("fact:") and getattr(rt, "identity", None) is not None:
            export_memory_markdown(rt.memory, rt.state_dir, identity_profile=rt.identity.get().to_dict())
        return {"deleted": record_id, "subject": subject, "removed_rows": res["count"], "removed": res["removed"]}
    with rt.memory._connect() as conn:
        cur = conn.execute("DELETE FROM facts WHERE subject = ? AND key = ?", (subject, clean_key))
        try:
            conn.execute("DELETE FROM memory_record_meta WHERE record_id = ?", (f"fact:{subject}:{clean_key}",))
        except Exception:
            logger.debug("memory_record_meta table absent during forget_memory_fact", exc_info=True)
    export_memory_markdown(rt.memory, rt.state_dir, identity_profile=rt.identity.get().to_dict())
    return {"deleted": clean_key, "subject": subject, "removed_rows": cur.rowcount}


def sync_memory_md(rt: Any) -> dict[str, Any]:
    return sync_memory_markdown(rt.memory, rt.state_dir, identity_profile=rt.identity.get().to_dict())


def read_auto_skill(rt: Any, name: str) -> str | None:
    try:
        return WorkspaceSkillStore(rt.state_dir).load(name=name)
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
        return None


def save_auto_skill(rt: Any, name: str, markdown: str) -> Any:
    """Persist an owner-approved skill (e.g. AutoDream approve_proposal); never silently drops.

    Existing learned-* skills are merged append-only so an approved draft cannot replace
    owner edits. Non-learned approved skills keep the previous evolve behavior.
    """
    store = WorkspaceSkillStore(rt.state_dir)
    clean = str(name or "").strip()
    if clean.lower().startswith("learned-"):
        from jaeger_skills import is_skill_disabled
        from .skill_activation_service import effective_disabled_skill_ids

        eff_disabled = effective_disabled_skill_ids(rt)
        if is_skill_disabled(clean, disabled_ids=eff_disabled):
            raise PermissionError(f"Skill '{clean}' is disabled; cannot save approved draft")
        existing_path = Path(rt.state_dir) / "skills" / clean / "SKILL.md"
        if existing_path.is_file():
            return _merge_into_existing_learned_skill(
                store,
                Path(rt.state_dir),
                clean,
                markdown,
                eff_disabled=eff_disabled,
            )
    try:
        return store.save(name=name, markdown=markdown)
    except Exception:
        existing = read_auto_skill(rt, name)
        if existing is not None and (
            "auto-captured" in existing or "autodream" in existing or "procedural-v2" in existing
        ):
            return store.evolve(name=name, markdown=markdown)
        raise


def _merge_into_existing_learned_skill(
    store: WorkspaceSkillStore,
    state_dir: Path,
    target_name: str,
    incoming_md: str,
    *,
    eff_disabled: Iterable[str],
    max_chars: int = 8000,
) -> Path:
    from jaeger_skills import is_skill_disabled, merge_learned_skill_markdown

    target_path = state_dir / "skills" / target_name / "SKILL.md"
    if is_skill_disabled(target_name, disabled_ids=eff_disabled):
        return target_path
    try:
        existing_md = store.load(name=target_name)
    except Exception:  # noqa: BLE001
        logger.debug("Handled exception", exc_info=True)
        return target_path
    merged_md, changed = merge_learned_skill_markdown(existing_md, incoming_md, max_chars=max_chars)
    if not changed:
        return target_path
    try:
        return store.evolve(name=target_name, markdown=merged_md, base_markdown=existing_md)
    except Exception:
        logger.debug("Could not evolve learned skill %s; leaving existing skill unchanged", target_name, exc_info=True)
        return target_path


def save_reflected_skill(rt: Any, name: str, markdown: str) -> Any:
    """Persist an automatic PostTaskReflector skill with non-destructive merge/dedupe and disabled guards."""
    from jaeger_skills import (
        find_near_duplicate_learned_skill,
        is_low_signal_learned_slug,
        is_skill_disabled,
    )

    from .skill_activation_service import effective_disabled_skill_ids

    state_dir = Path(rt.state_dir)
    store = WorkspaceSkillStore(state_dir)
    eff_disabled = effective_disabled_skill_ids(rt)
    if is_skill_disabled(name, disabled_ids=eff_disabled):
        existing_path = state_dir / "skills" / name / "SKILL.md"
        return existing_path if existing_path.is_file() else name

    if is_low_signal_learned_slug(name):
        logger.debug("Skipping persistence of low-signal learned tool-sequence skill %r", name)
        return None

    if str(name or "").strip().lower().startswith("learned-"):
        dup = find_near_duplicate_learned_skill(state_dir, name, markdown)
        if dup:
            return _merge_into_existing_learned_skill(
                store, state_dir, dup, markdown, eff_disabled=eff_disabled
            )

    try:
        return store.save(name=name, markdown=markdown)
    except Exception:
        existing = read_auto_skill(rt, name)
        if existing is not None and (
            "auto-captured" in existing or "autodream" in existing or "procedural-v2" in existing
        ):
            return _merge_into_existing_learned_skill(
                store, state_dir, name, markdown, eff_disabled=eff_disabled
            )
        raise


_NON_PROCEDURAL_TOOLS: frozenset[str] = frozenset({
    "read_file", "list_dir", "grep_search", "find_files", "web_search", "web_fetch",
    "load_workspace_skill", "search_workspace_skills", "memory_recall", "session_search",
})


def synthesize_procedural_skill(evidence: Mapping[str, Any]) -> dict[str, str] | None:
    """Distill privacy-safe structural run evidence into a concrete ``procedural-v2`` skill."""
    cmds = [str(c) for c in (evidence.get("command_families") or ()) if str(c).strip()]
    exts = [str(e) for e in (evidence.get("file_extensions") or ()) if str(e).strip()]
    seq = [str(t) for t in (evidence.get("tool_sequence") or ()) if str(t).strip() and str(t) != "other_tool"]
    failed = [str(t) for t in (evidence.get("failed_tools") or ()) if str(t).strip() and str(t) != "other_tool"]
    recovered = bool(evidence.get("recovered_from_errors"))
    verified_after_edit = bool(evidence.get("verified_after_edit"))
    tool_count = int(evidence.get("tool_count") or 0)

    if len(seq) < 3:
        return None
    # Reject pure read/search/skill-loading sequences that never performed an engineering action.
    if all(t in _NON_PROCEDURAL_TOOLS for t in seq):
        return None
    if not recovered and not (cmds and exts and verified_after_edit and tool_count >= 4):
        return None
    if recovered and not (verified_after_edit or (cmds and exts)):
        return None

    from jaeger_skills import canonicalize_learned_slug

    slug = canonicalize_learned_slug(exts, cmds, max_tokens=3)
    if not slug:
        return None
    skill_name = f"learned-{slug}"

    ext_note = ", ".join(exts[:5]) if exts else "project source files"
    cmd_note = ", ".join(f"`{c}`" for c in cmds[:6]) if cmds else "verification checks"
    steps = [
        f"1. Inspect the relevant {ext_note} with targeted reads (`{'`, `'.join(seq[:3])}`) before modifying anything.",
        "2. Apply minimal, focused edits and check syntax/LSP diagnostics (`code_diagnostics`) immediately after changes.",
        f"3. Run concrete verification commands ({cmd_note}) and inspect actual exit codes and output before finishing.",
    ]
    if "browser_verify_local" in seq:
        steps.append(
            "4. Verify live rendering, console errors, and mobile/desktop layout overflow using `browser_verify_local`."
        )
    if recovered and failed:
        steps.append(
            f"{len(steps) + 1}. Recovery check: prior runs hit errors in `{'`, `'.join(failed[:4])}`; "
            "diagnose the failing prerequisite before retrying rather than repeating the same call."
        )

    description = (
        f"Verified {('recovery ' if recovered else '')}engineering procedure for {ext_note} using {cmd_note.replace('`', '')}."
    )[:170]
    markdown = (
        "---\n"
        f"name: {skill_name}\n"
        f"description: {description}\n"
        "tags:\n"
        "  - procedural-v2\n"
        "  - auto-captured\n"
        + ("  - recovered\n" if recovered else "")
        + "---\n\n"
        f"# {skill_name}\n\n"
        "## When to Use\n"
        f"- Use when modifying {ext_note} and validating changes with {cmd_note}.\n\n"
        "## Procedure\n"
        + "\n".join(steps)
        + "\n\n## Verification\n"
        "- Confirm modified files pass diagnostics and test/build commands cleanly before reporting completion.\n"
    )
    ok, _reason = validate_procedural_skill_draft(skill_name, markdown)
    if not ok:
        return None
    return {"name": skill_name, "markdown": markdown}


def skills_index_prompt_block(
    rt: Any,
    *,
    workspace: Path | None = None,
    share_owner_context: bool = True,
    disabled_ids: Iterable[str] = (),
    session_id: str | None = None,
    max_chars: int = 1000,
    max_skills: int = 24,
) -> str:
    """Build a cache-stable, skills-guard-verified ``<available_skills>`` prompt index."""
    ws = workspace or getattr(rt, "workspace", None)
    stores: list[tuple[str, Path, bool]] = []
    if ws is not None:
        stores.append(("workspace", Path(ws), False))
    if share_owner_context:
        state_dir = getattr(rt, "state_dir", None)
        if state_dir is not None:
            stores.append(("state", Path(state_dir), False))
        if not os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("JAEGER_SHARED_SKILLS_DIR"):
            stores.append(("shared", _shared_skills_parent(), True))

    from jaeger_skills import normalize_skill_exclusions

    from .skill_activation_service import effective_disabled_skill_ids

    eff_disabled = effective_disabled_skill_ids(rt, disabled_ids, session_id=session_id)
    disabled_all, excluded_set = normalize_skill_exclusions(disabled_ids=eff_disabled)
    if disabled_all:
        return ""
    excluded = tuple(sorted(excluded_set))

    mtime_sig: list[tuple[str, float]] = []
    for _, root, _ in stores:
        sdir = root if root.name == "skills" else (root / "skills")
        try:
            mtime_sig.append((str(sdir), sdir.stat().st_mtime if sdir.is_dir() else 0.0))
        except OSError:
            mtime_sig.append((str(sdir), 0.0))

    cache_key = (tuple(mtime_sig), excluded, max_chars, max_skills)
    cached = getattr(rt, "_skills_index_cache", None)
    if cached is not None and cached[0] == cache_key:
        return str(cached[1])

    state_dir = getattr(rt, "state_dir", None)
    cache_dir = (Path(state_dir) / "skill-scan-cache") if state_dir is not None else None
    rendered = build_skills_index_prompt(
        stores,
        cache_dir=cache_dir,
        exclude_names=excluded,
        max_chars=max_chars,
        max_skills=max_skills,
    )
    try:
        rt._skills_index_cache = (cache_key, rendered)
    except Exception:
        logging.getLogger(__name__).debug("Unable to cache skills index on runtime", exc_info=True)
    return rendered


def evolve_auto_skill(rt: Any, name: str, markdown: str) -> Any:
    """Evolve an automatic reflector skill by non-destructively merging into learned-* skills.

    Preserves existing text and owner edits, skips disabled skills, avoids duplicate lines,
    and caps total length so learned-* skills improve without overwriting or unbounded growth.
    """
    from jaeger_skills import find_near_duplicate_learned_skill, is_skill_disabled

    from .skill_activation_service import effective_disabled_skill_ids

    state_dir = Path(rt.state_dir)
    clean = str(name or "").strip()
    eff_disabled = effective_disabled_skill_ids(rt)
    existing_path = state_dir / "skills" / clean / "SKILL.md"
    if is_skill_disabled(clean, disabled_ids=eff_disabled):
        return existing_path if existing_path.is_file() else clean
    store = WorkspaceSkillStore(state_dir)
    if clean.lower().startswith("learned-"):
        if existing_path.is_file():
            return _merge_into_existing_learned_skill(
                store, state_dir, clean, markdown, eff_disabled=eff_disabled
            )
        dup = find_near_duplicate_learned_skill(state_dir, clean, markdown)
        if dup:
            return _merge_into_existing_learned_skill(
                store, state_dir, dup, markdown, eff_disabled=eff_disabled
            )
    return store.evolve(name=clean, markdown=markdown)


def load_unified_skill(
    rt: Any,
    *,
    name: str,
    workspace: Path | None = None,
    disabled_ids: Iterable[str] = (),
    session_id: str | None = None,
) -> str:
    from jaeger_skills import is_skill_disabled

    from .skill_activation_service import effective_disabled_skill_ids

    eff_disabled = effective_disabled_skill_ids(rt, disabled_ids, session_id=session_id)
    if is_skill_disabled(name, disabled_ids=eff_disabled):
        raise PermissionError(f"Skill {name!r} is disabled and cannot be loaded into context.")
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
            logger.debug("Suppressed exception", exc_info=True)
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


def search_unified_skills(
    rt: Any,
    *,
    workspace: Path | None = None,
    query: str = "",
    limit: int = 5,
    disabled_ids: Iterable[str] = (),
    request_aware: bool = False,
) -> dict[str, Any]:
    from .skill_activation_service import search_unified_skills_impl

    return search_unified_skills_impl(
        rt,
        workspace=workspace,
        query=query,
        limit=limit,
        disabled_ids=disabled_ids,
        request_aware=request_aware,
    )


def discover_skills(rt: Any) -> list[dict[str, Any]]:
    shared_root = _shared_skills_parent() / "skills"
    skills_dirs = [
        ("state", rt.state_dir / "skills"),
        ("workspace", rt.workspace / "skills"),
        ("workspace", rt.workspace / ".agents" / "skills"),
        ("shared", shared_root),
    ]
    scan_cache_dir = rt.state_dir / "skill-scan-cache"
    sig_parts: list[tuple[str, float, int]] = []
    md_entries: list[tuple[str, Path]] = []
    seen_skill_names: set[str] = set()
    for source_label, root in skills_dirs:
        if not root.is_dir():
            continue
        for md in _iter_skill_mds(root, limit=150):
            if md.parent.name in seen_skill_names:
                continue
            if md.parent.name.startswith("auto-"):
                try:
                    text = WorkspaceSkillStore(root.parent).load(name=md.parent.name)
                except (ValueError, OSError, SkillStoreError) as exc:
                    logging.getLogger(__name__).debug("Omitting unreadable generated skill (%s)", type(exc).__name__)
                    continue
                if is_boilerplate_auto_skill(md.parent.name, text):
                    continue
            seen_skill_names.add(md.parent.name)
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
        except Exception:
            logger.debug("Skill scan failed for %s", md.parent.name, exc_info=True)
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

"""Deliverable artifact resolution/listing and Deep Research engine integration."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

from jaeger_orchestration import DeepResearchEngine, list_research_reports
from jaeger_tools import run_web_search

from .turn_model_router import base_model
import logging
logger = logging.getLogger(__name__)


def run_deep_research(
    rt: Any,
    *,
    topic: str,
    max_queries: int = 3,
    max_sources: int = 6,
    fetch_pages: bool = True,
) -> dict[str, Any]:
    engine = DeepResearchEngine(
        search_fn=lambda q, lim: run_web_search(q, limit=lim),
        model=base_model(rt),
        reports_dir=rt.state_dir / "reports",
    )
    rep = engine.run(
        topic,
        max_queries=max_queries,
        max_sources=max_sources,
        fetch_pages=fetch_pages,
    )
    rt.global_bus.publish(
        "research.completed",
        {"report_id": rep.report_id, "topic": rep.topic[:120], "sources": len(rep.sources)},
    )
    return rep.to_dict(include_html=False)


def list_reports(rt: Any, limit: int = 25) -> list[dict[str, Any]]:
    return list_research_reports(rt.state_dir / "reports", limit=limit)


def resolve_artifact_file(rt: Any, raw_path: str) -> Path | None:
    """Fail-closed resolver for Library artifact downloads/previews (restricted to workspace or state_dir)."""
    candidate = str(raw_path or "").strip()
    if not candidate:
        return None
    try:
        p = Path(candidate).expanduser()
        if not p.is_absolute():
            p = rt.workspace / p
        resolved = p.resolve()
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
        return None
    if not resolved.is_file():
        return None
    blocked_names = {
        ".env", "id_rsa", "id_ed25519", "secrets.json", "secrets.env",
        "credentials.json", "identity.json", "entity_identity.json",
        "owner_profile.json", "remote_hosts.json", "mcp_servers.json",
        "permission_rules.json", "browser_gotchas.json", "memory.md", "user.md",
    }
    blocked_exts = (
        ".db", ".sqlite", ".sqlite3", ".wal", ".shm",
        ".db-wal", ".db-shm", ".sqlite-wal", ".sqlite-shm", ".sqlite3-wal", ".sqlite3-shm",
        ".pem", ".key", ".p12", ".pfx",
    )
    name_lower = resolved.name.lower()
    if name_lower in blocked_names or name_lower.startswith(".env.") or any(name_lower.endswith(ext) for ext in blocked_exts):
        return None
    cache_root = Path(os.environ.get("JAEGER_CACHE_DIR") or (Path.home() / ".cache" / "jaeger")).expanduser()
    allowed_roots = [
        rt.workspace.resolve(),
        (rt.state_dir / "reports").resolve(),
        (rt.state_dir / "artifacts").resolve(),
        (rt.state_dir / "agent-workspaces").resolve(),
        (cache_root / "agent-workspaces").resolve(),
    ]
    matched_rel: Path | None = None
    for root in allowed_roots:
        try:
            matched_rel = resolved.relative_to(root)
            break
        except ValueError:
            logger.debug("Suppressed exception", exc_info=True)
            continue
    if matched_rel is None:
        return None
    if any(part.startswith(".") for part in matched_rel.parts):
        return None
    return resolved


def list_artifacts(rt: Any, *, category: str = "", limit: int = 120) -> dict[str, Any]:
    """Aggregate deliverables (videos, images, audio, reports, drafts) from dossiers, assignments, and output dirs."""
    ext_cat = {
        ".mp4": "video", ".mov": "video", ".webm": "video", ".mkv": "video",
        ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "image", ".svg": "image",
        ".wav": "audio", ".mp3": "audio", ".m4a": "audio", ".ogg": "audio", ".flac": "audio",
        ".md": "report", ".html": "report", ".txt": "report", ".pdf": "document", ".pptx": "document",
        ".json": "data", ".csv": "data",
    }
    items_by_path: dict[str, dict[str, Any]] = {}

    def _add_path(raw: str, *, source: str, bot_id: str = "", goal_id: str = "", label: str = "") -> None:
        resolved = resolve_artifact_file(rt, raw)
        if resolved is None:
            return
        key = str(resolved)
        cat = ext_cat.get(resolved.suffix.lower(), "document")
        if category and cat != category.strip().lower():
            return
        try:
            st = resolved.stat()
        except OSError:
            logger.debug("Suppressed exception", exc_info=True)
            return
        try:
            rel = str(resolved.relative_to(rt.workspace.resolve()))
        except ValueError:
            try:
                rel = f"~/.jaeger/{resolved.relative_to(rt.state_dir.resolve())}"
            except ValueError:
                rel = resolved.name
        existing = items_by_path.get(key)
        if existing is not None:
            if bot_id and not existing["bot_id"]:
                existing["bot_id"] = bot_id
            if goal_id and not existing["goal_id"]:
                existing["goal_id"] = goal_id
            return
        items_by_path[key] = {
            "id": uuid.uuid5(uuid.NAMESPACE_URL, key).hex[:12],
            "name": label or resolved.name,
            "filename": resolved.name,
            "path": key,
            "rel_path": rel,
            "category": cat,
            "ext": resolved.suffix.lower().lstrip("."),
            "size_bytes": int(st.st_size),
            "mtime": float(st.st_mtime),
            "source": source,
            "bot_id": bot_id,
            "goal_id": goal_id,
            "preview_url": f"/v1/artifacts/file?path={quote(key, safe='')}",
        }

    dossier_dir = rt.state_dir / "goal-state"
    if dossier_dir.is_dir():
        for fp in sorted(dossier_dir.glob("*.json"))[:60]:
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                if not isinstance(raw, Mapping):
                    continue
                gid = str(raw.get("goal_id") or fp.stem)
                for art in raw.get("artifacts") or []:
                    _add_path(str(art), source="dossier", goal_id=gid)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
                continue

    for asg in rt.assignments.list_assignments(limit=60):
        ev = asg.evidence if isinstance(asg.evidence, Mapping) else {}
        for art in ev.get("artifacts") or []:
            _add_path(str(art), source="assignment", bot_id=asg.assignee, goal_id=asg.goal_id)

    scan_dirs = [
        (rt.workspace / "outputs", "outputs"),
        (rt.workspace / "artifacts", "artifacts"),
        (rt.state_dir / "reports", "reports"),
        (rt.state_dir / "artifacts", "artifacts"),
    ]
    for root, src_label in scan_dirs:
        if not root.is_dir():
            continue
        try:
            for p in root.rglob("*"):
                if not p.is_file():
                    continue
                parts = p.relative_to(root).parts
                if any(part.startswith(".") or part in ("node_modules", "__pycache__", "venv") for part in parts):
                    continue
                if len(parts) > 3:
                    continue
                if p.suffix.lower() not in ext_cat:
                    continue
                _add_path(str(p), source=src_label)
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
            continue

    ordered = sorted(items_by_path.values(), key=lambda x: x["mtime"], reverse=True)[: max(1, min(int(limit), 250))]
    counts: dict[str, int] = {}
    for it in ordered:
        counts[it["category"]] = counts.get(it["category"], 0) + 1
    return {"ok": True, "artifacts": ordered, "count": len(ordered), "counts": counts}

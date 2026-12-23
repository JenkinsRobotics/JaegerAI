"""Hermes-compatible /api/skills/* endpoints backed by Jaeger's skills catalog and store."""

from __future__ import annotations

import asyncio
import time
import re
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object
from .phone_catalog import skills as catalog_skills

_SKILL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")


def _valid_skill_name(name: str) -> bool:
    return bool(name) and _SKILL_NAME.fullmatch(name) is not None and ".." not in name


def register_phone_skill_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    skills_provider: Callable[[], list[dict[str, Any]]] | None = None,
    skills_dir: Path | None = None,
) -> None:
    """Register /api/skills, /api/skills/content, /api/skills/toggle, /api/skills/lock."""

    managed_dir = Path(skills_dir).resolve() if skills_dir is not None else None

    async def _raw_skills() -> list[dict[str, Any]]:
        if skills_provider is None:
            return []
        rows = await asyncio.to_thread(skills_provider)
        return rows if isinstance(rows, list) else []

    def _find_skill_file(name: str, rows: list[dict[str, Any]]) -> Path | None:
        for row in rows:
            if isinstance(row, dict) and str(row.get("name") or "") == name:
                raw_path = row.get("path") or row.get("skill_md") or row.get("file")
                if raw_path:
                    p = Path(str(raw_path))
                    if p.is_dir():
                        p = p / "SKILL.md"
                    if p.is_file():
                        return p
        if managed_dir is not None:
            cand = (managed_dir / name / "SKILL.md").resolve()
            if managed_dir in cand.parents and cand.is_file():
                return cand
        return None

    async def list_skills(request: web.Request) -> web.Response:
        await require_auth(request)
        rows = await _raw_skills()
        disabled = set(state.get_section("skills_disabled").keys())
        locked = set(state.get_section("skills_locked").keys())
        items = catalog_skills(rows)
        seen = {item["name"] for item in items}
        if managed_dir is not None and managed_dir.is_dir():
            for child in sorted(managed_dir.iterdir()):
                if child.is_dir() and _valid_skill_name(child.name) and (child / "SKILL.md").is_file() and child.name not in seen:
                    items.append({"name": child.name, "description": "", "category": "Jaeger", "enabled": True})
                    seen.add(child.name)
        for item in items:
            item["enabled"] = item["name"] not in disabled
            item["locked"] = item["name"] in locked
            item.setdefault("usage", 0)
            item.setdefault("provenance", "agent")
        return no_store_json(items)

    async def get_skill_content(request: web.Request) -> web.Response:
        await require_auth(request)
        name = str(request.query.get("name") or "").strip()
        if not _valid_skill_name(name):
            return json_error(400, "Invalid skill name")
        rows = await _raw_skills()
        path = await asyncio.to_thread(_find_skill_file, name, rows)
        if path is None:
            return json_error(404, f"Skill '{name}' not found.")
        content = await asyncio.to_thread(path.read_text, encoding="utf-8-sig")
        return no_store_json({"name": name, "content": content, "path": str(path)})

    async def create_skill(request: web.Request) -> web.Response:
        await require_auth(request)
        if managed_dir is None:
            return json_error(503, "Skills directory is not configured.")
        body = await read_json_object(request)
        name = str(body.get("name") or "").strip()
        content = body.get("content")
        if not _valid_skill_name(name) or not isinstance(content, str):
            return json_error(400, "Valid name and content are required.")
        target = (managed_dir / name / "SKILL.md").resolve()
        if managed_dir not in target.parents:
            return json_error(403, "Invalid skill path.")
        if target.exists():
            return json_error(409, f"Skill '{name}' already exists.")
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_text, content, encoding="utf-8")
        return no_store_json({"success": True, "name": name, "path": str(target)}, status=201)

    async def update_skill_content(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or "").strip()
        content = body.get("content")
        if not _valid_skill_name(name) or not isinstance(content, str):
            return json_error(400, "Valid name and content are required.")
        if name in state.get_section("skills_locked"):
            return json_error(409, f"Skill '{name}' is locked.")
        rows = await _raw_skills()
        path = await asyncio.to_thread(_find_skill_file, name, rows)
        if path is None:
            return json_error(404, f"Skill '{name}' not found.")
        await asyncio.to_thread(path.write_text, content, encoding="utf-8")
        return no_store_json({"success": True, "name": name, "path": str(path)})

    async def toggle_skill(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or "").strip()
        enabled = bool(body.get("enabled", True))
        if not _valid_skill_name(name):
            return json_error(400, "Invalid skill name")

        def _upd(sec: dict[str, Any]) -> dict[str, Any]:
            if enabled:
                sec.pop(name, None)
            else:
                sec[name] = True
            return sec

        state.update_section("skills_disabled", _upd)
        return no_store_json({"ok": True, "name": name, "enabled": enabled})

    async def lock_skill(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or "").strip()
        locked = bool(body.get("locked", True))
        if not _valid_skill_name(name):
            return json_error(400, "Invalid skill name")

        def _upd(sec: dict[str, Any]) -> dict[str, Any]:
            if locked:
                sec[name] = True
            else:
                sec.pop(name, None)
            return sec

        state.update_section("skills_locked", _upd)
        return no_store_json({"ok": True, "name": name, "locked": locked})

    app.router.add_get("/api/skills", list_skills)
    app.router.add_post("/api/skills", create_skill)
    app.router.add_get("/api/skills/content", get_skill_content)
    app.router.add_put("/api/skills/content", update_skill_content)
    app.router.add_put("/api/skills/toggle", toggle_skill)
    app.router.add_put("/api/skills/lock", lock_skill)
    _register_phone_skill_hub_routes(app, require_auth=require_auth, skills_provider=skills_provider, state=state, managed_dir=managed_dir)



def _collect_skills(
    skills_provider: Callable[[], dict[str, Any]] | None,
    state: PhoneBridgeState,
) -> list[dict[str, Any]]:
    raw = skills_provider() if skills_provider else {}
    rows = raw.get("skills") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    disabled = set(state.get_section("skills_disabled").keys())
    out: list[dict[str, Any]] = []
    for r in (rows or []):
        if not isinstance(r, dict):
            continue
        name = str(r.get("name") or r.get("id") or "").strip()
        if not name:
            continue
        out.append({
            "name": name,
            "description": str(r.get("description") or ""),
            "path": str(r.get("path") or ""),
            "enabled": name not in disabled,
        })
    return out


def _register_phone_skill_hub_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    skills_provider: Callable[[], dict[str, Any]] | None,
    state: PhoneBridgeState,
    managed_dir: Path | None = None,
) -> None:

    def _hub_entries() -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for s in _collect_skills(skills_provider, state):
            entries.append({
                "id": s["name"],
                "name": s["name"],
                "title": s["name"],
                "description": s.get("description", ""),
                "source": "jaeger_local",
                "installed": True,
                "enabled": s.get("enabled", True),
                "path": s.get("path", ""),
            })
        return entries

    async def hub_official(request: web.Request) -> web.Response:
        await require_auth(request)
        items = await asyncio.to_thread(_hub_entries)
        return no_store_json({"items": items, "skills": items, "total": len(items), "source": "jaeger_local"})

    async def hub_sources(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({
            "sources": [{"id": "jaeger_local", "name": "Jaeger Local Skills", "kind": "local", "enabled": True}],
            "backend": "jaeger",
        })

    async def hub_search(request: web.Request) -> web.Response:
        await require_auth(request)
        q = (request.query.get("q") or request.query.get("query") or "").strip().lower()
        items = await asyncio.to_thread(_hub_entries)
        if q:
            items = [x for x in items if q in x["name"].lower() or q in x["description"].lower()]
        return no_store_json({"items": items, "results": items, "total": len(items), "source": "jaeger_local"})

    async def hub_preview(request: web.Request) -> web.Response:
        await require_auth(request)
        name = (request.query.get("name") or request.query.get("id") or "").strip()
        if not name:
            return json_error(400, "name is required.")
        for s in await asyncio.to_thread(_collect_skills, skills_provider, state):
            if s["name"] == name:
                fp = Path(s["path"]) if s.get("path") else None
                content = await asyncio.to_thread(fp.read_text, encoding="utf-8", errors="replace") if fp and fp.is_file() else ""
                return no_store_json({"name": name, "skill": s, "content": content, "source": "jaeger_local"})
        return json_error(404, f"Skill '{name}' not found.")

    async def hub_updates(request: web.Request) -> web.Response:
        await require_auth(request)
        items = await asyncio.to_thread(_hub_entries)
        return no_store_json({"updates": [], "up_to_date": True, "checked_local": len(items), "source": "jaeger_local"})

    async def hub_scan(request: web.Request) -> web.Response:
        await require_auth(request)
        def _scan() -> list[dict[str, Any]]:
            try:
                from jaeger_skills.skill_linter import lint_content
            except ImportError:
                lint_content = None
            out: list[dict[str, Any]] = []
            for s in _collect_skills(skills_provider, state):
                fp = Path(s["path"]) if s.get("path") else None
                findings: list[dict[str, Any]] = []
                if lint_content and fp and fp.is_file():
                    text = fp.read_text(encoding="utf-8", errors="replace")
                    for f in lint_content(text):
                        findings.append({
                            "level": getattr(f, "level", "info"),
                            "code": getattr(f, "code", ""),
                            "message": getattr(f, "message", str(f)),
                        })
                out.append({"name": s["name"], "findings": findings, "ok": not any(x["level"] == "error" for x in findings)})
            return out
        results = await asyncio.to_thread(_scan)
        return no_store_json({"results": results, "scanned": len(results), "source": "jaeger_local"})

    app.router.add_get("/api/skills/hub/official", hub_official)
    app.router.add_get("/api/skills/hub/sources", hub_sources)
    app.router.add_get("/api/skills/hub/search", hub_search)
    app.router.add_get("/api/skills/hub/preview", hub_preview)
    app.router.add_get("/api/skills/hub/updates", hub_updates)
    app.router.add_get("/api/skills/hub/scan", hub_scan)

    def _skills_root() -> Path:
        root_dir = managed_dir if managed_dir is not None else (Path.home() / ".jaeger" / "skills")
        root_dir.mkdir(parents=True, exist_ok=True)
        return root_dir

    async def hub_install(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or body.get("id") or "").strip()
        if not name or not _valid_skill_name(name):
            return json_error(400, "Valid skill name is required.")
        content = str(body.get("content") or f"# {name}\n\n{body.get('description') or 'Installed via Jaeger phone bridge.'}\n")
        def _write() -> str:
            target = _skills_root() / f"{name}.md"
            target.write_text(content, encoding="utf-8")
            return str(target)
        path = await asyncio.to_thread(_write)
        return no_store_json({"ok": True, "installed": True, "name": name, "path": path, "source": "jaeger_local"}, status=201)

    async def hub_uninstall(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or body.get("id") or "").strip()
        if not name or not _valid_skill_name(name):
            return json_error(400, "Valid skill name is required.")
        def _archive() -> str | None:
            src_file = _skills_root() / f"{name}.md"
            if not src_file.is_file():
                return None
            arch = _skills_root() / ".archived"
            arch.mkdir(parents=True, exist_ok=True)
            dst = arch / f"{name}-{int(time.time())}.md"
            src_file.rename(dst)
            return str(dst)
        archived_to = await asyncio.to_thread(_archive)
        if archived_to is None:
            return json_error(404, f"Managed skill '{name}' not found.")
        return no_store_json({"ok": True, "uninstalled": True, "name": name, "archived_to": archived_to, "source": "jaeger_local"})

    async def hub_update(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or body.get("id") or "").strip()
        if not name or not _valid_skill_name(name):
            return json_error(400, "Valid skill name is required.")
        content = body.get("content")
        def _update() -> str | None:
            target = _skills_root() / f"{name}.md"
            if not target.is_file():
                return None
            if isinstance(content, str) and content.strip():
                target.write_text(content, encoding="utf-8")
            return str(target)
        updated = await asyncio.to_thread(_update)
        if updated is None:
            return json_error(404, f"Managed skill '{name}' not found.")
        return no_store_json({"ok": True, "updated": True, "name": name, "path": updated, "source": "jaeger_local"})

    app.router.add_post("/api/skills/hub/install", hub_install)
    app.router.add_post("/api/skills/hub/uninstall", hub_uninstall)
    app.router.add_post("/api/skills/hub/update", hub_update)


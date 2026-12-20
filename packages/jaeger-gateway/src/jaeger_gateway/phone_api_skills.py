"""Hermes-compatible /api/skills/* endpoints backed by Jaeger's skills catalog and store."""

from __future__ import annotations

import asyncio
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

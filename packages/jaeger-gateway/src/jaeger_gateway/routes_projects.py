"""First-class HTTP CRUD routes for JaegerAI Projects (`/v1/projects`)."""

from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from .projects_repo import ProjectsRepository
from .routes_helpers import has_owner_access, is_owner_actor, strict_json_object
from .store import GatewayStore

PROJECTS_REPO_KEY: web.AppKey[ProjectsRepository] = web.AppKey("projects_repo", ProjectsRepository)


def register_projects_routes(
    app: web.Application,
    store: GatewayStore,
    *,
    repo: ProjectsRepository | None = None,
) -> ProjectsRepository:
    """Mount `/v1/projects` CRUD and session-linking endpoints onto the Gateway app."""
    projects = repo or ProjectsRepository(store)
    app[PROJECTS_REPO_KEY] = projects

    async def list_projects(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        session_id = (request.query.get("session_id") or "").strip()
        if session_id:
            items = await asyncio.to_thread(projects.projects_for_session, session_id)
        else:
            raw_limit = (request.query.get("limit") or "200").strip()
            try:
                limit = int(raw_limit)
            except ValueError:
                return web.json_response({"ok": False, "error": "limit must be an integer"}, status=400)
            items = await asyncio.to_thread(projects.list_projects, limit=limit)
        return web.json_response({"ok": True, "projects": items, "count": len(items)})

    async def create_project(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pinned = body.get("pinned_files") if "pinned_files" in body else body.get("pinned_files_json")
        try:
            project = await asyncio.to_thread(
                projects.create_project,
                name=body.get("name"),
                root_path=body.get("root_path", ""),
                instructions=body.get("instructions", ""),
                pinned_files=pinned,
                memory_scope=body.get("memory_scope", "shared"),
                project_id=body.get("project_id"),
                session_ids=body.get("session_ids"),
            )
        except FileExistsError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "project": project}, status=201)

    async def get_project(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        pid = request.match_info["project_id"]
        project = await asyncio.to_thread(projects.get_project, pid)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        return web.json_response({"ok": True, "project": project})

    async def patch_project(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pid = request.match_info["project_id"]
        try:
            project = await asyncio.to_thread(projects.update_project, pid, body)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        return web.json_response({"ok": True, "project": project})

    async def delete_project(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        pid = request.match_info["project_id"]
        deleted = await asyncio.to_thread(projects.delete_project, pid)
        if not deleted:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        return web.json_response({"ok": True, "deleted": True, "project_id": pid})

    async def link_or_unlink_sessions(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pid = request.match_info["project_id"]
        action = str(body.get("action") or ("unlink" if body.get("unlink") else "link")).strip().lower()
        if action not in ("link", "unlink"):
            return web.json_response({"ok": False, "error": "action must be 'link' or 'unlink'"}, status=400)
        raw_sids: list[Any] = []
        if "session_id" in body and body["session_id"] is not None:
            raw_sids.append(body["session_id"])
        if "session_ids" in body and body["session_ids"] is not None:
            if not isinstance(body["session_ids"], list):
                return web.json_response({"ok": False, "error": "session_ids must be a list"}, status=400)
            raw_sids.extend(body["session_ids"])
        if not raw_sids:
            return web.json_response({"ok": False, "error": "session_id is required"}, status=400)

        def _apply() -> dict[str, Any] | None:
            proj: dict[str, Any] | None = None
            fn = projects.unlink_session if action == "unlink" else projects.link_session
            for sid in raw_sids:
                proj = fn(pid, sid)
                if proj is None:
                    return None
            return proj

        try:
            project = await asyncio.to_thread(_apply)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        return web.json_response({
            "ok": True,
            "action": action,
            "project": project,
            "session_ids": project["session_ids"],
        })

    app.router.add_get("/v1/projects", list_projects)
    app.router.add_post("/v1/projects", create_project)
    app.router.add_get("/v1/projects/{project_id}", get_project)
    app.router.add_patch("/v1/projects/{project_id}", patch_project)
    app.router.add_delete("/v1/projects/{project_id}", delete_project)
    app.router.add_post("/v1/projects/{project_id}/sessions", link_or_unlink_sessions)
    return projects

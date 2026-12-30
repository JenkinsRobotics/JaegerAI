"""First-class HTTP CRUD & multi-step execution routes for JaegerAI Projects (`/v1/projects`)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from aiohttp import web

from jaeger_orchestration import (
    BoardError,
    RoadmapStore,
    TaskBoard,
    plan_objective,
    plan_project_from_objective,
    plan_project_from_roadmap,
    audit_goal_continuation,
    complete_project_step,
    create_project_plan,
    get_project_execution_summary,
    list_project_plans,
    reclaim_stale_board_claims,
    resume_project_after_restart,
)

from .projects_repo import ProjectsRepository
from .routes_helpers import has_owner_access, is_owner_actor, owner_local_only, strict_json_object
from .compat.hermes.routes_hermes_parity import STABILITY_RUNTIME_KEY
from .store import GatewayStore

PROJECTS_REPO_KEY: web.AppKey[ProjectsRepository] = web.AppKey("projects_repo", ProjectsRepository)
PROJECTS_BOARD_KEY: web.AppKey[TaskBoard] = web.AppKey("projects_task_board", TaskBoard)


def _resolve_project_runtime(
    app: web.Application,
    store: GatewayStore,
    project: dict[str, Any],
) -> tuple[TaskBoard, Any, Path | None]:
    rt = app.get(STABILITY_RUNTIME_KEY)
    board = getattr(rt, "task_board", None) if rt is not None else None
    if board is None:
        board = app[PROJECTS_BOARD_KEY]
    root_str = str(project.get("root_path") or "").strip()
    ws = Path(root_str).expanduser().resolve() if root_str else getattr(rt, "workspace", None)
    return board, rt, Path(ws).expanduser().resolve() if ws else None


def _poke_dispatcher(rt: Any) -> None:
    disp = getattr(rt, "board_dispatcher", None) if rt is not None else None
    if disp is not None and hasattr(disp, "poke"):
        disp.poke()


def _register_project_plan_routes(
    app: web.Application,
    store: GatewayStore,
    projects: ProjectsRepository,
) -> None:
    async def get_project_plans(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        pid = request.match_info["project_id"]
        project = await asyncio.to_thread(projects.get_project, pid)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        board, rt, ws = _resolve_project_runtime(app, store, project)
        active_ids = list(getattr(rt, "_active_board_items", {}).keys()) if rt is not None else []
        summary = await asyncio.to_thread(get_project_execution_summary, board, pid, workspace=ws)
        plan_ids = [p['id'] for p in await asyncio.to_thread(list_project_plans, board, pid)]
        continuation = await asyncio.to_thread(audit_goal_continuation, board, active_item_ids=active_ids, goal_ids=plan_ids)
        return web.json_response({"ok": True, "summary": summary, "continuation": continuation})

    async def post_project_plan(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pid = request.match_info["project_id"]
        project = await asyncio.to_thread(projects.get_project, pid)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        board, rt, ws = _resolve_project_runtime(app, store, project)
        auto_run = bool(body.get("auto_run", False))
        if auto_run and not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Auto-approving a project plan requires the local owner."}, status=403)
        owner = str(body.get("owner") or "").strip()
        try:
            roadmap_id = str(body.get("roadmap_id") or "").strip()
            objective_text = str(body.get("objective") or "").strip()
            if roadmap_id and not body.get("steps"):
                rm_store = RoadmapStore(Path(store.db_path).expanduser().resolve().parent / "roadmaps.sqlite3")
                rm = await asyncio.to_thread(rm_store.get_roadmap, roadmap_id)
                if rm is None:
                    return web.json_response({"ok": False, "error": f"Roadmap {roadmap_id!r} not found"}, status=404)
                plan = await asyncio.to_thread(
                    plan_project_from_roadmap,
                    board,
                    project_id=pid,
                    roadmap=rm,
                    owner=owner or "systems_principal",
                    auto_run=auto_run,
                )
            elif objective_text and not body.get("steps"):
                obj_plan = plan_objective(objective_text, title=str(body.get("title") or ""))
                plan = await asyncio.to_thread(
                    plan_project_from_objective,
                    board,
                    project_id=pid,
                    objective_plan=obj_plan,
                    owner=owner or "systems_principal",
                    auto_run=auto_run,
                )
            else:
                plan = await asyncio.to_thread(
                    create_project_plan,
                    board,
                    project_id=pid,
                    title=str(body.get("title") or project.get("name") or ""),
                    steps=body.get("steps") or (),
                    owner=owner,
                    reason=str(body.get("reason") or ""),
                    plan_key=str(body.get("plan_key") or ""),
                    auto_run=auto_run,
                )
        except BoardError as exc:
            return web.json_response({"ok": False, "code": exc.code, "error": str(exc)}, status=exc.status)
        if auto_run:
            _poke_dispatcher(rt)
        summary = await asyncio.to_thread(get_project_execution_summary, board, pid, workspace=ws)
        return web.json_response({"ok": True, "plan": plan, "summary": summary}, status=201)

    async def post_project_plan_action(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Work plan review requires the local owner."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pid = request.match_info["project_id"]
        plan_id = request.match_info["plan_id"]
        project = await asyncio.to_thread(projects.get_project, pid)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        board, rt, _ws = _resolve_project_runtime(app, store, project)
        owned_ids = {p["id"] for p in await asyncio.to_thread(list_project_plans, board, pid)}
        if plan_id not in owned_ids:
            return web.json_response({"ok": False, "error": f"Plan {plan_id!r} not found for project {pid!r}"}, status=404)
        action = str(body.get("action") or body.get("move") or "").strip().lower()
        try:
            plan = await asyncio.to_thread(board.move_plan, plan_id, action, is_owner=True)
        except BoardError as exc:
            return web.json_response({"ok": False, "code": exc.code, "error": str(exc)}, status=exc.status)
        if action in ("run", "resume"):
            _poke_dispatcher(rt)
        return web.json_response({"ok": True, "plan": plan})

    async def post_project_step_verify(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pid = request.match_info["project_id"]
        item_id = request.match_info["item_id"]
        project = await asyncio.to_thread(projects.get_project, pid)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        board, rt, ws = _resolve_project_runtime(app, store, project)
        if ws is None:
            return web.json_response({"ok": False, "error": "Project root_path or workspace is required to verify deliverables"}, status=400)
        item = await asyncio.to_thread(board.get, item_id)
        if item is None or item.labels.get("project_id") != pid:
            return web.json_response({"ok": False, "error": f"Step {item_id!r} not found for project {pid!r}"}, status=404)
        try:
            result = await asyncio.to_thread(
                complete_project_step,
                board,
                item_id,
                workspace=ws,
                summary=str(body.get("summary") or ""),
                assignment_runtime=getattr(rt, "assignments", None) if rt is not None else None,
                mutating_tool_calls=body.get("mutating_tool_calls"),
            )
        except BoardError as exc:
            return web.json_response({"ok": False, "code": exc.code, "error": str(exc)}, status=exc.status)
        _poke_dispatcher(rt)
        return web.json_response(result)

    async def post_project_resume(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pid = request.match_info["project_id"]
        project = await asyncio.to_thread(projects.get_project, pid)
        if project is None:
            return web.json_response({"ok": False, "error": f"Project {pid!r} not found"}, status=404)
        board, rt, ws = _resolve_project_runtime(app, store, project)
        if ws is None:
            return web.json_response({"ok": False, "error": "Project root_path or workspace is required to resume"}, status=400)
        assignments = getattr(rt, "assignments", None) if rt is not None else None
        active_ids = list(getattr(rt, "_active_board_items", {}).keys()) if rt is not None else []
        result = await asyncio.to_thread(
            resume_project_after_restart,
            board,
            project_id=pid,
            workspace=ws,
            assignment_runtime=assignments,
            active_item_ids=active_ids,
            reopen_on_failure=bool(body.get("reopen_on_failure", True)),
            recheck_done=bool(body.get("recheck_done", False)),
        )
        if bool(body.get("reclaim_stale", False)):
            active_ids = list(getattr(rt, "_active_board_items", {}).keys()) if rt is not None else []
            plan_ids = [p["id"] for p in await asyncio.to_thread(list_project_plans, board, pid)]
            result["stale_reclaim"] = await asyncio.to_thread(
                reclaim_stale_board_claims,
                board,
                active_item_ids=active_ids,
                goal_ids=plan_ids,
                stale_after_s=float(body.get("stale_after_s") or 900.0),
            )
        _poke_dispatcher(rt)
        return web.json_response(result)

    app.router.add_get("/v1/projects/{project_id}/plans", get_project_plans)
    app.router.add_post("/v1/projects/{project_id}/plans", post_project_plan)
    app.router.add_post("/v1/projects/{project_id}/plans/{plan_id}/action", post_project_plan_action)
    app.router.add_post("/v1/projects/{project_id}/steps/{item_id}/verify", post_project_step_verify)
    app.router.add_post("/v1/projects/{project_id}/resume", post_project_resume)


def register_projects_routes(
    app: web.Application,
    store: GatewayStore,
    *,
    repo: ProjectsRepository | None = None,
) -> ProjectsRepository:
    """Mount `/v1/projects` CRUD, session-linking, and multi-step plan endpoints onto the Gateway app."""
    projects = repo or ProjectsRepository(store)
    app[PROJECTS_REPO_KEY] = projects
    app[PROJECTS_BOARD_KEY] = TaskBoard(Path(store.db_path).expanduser().resolve().parent)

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
    _register_project_plan_routes(app, store, projects)
    return projects

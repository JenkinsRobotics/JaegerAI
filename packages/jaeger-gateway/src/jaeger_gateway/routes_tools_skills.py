"""Modular aiohttp route registrations for tools, skills, importers, permissions, authorized grants, and execution mode."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from aiohttp import web

logger = logging.getLogger(__name__)

from .permissions import is_catastrophic_action
from .routes_helpers import (
    ACTOR_KEY,
    is_authenticated_owner_session,
    is_owner_actor,
    owner_local_only,
    strict_json_object,
    valid_execution_choice,
)
from .routes_workspace import register_workspace_routes
from .tool_workspace import SourceConflict, ToolWorkspace


# health: allow JH007 -- pre-existing structure on master; split tracked separately
def register_tools_skills_routes(
    app: web.Application,
    *,
    tools_provider: Callable[[], list[dict[str, Any]]] | None = None,
    tool_workspace: ToolWorkspace | None = None,
    skills_provider: Callable[[], list[dict[str, Any]]] | None = None,
    store: Any = None,
    agent_importer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    permission_rules_getter: Callable[[], list[dict[str, Any]]] | None = None,
    permission_rule_deleter: Callable[[str], bool] | None = None,
    permission_rule_creator: Callable[..., dict[str, Any]] | None = None,
    permission_rule_updater: Callable[..., dict[str, Any] | None] | None = None,
    permission_rule_suggestions_getter: Callable[..., list[dict[str, Any]]] | None = None,
    authorized_tasks: Any = None,
    execution_mode_getter: Callable[[], dict[str, Any]] | None = None,
    execution_mode_setter: Callable[..., dict[str, Any]] | None = None,
) -> None:
    """Register `/v1/tools*`, `/v1/skills*`, `/v1/permissions*`, `/v1/authorized*`, and `/v1/execution-mode`."""

    async def list_tools(_request: web.Request) -> web.Response:
        items = tools_provider() if tools_provider is not None else []
        return web.json_response({"ok": True, "tools": items, "count": len(items)})

    async def workspace_head(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"error": "Local owner access required."}, status=403)
        # Never resolve a reference or a directory supplied by the browser.
        from .runtime_modules.runtime_config_helpers import probe_git_commit

        sha = await asyncio.to_thread(probe_git_commit, tool_workspace.root) if tool_workspace else None
        return web.json_response({"sha": sha, "root": str(tool_workspace.root) if tool_workspace else None})

    async def tool_catalog(_request: web.Request) -> web.Response:
        return web.json_response(tool_workspace.catalog() if tool_workspace else {"sources": [], "slash_commands": []})

    async def tool_source(request: web.Request) -> web.Response:
        if tool_workspace is None:
            return web.json_response({"error": "Tool source editor unavailable."}, status=501)
        if request[ACTOR_KEY] != "owner:loopback" or request.remote not in ("127.0.0.1", "::1"):
            return web.json_response({"error": "Tool source editing is available in the owner’s local WebUI."}, status=403)
        if request.headers.get("Sec-Fetch-Site") != "same-origin":
            return web.json_response({"error": "Open the tool editor from the local WebUI."}, status=403)
        try:
            if request.method == "GET":
                return web.json_response(tool_workspace.read(request.query.get("path", "")))
            if request.headers.get("Origin") != f"{request.scheme}://{request.host}" or request.content_type != "application/json":
                return web.json_response({"error": "Source saves require a same-origin JSON request."}, status=403)
            body = await request.json()
            if not isinstance(body, dict) or not isinstance(body.get("path"), str) or not isinstance(body.get("source"), str):
                raise ValueError("A source path and Python source are required.")
            revision = body.get("revision")
            if revision is not None and not isinstance(revision, str):
                raise ValueError("Invalid source revision.")
            return web.json_response(tool_workspace.save(body["path"], body["source"], revision))
        except SourceConflict as error:
            return web.json_response({"error": str(error)}, status=409)
        except ValueError as error:
            return web.json_response({"error": str(error)}, status=400)
        except FileNotFoundError:
            return web.json_response({"error": "Source file not found."}, status=404)
        except OSError:
            return web.json_response({"error": "The repository source could not be accessed."}, status=500)

    async def list_skills(_request: web.Request) -> web.Response:
        items = (await asyncio.to_thread(skills_provider)) if skills_provider is not None else []
        return web.json_response({"ok": True, "skills": items, "count": len(items)})

    def _route_disabled_skill_ids(session_id: str) -> list[str]:
        db_path = getattr(store, "db_path", None) if store is not None else None
        if db_path is None:
            return []
        state_dir = Path(db_path).parent
        disabled: list[str] = []
        try:
            from .runtime_modules.skill_activation_service import (
                _global_disabled_skill_ids,
            )

            disabled.extend(_global_disabled_skill_ids(state_dir))
        except Exception:
            logger.debug("Could not read global disabled skill ids", exc_info=True)
        if session_id:
            try:
                from .routes_session_context import session_disabled_context_ids

                disabled.extend(sorted(session_disabled_context_ids(state_dir, session_id)))
            except Exception:
                logger.debug("Could not read session disabled skill ids", exc_info=True)
        return list(dict.fromkeys(disabled))

    async def list_commands(request: web.Request) -> web.Response:
        from .runtime_modules.slash_catalog import list_slash_commands

        sid = str(request.query.get("session_id") or "").strip()
        disabled_ids = await asyncio.to_thread(_route_disabled_skill_ids, sid)
        payload = await asyncio.to_thread(
            list_slash_commands,
            skills_provider=skills_provider,
            disabled_ids=disabled_ids,
        )
        return web.json_response(payload)

    async def list_importers_route(_request: web.Request) -> web.Response:
        if agent_importer is None:
            return web.json_response({"ok": True, "sources": [], "count": 0})
        return web.json_response(await asyncio.to_thread(agent_importer, {"action": "discover"}))

    async def run_importer_route(request: web.Request) -> web.Response:
        if agent_importer is None:
            return web.json_response({"ok": False, "error": "agent importer unavailable"}, status=501)
        body = await request.json()
        try:
            res = await asyncio.to_thread(
                agent_importer,
                {"action": "import", "source": str(body.get("source") or ""), "dry_run": bool(body.get("dry_run", True))},
            )
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def list_permission_rules(_request: web.Request) -> web.Response:
        rules = permission_rules_getter() if permission_rules_getter is not None else []
        return web.json_response({"ok": True, "rules": rules, "count": len(rules)})

    async def delete_permission_rule(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Permission rule removal requires owner access."}, status=403)
        if permission_rule_deleter is None:
            return web.json_response({"ok": False, "error": "permission rules unavailable"}, status=501)
        rid = request.match_info["rule_id"]
        ok = await asyncio.to_thread(permission_rule_deleter, rid)
        return web.json_response({"ok": ok, "rule_id": rid}, status=200 if ok else 404)

    async def create_permission_rule(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Permission rule creation requires owner-local access."}, status=403)
        if permission_rule_creator is None:
            return web.json_response({"ok": False, "error": "permission rules unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pattern = str(body.get("pattern") or "").strip()
        tool_name = str(body.get("tool_name") or "").strip()
        if not tool_name and ":" in pattern:
            tool_name = pattern.split(":", 1)[0].strip()
        if not tool_name:
            return web.json_response({"ok": False, "error": "tool_name or pattern is required."}, status=400)
        raw_effect = str(body.get("effect") or "allow").strip().lower()
        if raw_effect not in ("allow", "block", "deny"):
            return web.json_response({"ok": False, "error": "effect must be 'allow' or 'block'."}, status=400)
        raw_args = body.get("arguments")
        arguments = dict(raw_args) if isinstance(raw_args, Mapping) else None
        if raw_effect == "allow" and arguments and is_catastrophic_action(tool_name, arguments):
            return web.json_response({"ok": False, "error": "Catastrophic actions cannot be allowlisted."}, status=400)
        summary = str(body.get("label") if "label" in body else body.get("summary") or "").strip()
        try:
            rule = await asyncio.to_thread(
                permission_rule_creator,
                tool_name=tool_name,
                arguments=arguments,
                pattern=pattern,
                summary=summary,
                effect=raw_effect,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "rule": rule})

    async def update_permission_rule(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Permission rule updates require owner-local access."}, status=403)
        if permission_rule_updater is None:
            return web.json_response({"ok": False, "error": "permission rules unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        rid = request.match_info["rule_id"]
        kwargs: dict[str, Any] = {}
        if "pattern" in body:
            kwargs["pattern"] = str(body.get("pattern") or "")
        if "label" in body or "summary" in body:
            kwargs["summary"] = str(body.get("label") if "label" in body else body.get("summary") or "")
        if "effect" in body:
            kwargs["effect"] = str(body.get("effect") or "")
        if not kwargs:
            return web.json_response({"ok": False, "error": "Provide pattern, label, or effect to update."}, status=400)
        try:
            updated = await asyncio.to_thread(permission_rule_updater, rid, **kwargs)
        except ValueError as exc:
            msg = str(exc)
            status = 409 if "duplicate pattern" in msg else 400
            return web.json_response({"ok": False, "error": msg}, status=status)
        if updated is None:
            return web.json_response({"ok": False, "error": "rule not found", "rule_id": rid}, status=404)
        return web.json_response({"ok": True, "rule": updated})

    async def list_permission_rule_suggestions(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Approval mining requires owner-local access."}, status=403)
        if permission_rule_suggestions_getter is None:
            return web.json_response({"ok": False, "error": "permission rule suggestions unavailable"}, status=501)
        raw_min = request.query.get("min_count", "2")
        try:
            min_count = max(1, min(50, int(raw_min)))
        except ValueError:
            return web.json_response({"ok": False, "error": "min_count must be an integer."}, status=400)
        suggestions = await asyncio.to_thread(permission_rule_suggestions_getter, min_count=min_count)
        return web.json_response({
            "ok": True,
            "suggestions": suggestions,
            "count": len(suggestions),
            "min_count": min_count,
        })

    async def authorized_run_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized workflows are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        workflow = str(body.get("workflow") or "").strip()
        params = body.get("params") if isinstance(body.get("params"), Mapping) else {}
        origin = str(body.get("origin") or "owner")
        rec = await asyncio.to_thread(authorized_tasks.run_workflow, workflow, params, origin=origin)
        payload = rec.to_dict()
        status = 200 if rec.status in ("verified_success", "ambiguous_selection", "blocked_prerequisite") else (
            403 if rec.status == "denied_grant" else 404
        )
        return web.json_response(payload, status=status)

    async def authorized_grants_get(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized grants are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        return web.json_response({
            "ok": True,
            "settings": authorized_tasks.grants.get_settings().to_dict(),
            "folder_grants": [g.to_dict() for g in authorized_tasks.grants.list_folder_grants()],
        })

    async def authorized_grants_post(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized grants are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        root = str(body.get("root") or "").strip()
        ops = body.get("operations") if isinstance(body.get("operations"), list) else ["find_metadata"]
        origin = str(body.get("origin") or "owner")
        try:
            grant = await asyncio.to_thread(
                authorized_tasks.grants.grant_folder, root, operations=[str(o) for o in ops], origin=origin,
            )
            return web.json_response({"ok": True, "grant": grant.to_dict()})
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def authorized_grants_delete(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized grants are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        root = str(body.get("root") or "").strip()
        removed = await asyncio.to_thread(authorized_tasks.grants.revoke_folder, root, origin=str(body.get("origin") or "owner"))
        return web.json_response({"ok": removed, "root": root}, status=200 if removed else 404)

    async def authorized_settings_get(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized settings are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        return web.json_response({"ok": True, "settings": authorized_tasks.grants.get_settings().to_dict()})

    async def authorized_settings_put(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized settings are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            updated = await asyncio.to_thread(
                authorized_tasks.grants.update_settings,
                direct_chat=body.get("direct_chat") if "direct_chat" in body else None,
                owner_autonomy=body.get("owner_autonomy") if "owner_autonomy" in body else None,
                origin=str(body.get("origin") or "owner"),
            )
            return web.json_response({"ok": True, "settings": updated.to_dict()})
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)

    async def get_execution_mode(_request: web.Request) -> web.Response:
        if execution_mode_getter is None:
            return web.json_response({"ok": False, "error": "execution mode unavailable"}, status=501)
        return web.json_response(execution_mode_getter())

    async def put_execution_mode(request: web.Request) -> web.Response:
        if not is_authenticated_owner_session(request):
            return web.json_response({"ok": False, "error": "Execution mode change requires signed-in owner access."}, status=403)
        if execution_mode_setter is None:
            return web.json_response({"ok": False, "error": "execution mode unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if not valid_execution_choice(body):
            return web.json_response({"ok": False, "error": "Specify one autonomy_mode, a boolean elevated, and/or an auto_review object."}, status=400)
        res = execution_mode_setter(
            mode=body.get("autonomy_mode"),
            elevated=body.get("elevated"),
            auto_review=body.get("auto_review"),
        )
        if isinstance(res, dict) and res.get("ok", True) and res.get("autonomy_mode"):
            from pathlib import Path

            from .routes_helpers import STATE_DIR_KEY
            from .routes_nexus_v1 import sync_approval_mode_from_autonomy

            sdir = getattr(tool_workspace, "state_dir", None)
            if sdir is None:
                raw_sdir = request.app.get(STATE_DIR_KEY)
                if raw_sdir is None and isinstance(request.app, dict):
                    raw_sdir = request.app.get("state_dir")
                if raw_sdir is not None:
                    sdir = Path(raw_sdir)
            sync_approval_mode_from_autonomy(request.app, sdir, str(res.get("autonomy_mode")))
        return web.json_response(res, status=200 if res.get("ok", True) else 400)

    register_workspace_routes(app, tool_workspace, authorized_tasks, store=store)
    app.router.add_get("/v1/workspace/head", workspace_head)
    app.router.add_get("/v1/tools", list_tools)
    app.router.add_get("/v1/tools/catalog", tool_catalog)
    app.router.add_get("/v1/tools/source", tool_source)
    app.router.add_put("/v1/tools/source", tool_source)
    app.router.add_get("/v1/skills", list_skills)
    app.router.add_get("/v1/commands", list_commands)
    app.router.add_get("/v1/skills/importers", list_importers_route)
    app.router.add_post("/v1/skills/import", run_importer_route)
    app.router.add_get("/v1/permissions/rules", list_permission_rules)
    app.router.add_post("/v1/permissions/rules", create_permission_rule)
    app.router.add_get("/v1/permissions/rules/suggestions", list_permission_rule_suggestions)
    app.router.add_patch("/v1/permissions/rules/{rule_id}", update_permission_rule)
    app.router.add_delete("/v1/permissions/rules/{rule_id}", delete_permission_rule)
    app.router.add_post("/v1/authorized/run", authorized_run_route)
    app.router.add_get("/v1/authorized/grants", authorized_grants_get)
    app.router.add_post("/v1/authorized/grants", authorized_grants_post)
    app.router.add_delete("/v1/authorized/grants", authorized_grants_delete)
    app.router.add_get("/v1/authorized/settings", authorized_settings_get)
    app.router.add_put("/v1/authorized/settings", authorized_settings_put)
    app.router.add_get("/v1/execution-mode", get_execution_mode)
    app.router.add_put("/v1/execution-mode", put_execution_mode)


__all__ = ["register_tools_skills_routes"]

"""Optional Business APIs hosted by the Gateway."""

from __future__ import annotations

from typing import Any, Callable

from aiohttp import web

from .extensions import ExtensionRegistry


def register_business_routes(
    app: web.Application,
    *,
    extensions: ExtensionRegistry,
    store_provider: Callable[[], Any],
) -> None:
    async def team(_request: web.Request) -> web.Response:
        def load_team() -> dict[str, Any]:
            store = store_provider()
            if store is None:
                return {"ok": True, "team": [], "budgets": {}}
            return {
                "ok": True,
                "team": store.list_team(),
                "budgets": store.budget_summary(),
                "projects": [project.to_dict() for project in store.list_projects()],
            }

        return web.json_response(await extensions.perform("business", load_team, read_only=True))

    async def create_project(request: web.Request) -> web.Response:
        body = await request.json()

        def create() -> dict[str, Any] | None:
            store = store_provider()
            if store is None:
                return None
            project = store.create_project(
                name=str(body.get("name") or "New Initiative"),
                kind=str(body.get("kind") or "youtube_channel"),
                stage=str(body.get("stage") or "planning"),
                owner_role=str(body.get("owner_role") or "producer"),
                budget_usd=float(body.get("budget_usd", 50.0)),
                approval_required=bool(body.get("approval_required", True)),
                metadata=dict(body.get("metadata") or {}),
            )
            return project.to_dict()

        project = await extensions.perform("business", create, read_only=False)
        if project is None:
            return web.json_response({"ok": False, "error": "The Business add-on is unavailable."}, status=501)
        return web.json_response({"ok": True, "project": project}, status=201)

    async def record_spend(request: web.Request) -> web.Response:
        body = await request.json()

        def record() -> dict[str, Any] | None:
            store = store_provider()
            if store is None:
                return None
            ok, reason = store.record_spend(
                project_id=str(body.get("project_id") or ""),
                role_id=str(body.get("role_id") or "ops"),
                amount_usd=float(body.get("amount_usd", 0.0)),
                description=str(body.get("description") or ""),
                approved_by=str(body.get("approved_by") or ""),
            )
            return {"ok": ok, "reason": reason, "budgets": store.budget_summary()}

        result = await extensions.perform("business", record, read_only=False)
        if result is None:
            return web.json_response({"ok": False, "error": "The Business add-on is unavailable."}, status=501)
        return web.json_response(result, status=200 if result["ok"] else 403)

    app.router.add_get("/v1/business/team", team)
    app.router.add_post("/v1/business/projects", create_project)
    app.router.add_post("/v1/business/spend", record_spend)

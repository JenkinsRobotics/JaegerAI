"""Owner-local HTTP routes for G9 credential vault and masked secret requests.

Secret values are accepted on write/fulfill and stored directly in the configured
secret backend (macOS Keychain or AES-256-GCM encrypted file). Secret values are
NEVER returned by any HTTP route or published on GlobalEventBus.
"""

from __future__ import annotations

from typing import Any

from aiohttp import web

from .routes_helpers import owner_local_only, strict_json_object
from .vault import VaultService
import logging

logger = logging.getLogger(__name__)

VAULT_KEY: web.AppKey[VaultService] = web.AppKey("vault", VaultService)


def register_vault_routes(
    app: web.Application,
    *,
    vault: VaultService,
    global_bus: Any = None,
) -> None:
    def _require_owner(request: web.Request) -> web.Response | None:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Vault access is owner-local only."}, status=403)
        return None

    def _emit(event: str, payload: dict[str, Any]) -> None:
        if global_bus is not None:
            try:
                global_bus.publish(event, payload)
            except Exception:  # health: allow JH001 -- best-effort event-bus broadcast
                logger.debug("Suppressed exception", exc_info=True)

    async def list_entries(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        try:
            entries = vault.list_entries(
                kind=request.query.get("kind") or None,
                site_domain=request.query.get("site_domain") or None,
                query=request.query.get("q") or None,
                tag=request.query.get("tag") or None,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "entries": entries, "summary": vault.summary()})

    async def create_entry(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            entry = vault.create_entry(
                label=str(body.get("label") or ""),
                secrets=body.get("secrets") if isinstance(body.get("secrets"), dict) else {},
                kind=str(body.get("kind") or "login"),
                site_domain=str(body.get("site_domain") or ""),
                username=str(body.get("username") or ""),
                tags=body.get("tags") or (),
                notes=str(body.get("notes") or ""),
                entry_id=str(body.get("entry_id")).strip() if body.get("entry_id") else None,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001  # health: allow JH003 -- return 409 conflict without leaking secrets
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        _emit("vault.entry.updated", {"action": "created", "entry": entry})
        return web.json_response({"ok": True, "entry": entry}, status=201)

    async def get_entry(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        entry = vault.get_entry(request.match_info["entry_id"])
        if entry is None:
            return web.json_response({"ok": False, "error": "Vault entry not found."}, status=404)
        return web.json_response({"ok": True, "entry": entry})

    async def patch_entry(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            entry = vault.update_entry(
                request.match_info["entry_id"],
                label=body.get("label") if "label" in body else None,
                kind=body.get("kind") if "kind" in body else None,
                secrets=body.get("secrets") if "secrets" in body else None,
                site_domain=body.get("site_domain") if "site_domain" in body else None,
                username=body.get("username") if "username" in body else None,
                tags=body.get("tags") if "tags" in body else None,
                notes=body.get("notes") if "notes" in body else None,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if entry is None:
            return web.json_response({"ok": False, "error": "Vault entry not found."}, status=404)
        _emit("vault.entry.updated", {"action": "updated", "entry": entry})
        return web.json_response({"ok": True, "entry": entry})

    async def delete_entry(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        eid = request.match_info["entry_id"]
        if not vault.delete_entry(eid):
            return web.json_response({"ok": False, "error": "Vault entry not found."}, status=404)
        _emit("vault.entry.updated", {"action": "deleted", "entry_id": eid})
        return web.json_response({"ok": True, "deleted": True, "entry_id": eid})

    async def list_requests(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        try:
            limit = int(request.query.get("limit") or "100")
            requests_list = vault.list_requests(
                status=request.query.get("status") or None,
                limit=limit,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "requests": requests_list, "summary": vault.summary()})

    async def create_request(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            vreq = vault.create_request(
                label=str(body.get("label") or ""),
                kind=str(body.get("kind") or "login"),
                site_domain=str(body.get("site_domain") or ""),
                reason=str(body.get("reason") or ""),
                requested_by=str(body.get("requested_by") or "agent"),
                session_id=str(body.get("session_id") or ""),
                fields=body.get("fields") if "fields" in body else ("password",),
                expires_in_seconds=int(body.get("expires_in_seconds") or 900),
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        _emit("vault.request.created", {"request": vreq})
        return web.json_response({"ok": True, "request": vreq}, status=201)

    async def get_request(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        vreq = vault.get_request(request.match_info["request_id"])
        if vreq is None:
            return web.json_response({"ok": False, "error": "Vault request not found."}, status=404)
        return web.json_response({"ok": True, "request": vreq})

    async def fulfill_request(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            vreq, entry = vault.fulfill_request(
                request.match_info["request_id"],
                secrets=body.get("secrets") if isinstance(body.get("secrets"), dict) else {},
                username=str(body.get("username") or ""),
                label=str(body.get("label")).strip() if body.get("label") else None,
                tags=body.get("tags") or (),
                notes=str(body.get("notes") or ""),
            )
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        _emit("vault.request.fulfilled", {"request": vreq, "entry": entry})
        return web.json_response({"ok": True, "request": vreq, "entry": entry})

    async def deny_request(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            vreq = vault.deny_request(
                request.match_info["request_id"],
                note=str(body.get("note") or ""),
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if vreq is None:
            return web.json_response({"ok": False, "error": "Vault request not found."}, status=404)
        _emit("vault.request.denied", {"request": vreq})
        return web.json_response({"ok": True, "request": vreq})

    async def list_audit(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        try:
            limit = int(request.query.get("limit") or "50")
        except ValueError:
            return web.json_response({"ok": False, "error": "limit must be an integer."}, status=400)
        return web.json_response({"ok": True, "events": vault.list_audit(limit=limit)})

    app.router.add_get("/v1/vault/entries", list_entries)
    app.router.add_post("/v1/vault/entries", create_entry)
    app.router.add_get("/v1/vault/entries/{entry_id}", get_entry)
    app.router.add_patch("/v1/vault/entries/{entry_id}", patch_entry)
    app.router.add_delete("/v1/vault/entries/{entry_id}", delete_entry)
    app.router.add_get("/v1/vault/requests", list_requests)
    app.router.add_post("/v1/vault/requests", create_request)
    app.router.add_get("/v1/vault/requests/{request_id}", get_request)
    app.router.add_post("/v1/vault/requests/{request_id}/fulfill", fulfill_request)
    app.router.add_post("/v1/vault/requests/{request_id}/deny", deny_request)
    app.router.add_get("/v1/vault/audit", list_audit)

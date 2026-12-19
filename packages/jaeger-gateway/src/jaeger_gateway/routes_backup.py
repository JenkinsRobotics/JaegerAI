"""Owner-local aiohttp routes for atomic SQLite backup, verification, prune, and restore (P1-4 / M7).

Exposes owner-local operations over SqliteBackupManager:
- Listing discovered SQLite databases and backup snapshots
- Inspecting a single backup manifest
- Creating an online WAL-safe atomic backup snapshot
- Verifying SHA-256 digests and SQLite PRAGMA integrity_check
- Restoring a verified snapshot into state_dir with pre-restore safety backup
- Pruning older snapshots with keep_last and pinned label retention
"""

from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from jaeger_memory.backup import BackupError, SqliteBackupManager

from .routes_helpers import emit_global, optional_json_body, owner_local_only

BACKUP_MANAGER_KEY: web.AppKey[SqliteBackupManager] = web.AppKey("backup_manager", SqliteBackupManager)

_NOT_FOUND_CODES = frozenset({"not_found"})
_CONFLICT_CODES = frozenset({"no_databases", "corrupt_backup", "corrupt_manifest", "integrity_failed"})
_BAD_REQUEST_CODES = frozenset({"invalid_backup_id", "invalid_path", "invalid_source", "invalid_argument"})


def _error_status(code: str) -> int:
    if code in _NOT_FOUND_CODES:
        return 404
    if code in _CONFLICT_CODES:
        return 409
    if code in _BAD_REQUEST_CODES:
        return 400
    return 400


def _backup_error_response(exc: BackupError) -> web.Response:
    return web.json_response(
        {"ok": False, "code": exc.code, "error": str(exc)},
        status=_error_status(exc.code),
    )


def _discover_database_summaries(manager: SqliteBackupManager) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for db_path in manager.discover_databases():
        rel_path = db_path.resolve().relative_to(manager.state_dir).as_posix()
        try:
            size_bytes = db_path.stat().st_size
        except OSError:
            size_bytes = 0
        summaries.append({"rel_path": rel_path, "size_bytes": size_bytes})
    return summaries


def _register_backup_read_routes(app: web.Application, backup_manager: SqliteBackupManager) -> None:
    async def list_backups(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "SQLite backups are owner-local only."}, status=403)
        raw_limit = request.query.get("limit", "50")
        try:
            limit = max(1, min(200, int(raw_limit)))
        except ValueError:
            return web.json_response({"ok": False, "error": "limit must be an integer."}, status=400)
        try:
            manifests, discovered = await asyncio.gather(
                asyncio.to_thread(backup_manager.list_backups),
                asyncio.to_thread(_discover_database_summaries, backup_manager),
            )
        except BackupError as exc:
            return _backup_error_response(exc)
        return web.json_response(
            {
                "ok": True,
                "state_dir": str(backup_manager.state_dir),
                "backup_root": str(backup_manager.backup_root),
                "discovered_databases": discovered,
                "total": len(manifests),
                "total_bytes": sum(m.total_bytes for m in manifests),
                "backups": [m.to_dict() for m in manifests[:limit]],
            }
        )

    async def get_backup(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "SQLite backups are owner-local only."}, status=403)
        backup_id = request.match_info["backup_id"]
        try:
            manifest = await asyncio.to_thread(backup_manager.get_backup, backup_id)
        except BackupError as exc:
            return _backup_error_response(exc)
        return web.json_response({"ok": True, "backup": manifest.to_dict()})

    app.router.add_get("/v1/system/backups", list_backups)
    app.router.add_get("/v1/system/backups/{backup_id}", get_backup)


def _register_backup_write_routes(
    app: web.Application,
    backup_manager: SqliteBackupManager,
    global_bus: Any = None,
) -> None:
    async def post_create_backup(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Creating SQLite backups is owner-local only."}, status=403)
        body = await optional_json_body(request)
        label = str(body.get("label") or "").strip()
        verify = bool(body.get("verify", True))
        raw_include = body.get("include_paths")
        include_paths: list[str] | None = None
        if raw_include is not None:
            if not isinstance(raw_include, list) or not all(isinstance(p, str) for p in raw_include):
                return web.json_response(
                    {"ok": False, "code": "invalid_argument", "error": "include_paths must be a list of strings."},
                    status=400,
                )
            include_paths = raw_include
        try:
            manifest = await asyncio.to_thread(
                backup_manager.create_backup,
                label=label,
                include_paths=include_paths,
                verify=verify,
            )
        except BackupError as exc:
            return _backup_error_response(exc)
        payload = {"ok": True, "backup": manifest.to_dict()}
        emit_global(global_bus, "system.backup_created", payload)
        return web.json_response(payload, status=201)

    async def post_verify_backup(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Verifying SQLite backups is owner-local only."}, status=403)
        backup_id = request.match_info["backup_id"]
        body = await optional_json_body(request)
        full = bool(body.get("full", True))
        try:
            report = await asyncio.to_thread(backup_manager.verify_backup, backup_id, full=full)
        except BackupError as exc:
            return _backup_error_response(exc)
        payload = {"ok": True, "valid": report.ok, "verification": report.to_dict()}
        emit_global(global_bus, "system.backup_verified", payload)
        return web.json_response(payload)

    async def post_restore_backup(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Restoring SQLite backups is owner-local only."}, status=403)
        backup_id = request.match_info["backup_id"]
        body = await optional_json_body(request)
        if body.get("confirm") is not True:
            return web.json_response(
                {
                    "ok": False,
                    "code": "confirmation_required",
                    "error": "Restoring state databases requires explicit confirm=true.",
                },
                status=400,
            )
        create_safety_backup = bool(body.get("create_safety_backup", True))
        verify_first = bool(body.get("verify_first", True))
        try:
            report = await asyncio.to_thread(
                backup_manager.restore_backup,
                backup_id,
                create_safety_backup=create_safety_backup,
                verify_first=verify_first,
            )
        except BackupError as exc:
            return _backup_error_response(exc)
        payload = {"ok": True, "restore": report.to_dict()}
        emit_global(global_bus, "system.backup_restored", payload)
        return web.json_response(payload)

    async def post_prune_backups(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Pruning SQLite backups is owner-local only."}, status=403)
        body = await optional_json_body(request)
        raw_keep = body.get("keep_last", 10)
        if isinstance(raw_keep, bool):
            return web.json_response(
                {"ok": False, "code": "invalid_argument", "error": "keep_last must be an integer >= 0."},
                status=400,
            )
        try:
            keep_last = int(raw_keep)
        except (TypeError, ValueError):
            return web.json_response(
                {"ok": False, "code": "invalid_argument", "error": "keep_last must be an integer >= 0."},
                status=400,
            )
        raw_labels = body.get("keep_labels", [])
        if not isinstance(raw_labels, list) or not all(isinstance(lbl, str) for lbl in raw_labels):
            return web.json_response(
                {"ok": False, "code": "invalid_argument", "error": "keep_labels must be a list of strings."},
                status=400,
            )
        try:
            report = await asyncio.to_thread(
                backup_manager.prune_backups,
                keep_last=keep_last,
                keep_labels=raw_labels,
            )
        except BackupError as exc:
            return _backup_error_response(exc)
        payload = {"ok": True, "prune": report.to_dict()}
        emit_global(global_bus, "system.backups_pruned", payload)
        return web.json_response(payload)

    app.router.add_post("/v1/system/backups", post_create_backup)
    app.router.add_post("/v1/system/backups/prune", post_prune_backups)
    app.router.add_post("/v1/system/backups/{backup_id}/verify", post_verify_backup)
    app.router.add_post("/v1/system/backups/{backup_id}/restore", post_restore_backup)


def register_backup_routes(
    app: web.Application,
    *,
    backup_manager: SqliteBackupManager,
    global_bus: Any = None,
) -> None:
    """Register owner-local /v1/system/backups* routes."""
    app[BACKUP_MANAGER_KEY] = backup_manager
    _register_backup_read_routes(app, backup_manager)
    _register_backup_write_routes(app, backup_manager, global_bus=global_bus)


__all__ = ["BACKUP_MANAGER_KEY", "register_backup_routes"]

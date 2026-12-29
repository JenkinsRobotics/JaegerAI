"""Owner-local aiohttp routes for WorktreePool lifecycle inspection and control (P1-6).

Exposes inspection and owner-local operations over the unified WorktreePool:
- Listing and filtering leases + per-state summary counts
- Single lease inspection with optional working-tree diff
- Crash-safe synthetic snapshot and restore
- Merge-back (cherry-pick, apply-patch, rebase) with conflict status
- Lock-aware lease release and idle/cap garbage collection
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from aiohttp import web

from jaeger_tools.worktree_pool import (
    VALID_MERGE_STRATEGIES,
    VALID_STATES,
    WorktreePool,
    WorktreePoolError,
)

from .routes_helpers import emit_global, optional_json_body, owner_local_only

WORKTREE_POOL_KEY: web.AppKey[WorktreePool] = web.AppKey("worktree_pool", WorktreePool)

_NOT_FOUND_CODES = frozenset({"lease_not_found", "snapshot_not_found"})
_CONFLICT_CODES = frozenset({"insufficient_disk", "missing_worktree", "invalid_head"})
_BAD_REQUEST_CODES = frozenset({"invalid_state", "invalid_strategy", "invalid_owner"})


def _error_status(code: str) -> int:
    if code in _NOT_FOUND_CODES:
        return 404
    if code in _CONFLICT_CODES:
        return 409
    if code in _BAD_REQUEST_CODES:
        return 400
    return 400


def _pool_error_response(exc: WorktreePoolError) -> web.Response:
    return web.json_response(
        {"ok": False, "code": exc.code, "error": str(exc)},
        status=_error_status(exc.code),
    )


def register_worktree_pool_routes(
    app: web.Application,
    *,
    worktree_pool: WorktreePool,
    global_bus: Any = None,
) -> None:
    """Register owner-local /v1/system/worktrees* routes."""
    app[WORKTREE_POOL_KEY] = worktree_pool

    async def list_worktrees(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Worktree pool is owner-local only."}, status=403)
        state = request.query.get("state") or None
        if state is not None and state not in VALID_STATES:
            return web.json_response(
                {"ok": False, "error": f"Invalid state {state!r}; expected one of {sorted(VALID_STATES)}."},
                status=400,
            )
        repo = request.query.get("repo") or None
        raw_limit = request.query.get("limit", "100")
        try:
            limit = max(1, min(200, int(raw_limit)))
        except ValueError:
            return web.json_response({"ok": False, "error": "limit must be an integer."}, status=400)
        try:
            all_leases = await asyncio.to_thread(worktree_pool.list_leases, repo=repo, state=None)
            filtered = all_leases if state is None else [lease for lease in all_leases if lease.state == state]
        except WorktreePoolError as exc:
            return _pool_error_response(exc)
        counts = {s: 0 for s in sorted(VALID_STATES)}
        for lease in all_leases:
            counts[lease.state] = counts.get(lease.state, 0) + 1
        return web.json_response(
            {
                "ok": True,
                "base_dir": str(worktree_pool.base_dir),
                "db_path": str(worktree_pool.db_path),
                "total": len(all_leases),
                "counts": counts,
                "leases": [lease.to_dict() for lease in filtered[:limit]],
            }
        )

    async def get_worktree(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Worktree pool is owner-local only."}, status=403)
        lease_id = request.match_info["lease_id"]
        lease = await asyncio.to_thread(worktree_pool.get, lease_id)
        if lease is None:
            return web.json_response(
                {"ok": False, "code": "lease_not_found", "error": f"Unknown worktree lease: {lease_id}"},
                status=404,
            )
        payload: dict[str, Any] = {"ok": True, "lease": lease.to_dict()}
        include_diff = request.query.get("include_diff", "").lower() in {"1", "true", "yes"}
        if include_diff:
            raw_max = request.query.get("max_chars", "16000")
            try:
                max_chars = max(256, min(200000, int(raw_max)))
            except ValueError:
                return web.json_response({"ok": False, "error": "max_chars must be an integer."}, status=400)
            try:
                payload["diff"] = await asyncio.to_thread(worktree_pool.diff, lease_id, max_chars=max_chars)
            except WorktreePoolError as exc:
                return _pool_error_response(exc)
        return web.json_response(payload)

    async def post_worktree_snapshot(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Worktree snapshot is owner-local only."}, status=403)
        lease_id = request.match_info["lease_id"]
        body = await optional_json_body(request)
        message = str(body.get("message") or "").strip() or None
        try:
            ref = await asyncio.to_thread(worktree_pool.snapshot, lease_id, message=message)
            lease = await asyncio.to_thread(worktree_pool.get, lease_id)
        except WorktreePoolError as exc:
            return _pool_error_response(exc)
        payload = {
            "ok": True,
            "lease_id": lease_id,
            "snapshot_ref": ref,
            "lease": lease.to_dict() if lease is not None else None,
        }
        emit_global(global_bus, "system.worktree_snapshot", payload)
        return web.json_response(payload)

    async def post_worktree_restore(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Worktree restore is owner-local only."}, status=403)
        lease_id = request.match_info["lease_id"]
        body = await optional_json_body(request)
        owner_run = str(body.get("owner_run") or "").strip() or None
        try:
            lease = await asyncio.to_thread(worktree_pool.restore, lease_id, owner_run=owner_run)
        except WorktreePoolError as exc:
            return _pool_error_response(exc)
        payload = {"ok": True, "lease": lease.to_dict()}
        emit_global(global_bus, "system.worktree_restored", payload)
        return web.json_response(payload)

    async def post_worktree_merge_back(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Worktree merge-back is owner-local only."}, status=403)
        lease_id = request.match_info["lease_id"]
        body = await optional_json_body(request)
        strategy = str(body.get("strategy") or "cherry-pick").strip()
        if strategy not in VALID_MERGE_STRATEGIES:
            return web.json_response(
                {
                    "ok": False,
                    "code": "invalid_strategy",
                    "error": f"Invalid strategy {strategy!r}; expected one of {sorted(VALID_MERGE_STRATEGIES)}.",
                },
                status=400,
            )
        target_ref = str(body.get("target_ref") or "").strip() or None
        try:
            result = await asyncio.to_thread(
                worktree_pool.merge_back, lease_id, strategy=strategy, target_ref=target_ref
            )
            lease = await asyncio.to_thread(worktree_pool.get, lease_id)
        except WorktreePoolError as exc:
            return _pool_error_response(exc)
        payload = {
            "ok": result.ok,
            "result": result.to_dict(),
            "lease": lease.to_dict() if lease is not None else None,
        }
        emit_global(global_bus, "system.worktree_merged", payload)
        return web.json_response(payload, status=200 if result.ok else 409)

    async def post_worktree_release(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Worktree release is owner-local only."}, status=403)
        lease_id = request.match_info["lease_id"]
        body = await optional_json_body(request)
        discard = bool(body.get("discard", False))
        delete_branch = bool(body.get("delete_branch", False))
        try:
            outcome = await asyncio.to_thread(
                worktree_pool.release, lease_id, discard=discard, delete_branch=delete_branch
            )
            lease = await asyncio.to_thread(worktree_pool.get, lease_id)
        except WorktreePoolError as exc:
            return _pool_error_response(exc)
        payload = {
            "ok": True,
            "outcome": outcome.to_dict(),
            "lease": lease.to_dict() if lease is not None else None,
        }
        emit_global(global_bus, "system.worktree_released", payload)
        return web.json_response(payload)

    async def post_worktree_gc(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Worktree GC is owner-local only."}, status=403)
        body = await optional_json_body(request)
        raw_idle = body.get("idle_days", 7.0)
        raw_keep = body.get("keep_max", 100)
        try:
            idle_days = max(0.0, float(raw_idle))
            keep_max = max(0, int(raw_keep))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "idle_days must be a number and keep_max an integer."}, status=400)
        try:
            removed = await asyncio.to_thread(worktree_pool.gc, idle_days=idle_days, keep_max=keep_max)
        except WorktreePoolError as exc:
            return _pool_error_response(exc)
        payload = {"ok": True, "removed_ids": removed, "removed_count": len(removed)}
        emit_global(global_bus, "system.worktree_gc", payload)
        return web.json_response(payload)

    async def post_worktree_acquire(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Worktree creation is owner-local only."}, status=403)
        body = await optional_json_body(request)
        raw_repo = str(body.get("repo") or "").strip()
        if not raw_repo:
            return web.json_response({"ok": False, "error": "repo path is required."}, status=400)
        owner_run = str(body.get("session_id") or body.get("owner_run") or "owner-chat").strip() or "owner-chat"
        base_ref = str(body.get("base_ref") or "HEAD").strip() or "HEAD"
        raw_name = str(body.get("name") or "").strip() or None
        try:
            lease = await asyncio.to_thread(
                worktree_pool.acquire,
                Path(raw_repo).expanduser().resolve(),
                owner_run=owner_run,
                base_ref=base_ref,
                name=raw_name,
            )
        except WorktreePoolError as exc:
            return _pool_error_response(exc)
        payload = {"ok": True, "lease": lease.to_dict()}
        emit_global(global_bus, "system.worktree_acquired", payload)
        return web.json_response(payload, status=201)

    app.router.add_get("/v1/system/worktrees", list_worktrees)
    app.router.add_post("/v1/system/worktrees", post_worktree_acquire)
    app.router.add_post("/v1/system/worktrees/gc", post_worktree_gc)
    app.router.add_get("/v1/system/worktrees/{lease_id}", get_worktree)
    app.router.add_post("/v1/system/worktrees/{lease_id}/snapshot", post_worktree_snapshot)
    app.router.add_post("/v1/system/worktrees/{lease_id}/restore", post_worktree_restore)
    app.router.add_post("/v1/system/worktrees/{lease_id}/merge-back", post_worktree_merge_back)
    app.router.add_post("/v1/system/worktrees/{lease_id}/release", post_worktree_release)


__all__ = ["WORKTREE_POOL_KEY", "register_worktree_pool_routes"]

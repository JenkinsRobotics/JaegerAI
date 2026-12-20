"""Safe local git review operations for the Jaeger phone bridge (no push, PR, branch, or master merge)."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .phone_api_state import json_error, no_store_json, read_json_object


def _run_git(root: Path, args: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _sanitize_rel_paths(root: Path, raw_paths: Any) -> list[str]:
    if isinstance(raw_paths, str):
        raw_paths = [raw_paths]
    if not isinstance(raw_paths, list):
        return []
    base = root.resolve()
    out: list[str] = []
    for item in raw_paths:
        rel = str(item or "").strip()
        if not rel or rel.startswith("-") or rel in (".", "*", "/*"):
            continue
        target = (base / rel).resolve()
        if target != base and base not in target.parents:
            continue
        out.append(str(target.relative_to(base)))
    return out


def register_phone_git_review_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    workspace_root: Path | None,
) -> None:
    """Register safe local git review routes; keep push/PR/branch-switch/worktree mutations blocked."""
    root = (workspace_root or Path.cwd()).resolve()

    async def git_stage(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        paths = _sanitize_rel_paths(root, body.get("paths") or body.get("path"))
        if not paths:
            return json_error(400, "At least one valid workspace-relative path is required.")
        rc, out, err = await asyncio.to_thread(_run_git, root, ["add", "--", *paths])
        if rc != 0:
            return json_error(400, err.strip() or "git add failed.")
        return no_store_json({"ok": True, "staged": paths, "output": out.strip(), "backend": "jaeger"})

    async def git_unstage(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        paths = _sanitize_rel_paths(root, body.get("paths") or body.get("path"))
        if not paths:
            return json_error(400, "At least one valid workspace-relative path is required.")
        rc, out, err = await asyncio.to_thread(_run_git, root, ["reset", "HEAD", "--", *paths])
        if rc != 0:
            return json_error(400, err.strip() or "git reset failed.")
        return no_store_json({"ok": True, "unstaged": paths, "output": out.strip(), "backend": "jaeger"})

    async def git_revert(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        paths = _sanitize_rel_paths(root, body.get("paths") or body.get("path"))
        if not paths:
            return json_error(400, "Explicit workspace-relative path(s) required for revert.")
        rc, out, err = await asyncio.to_thread(_run_git, root, ["checkout", "--", *paths])
        if rc != 0:
            return json_error(400, err.strip() or "git checkout failed.")
        return no_store_json({"ok": True, "reverted": paths, "output": out.strip(), "backend": "jaeger"})

    async def git_commit(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        message = str(body.get("message") or "").strip()
        if not message:
            return json_error(400, "Commit message is required.")
        rc_b, branch_out, _ = await asyncio.to_thread(_run_git, root, ["rev-parse", "--abbrev-ref", "HEAD"])
        if rc_b == 0 and branch_out.strip() in ("master", "main"):
            return no_store_json(
                {"detail": "Direct commits to master/main are blocked by Jaeger phone bridge safety policy.", "reason": "branch_policy", "backend": "jaeger"},
                status=403,
            )
        rc, out, err = await asyncio.to_thread(_run_git, root, ["commit", "-m", message])
        if rc != 0:
            return json_error(400, err.strip() or out.strip() or "git commit failed.")
        _, sha, _ = await asyncio.to_thread(_run_git, root, ["rev-parse", "HEAD"])
        return no_store_json({"ok": True, "commit": sha.strip(), "output": out.strip(), "backend": "jaeger"})

    async def git_policy_blocked(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {
                "detail": "Remote push, PR creation, branch switching, and worktree mutations are disabled by repository safety policy on the phone bridge.",
                "reason": "git_policy_blocked",
                "backend": "jaeger",
            },
            status=403,
        )

    app.router.add_post("/api/git/review/stage", git_stage)
    app.router.add_post("/api/git/review/unstage", git_unstage)
    app.router.add_post("/api/git/review/revert", git_revert)
    app.router.add_post("/api/git/review/commit", git_commit)
    app.router.add_post("/api/git/review/push", git_policy_blocked)
    app.router.add_post("/api/git/review/create-pr", git_policy_blocked)
    app.router.add_post("/api/git/branch/switch", git_policy_blocked)
    app.router.add_post("/api/git/worktree/add", git_policy_blocked)
    app.router.add_post("/api/git/worktree/remove", git_policy_blocked)

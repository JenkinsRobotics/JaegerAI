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

    async def git_branch_switch(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        branch = str(body.get("branch") or "").strip()
        if not branch or branch.startswith("-"):
            return json_error(400, "Valid local branch name is required.")
        if branch in ("master", "main"):
            return no_store_json({"detail": "Switching to master/main is blocked by repository safety policy.", "reason": "branch_policy", "backend": "jaeger"}, status=403)
        rc_s, st_out, _ = await asyncio.to_thread(_run_git, root, ["status", "--porcelain", "-uno"])
        if rc_s != 0 or st_out.strip():
            return json_error(409, "Working tree has uncommitted changes; commit or stash before switching branches.")
        rc_ref, _, _ = await asyncio.to_thread(_run_git, root, ["show-ref", "--verify", f"refs/heads/{branch}"])
        if rc_ref != 0:
            return json_error(404, f"Local branch '{branch}' does not exist (creating new branches is disabled).")
        rc, out, err = await asyncio.to_thread(_run_git, root, ["checkout", branch])
        if rc != 0:
            return json_error(400, err.strip() or "git checkout failed.")
        return no_store_json({"ok": True, "branch": branch, "output": out.strip(), "backend": "jaeger"})

    async def git_worktree_add(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or body.get("path") or "").strip()
        branch = str(body.get("branch") or "").strip()
        if not name or "/" in name or chr(92) in name or name.startswith("."):
            return json_error(400, "Simple worktree directory name is required.")
        if not branch or branch in ("master", "main") or branch.startswith("-"):
            return no_store_json({"detail": "A valid non-master local branch is required.", "reason": "branch_policy", "backend": "jaeger"}, status=403)
        wt_dir = (root / ".worktrees" / name).resolve()
        wt_parent = (root / ".worktrees").resolve()
        if wt_parent not in wt_dir.parents:
            return json_error(403, "Worktree path outside workspace .worktrees/ is forbidden.")
        wt_parent.mkdir(parents=True, exist_ok=True)
        rc, out, err = await asyncio.to_thread(_run_git, root, ["worktree", "add", str(wt_dir), branch])
        if rc != 0:
            return json_error(400, err.strip() or "git worktree add failed.")
        return no_store_json({"ok": True, "path": str(wt_dir), "branch": branch, "output": out.strip(), "backend": "jaeger"}, status=201)

    async def git_worktree_remove(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or body.get("path") or "").strip()
        if not name or "/" in name or chr(92) in name or name.startswith("."):
            return json_error(400, "Simple worktree directory name is required.")
        wt_dir = (root / ".worktrees" / name).resolve()
        wt_parent = (root / ".worktrees").resolve()
        if wt_parent not in wt_dir.parents or not wt_dir.exists():
            return json_error(404, f"Worktree '{name}' not found under .worktrees/.")
        rc, out, err = await asyncio.to_thread(_run_git, root, ["worktree", "remove", str(wt_dir)])
        if rc != 0:
            return json_error(409, err.strip() or "git worktree remove refused (uncommitted changes or busy).")
        return no_store_json({"ok": True, "removed": str(wt_dir), "output": out.strip(), "backend": "jaeger"})

    async def git_policy_blocked(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {
                "detail": "Remote push and PR creation are disabled by repository safety policy on the phone bridge.",
                "reason": "git_policy_blocked",
                "backend": "jaeger",
            },
            status=403,
        )

    app.router.add_post("/api/git/review/stage", git_stage)
    app.router.add_post("/api/git/review/unstage", git_unstage)
    app.router.add_post("/api/git/review/revert", git_revert)
    app.router.add_post("/api/git/review/commit", git_commit)
    app.router.add_post("/api/git/branch/switch", git_branch_switch)
    app.router.add_post("/api/git/worktree/add", git_worktree_add)
    app.router.add_post("/api/git/worktree/remove", git_worktree_remove)
    app.router.add_post("/api/git/review/push", git_policy_blocked)
    app.router.add_post("/api/git/review/create-pr", git_policy_blocked)

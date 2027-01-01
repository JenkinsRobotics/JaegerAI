"""Built-in production toolset registered cleanly onto any standalone ToolRegistry.

All tools respect PolicyPort + SandboxPort gating and zero upward dependencies:
- Filesystem: read_file, write_file, edit_file (lint-guarded), apply_patch, search_files, glob, repo_map
- Shell: policy + Seatbelt-sandboxed shell
- Web: bounded web_fetch
- Offload: search_offloaded_output (ReDoS-safe regex search)
- Meta: list_tools, describe_tool
- Memory & Workflows: memory_remember, memory_recall, workflow_create, workflow_status, workflow_checkpoint
- macOS (Darwin): list_mailboxes, list_mail, batch_move_mail
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os

logger = logging.getLogger(__name__)
import platform
import re
import socket
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path
from typing import Any

from jaeger_contracts import AutonomyMode, SandboxProfile, ToolResult

from .arg_coercion import extract_tool_call
from .editors import ApplyPatchEditor, SearchReplaceEditor, lint_guarded_edit
from .file_changes import change_snapshot, file_change, write_text_file
from .fs_search import glob_files, read_file_paged, search_files_in_root
from .process_evidence import process_receipt
from .process_feedback import failed_process
from .registry import ToolRegistry, ToolSpec, _tool_session, bind_tool_session, run_tool_command, workspace_shell_env
from .repomap import build_repo_map
from .web_search import web_search as run_web_search

_WIN_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
from .builtins_bridge import _tool_schemas, register_progressive_tool_bridge
_DEFAULT_URLOPEN = urllib.request.urlopen


def _is_non_public_ip(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.strip("[]"))
    except ValueError as exc:
        logger.debug("_is_non_public_ip: suppressed %s: %s", type(exc).__name__, exc)
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def _validate_public_http_url(url: str) -> str:
    clean = str(url or "").strip()
    parsed = urlsplit(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("url must start with http:// or https://")
    if parsed.username or parsed.password:
        raise ValueError("URLs with embedded credentials are not permitted.")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost", "0.0.0.0", "metadata.google.internal") or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError(f"Blocked local or internal host: {host or clean}")
    if _is_non_public_ip(host):
        raise ValueError(f"Blocked non-public IP address: {host}")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        infos = []
    for _fam, _type, _proto, _canon, sockaddr in infos:
        if sockaddr and _is_non_public_ip(str(sockaddr[0])):
            raise ValueError(f"Blocked host resolving to non-public IP: {host}")
    return clean


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        _validate_public_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_SAFE_WEB_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


def _safe_resolve(
    workspace: Path,
    raw_path: str,
    *,
    extra_read_roots: tuple[Path, ...] = (),
    allow_outside_workspace: bool = False,
) -> Path:
    clean_raw = str(raw_path or "").strip()
    if os.name != "nt" and _WIN_DRIVE_PATH_RE.match(clean_raw):
        raise ValueError(
            f"Windows path {clean_raw!r} cannot be resolved locally on {platform.system()}; "
            "use remote_exec to read or write files on a Windows SSH host."
        )
    p = Path(clean_raw).expanduser()
    resolved = p.resolve() if p.is_absolute() else (workspace / p).resolve()
    if allow_outside_workspace:
        return resolved
    allowed = (workspace.resolve(), *(r.expanduser().resolve() for r in extra_read_roots))
    if any(resolved == root or root in resolved.parents for root in allowed):
        return resolved
    raise PermissionError(f"Path {raw_path!r} escapes allowed workspace roots")


def _first_arg(args: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        val = args.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def register_builtin_tools(
    registry: ToolRegistry,
    *,
    workspace: Path,
    memory: Any = None,
    workflows: Any = None,
    extra_read_roots: tuple[Path, ...] = (),
    include_macos: bool = True,
    include_process_tools: bool = True,
    allow_network: bool = False,
    shell_timeout_s: float = 45.0,
    read_only_subpaths: tuple[Path, ...] = (),
) -> list[str]:
    """Register the complete built-in modular engineering & personal assistant toolset."""
    ws = workspace.expanduser().resolve()
    registered: list[str] = []

    def _write_target(raw: str) -> Path:
        target = _safe_resolve(ws, raw, extra_read_roots=_extra_writable(), allow_outside_workspace=_full_access())
        if any(target.is_relative_to(path) or target.is_relative_to(path.resolve()) for path in read_only_subpaths):
            raise PermissionError("Protected input. Preserve it and correct the implementation instead.")
        return target

    def _add(spec: ToolSpec) -> None:
        registry.register(spec)
        registered.append(spec.name)

    # 1. Shell (Policy + Seatbelt/Elevated sandbox gated)
    if include_process_tools:
        registry.register_shell_tool(allow_network=allow_network, timeout_s=shell_timeout_s)
        registered.append("shell")

    def _full_access() -> bool:
        from .registry import is_direct_owner_order, is_owner_approved_call

        restricted = bool(
            getattr(getattr(registry, "_sandbox", None), "workspace_only", False)
            or (getattr(registry, "_proposal_context", None) or {}).get("workspace_only")
        )
        if restricted:
            return False
        mode = getattr(registry, "_autonomy_mode", None)
        if mode == AutonomyMode.FULL_ACCESS or is_owner_approved_call():
            return True
        is_bot_child = bool((getattr(registry, "_proposal_context", None) or {}).get("bot_id"))
        return (not is_bot_child) and mode != AutonomyMode.ASK_ON_WRITE and is_direct_owner_order()

    def _extra_writable() -> tuple[Path, ...]:
        return tuple(getattr(registry, "_extra_writable_roots", ()) or ())

    # 2. read_file (paged line reader with line header & byte cap)
    def _read_file(args: Mapping[str, Any]) -> ToolResult:
        raw = _first_arg(args, "path", "file_path", "TargetFile")
        if not raw:
            return ToolResult("read_file", False, error="path is required")
        target = _safe_resolve(
            ws,
            raw,
            extra_read_roots=(*extra_read_roots, *_extra_writable()),
            allow_outside_workspace=_full_access(),
        )
        return read_file_paged(
            target,
            raw,
            offset=int(args.get("offset") or 1),
            limit=int(args.get("limit") or 800),
        )

    _add(ToolSpec(
        name="read_file",
        description="Read a file with line numbers and paging (offset/limit). Supports workspace paths, attached uploads, and any host path in full_access mode.",
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "offset": {"type": "integer"},
                "limit": {"type": "integer"},
            },
            "required": ["path"],
        },
        handler=_read_file,
        tier="read_only",
        read_only=True,
        tags=("file", "read", "code"),
    ))

    # 3. write_file
    def _write_file(args: Mapping[str, Any]) -> ToolResult:
        raw = _first_arg(args, "path", "file_path", "TargetFile")
        if not raw:
            return ToolResult("write_file", False, error="path is required")
        supplied = args.get("content", args.get("text"))
        if supplied is None:
            return ToolResult("write_file", False, error="content is required")
        content = str(supplied)
        target = _write_target(raw)
        return write_text_file(target, ws, content, owner=_tool_session.get())

    _add(ToolSpec(
        name="write_file",
        description="Create or overwrite a file (workspace path, or any non-secret host path in full_access mode).",
        schema={
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
        handler=_write_file,
        tier="write_local",
        read_only=False,
        tags=("file", "write", "create"),
    ))

    # 4. edit_file (Aider SearchReplaceEditor + SWE-agent lint-guarded auto-rollback)
    def _edit_file(args: Mapping[str, Any]) -> ToolResult:
        raw = _first_arg(args, "path", "file_path", "TargetFile")
        if not raw:
            return ToolResult("edit_file", False, error="path is required")
        target = _write_target(raw)
        diff_root = ws if (ws in target.parents or target == ws) else target.parent
        before = change_snapshot(target, diff_root)
        edit_payload = dict(args)
        outcome = lint_guarded_edit(
            target,
            SearchReplaceEditor(),
            edit_payload,
            workspace=diff_root,
            owner=_tool_session.get(),
        )
        meta = file_change(target, diff_root, before) if outcome.ok else {}
        out_text = outcome.message if outcome.ok else ""
        if outcome.ok:
            diff_str = str((meta.get("file_change") or {}).get("diff") or "").strip()
            if diff_str:
                snippet = diff_str[:2500] + ("\n... [diff truncated]" if len(diff_str) > 2500 else "")
                out_text = f"{out_text}\n```diff\n{snippet}\n```"
        return ToolResult("edit_file", outcome.ok, output=out_text,
                          error=None if outcome.ok else outcome.message,
                          metadata=meta)

    _add(ToolSpec(
        name="edit_file",
        description="Supply path, target (exact existing text) and replacement (new text), or path and edits with both fields per edit. Rejected edits leave the original intact.",
        schema=SearchReplaceEditor.schema(),
        handler=_edit_file,
        tier="write_local",
        read_only=False,
        tags=("file", "edit", "patch"),
    ))

    # 5. apply_patch (Codex 4-tier seek_sequence + lint rollback)
    def _apply_patch(args: Mapping[str, Any]) -> ToolResult:
        raw = _first_arg(args, "path", "file_path", "TargetFile")
        if not raw:
            return ToolResult("apply_patch", False, error="path is required")
        target = _write_target(raw)
        before = change_snapshot(target, ws)
        outcome = lint_guarded_edit(
            target,
            ApplyPatchEditor(),
            {"patch": str(args.get("patch") or "")},
            workspace=ws if ws in target.parents or target == ws else target.parent,
            owner=_tool_session.get(),
        )
        return ToolResult("apply_patch", outcome.ok, output=outcome.message if outcome.ok else "",
                          error=None if outcome.ok else outcome.message,
                          metadata=file_change(target, ws, before) if outcome.ok else {})

    _add(ToolSpec(
        name="apply_patch",
        description="Apply a unified diff or SEARCH/REPLACE patch to a file (workspace or any non-secret host repo in full_access mode).",
        schema={
            "type": "object",
            "properties": {"path": {"type": "string"}, "patch": {"type": "string"}},
            "required": ["path", "patch"],
        },
        handler=_apply_patch,
        tier="write_local",
        read_only=False,
        tags=("patch", "diff", "edit"),
    ))

    # 5b. Live multi-language code diagnostics (AST + pyright/ruff/tsc/swiftc/cargo/go vet)
    def _code_diagnostics(args: Mapping[str, Any]) -> ToolResult:
        from .diagnostics import diagnose_file

        raw = str(args.get("path") or "").strip()
        if not raw:
            return ToolResult("code_diagnostics", False, error="path is required")
        target = _safe_resolve(ws, raw, allow_outside_workspace=_full_access())
        if not target.is_file():
            return ToolResult("code_diagnostics", False, error=f"File not found: {raw}")
        report = diagnose_file(target, workspace=ws)
        payload = {
            "ok": report.ok,
            "path": str(target),
            "engine": report.engine,
            "elapsed_ms": round(report.elapsed_ms, 1),
            "errors": [d.format_short() for d in report.diagnostics if d.severity == "error"],
            "warnings": [d.format_short() for d in report.diagnostics if d.severity != "error"],
        }
        return ToolResult("code_diagnostics", True, output=json.dumps(payload, ensure_ascii=False))

    _add(ToolSpec(
        name="code_diagnostics",
        description="Run live static/LSP diagnostics (Python AST, pyright, ruff, tsc, swiftc, cargo, go vet) on a source file.",
        schema={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Path to source file to diagnose"}},
            "required": ["path"],
        },
        handler=_code_diagnostics,
        tier="read_only",
        read_only=True,
        tags=("diagnostics", "lint", "typecheck", "lsp", "code"),
    ))

    # 5c. Isolated external Git worktrees for Coder subagents (zero in-repo junk)
    def _git_worktree(args: Mapping[str, Any]) -> ToolResult:
        from .worktree import WorktreeManager

        action = str(args.get("action") or "list").strip().lower()
        raw_repo = str(args.get("repo_path") or "").strip()
        repo = _safe_resolve(ws, raw_repo, allow_outside_workspace=_full_access()) if raw_repo else ws
        mgr = WorktreeManager()
        if action == "list":
            return ToolResult("git_worktree", True, output=json.dumps({"worktrees": mgr.list_worktrees(repo)}, ensure_ascii=False))
        if action == "create":
            info = mgr.create(
                repo,
                task_name=str(args.get("task_name") or args.get("name") or "task"),
                base_ref=str(args.get("base_ref") or "HEAD"),
            )
            return ToolResult("git_worktree", True, output=json.dumps(info.to_dict(), ensure_ascii=False))
        if action == "diff":
            wt_raw = str(args.get("worktree_path") or args.get("path") or "").strip()
            if not wt_raw:
                return ToolResult("git_worktree", False, error="worktree_path is required for diff")
            return ToolResult("git_worktree", True, output=json.dumps(mgr.diff(Path(wt_raw), repo_path=repo), ensure_ascii=False))
        if action == "remove":
            wt_raw = str(args.get("worktree_path") or args.get("path") or "").strip()
            if not wt_raw:
                return ToolResult("git_worktree", False, error="worktree_path is required for remove")
            res = mgr.remove(repo, Path(wt_raw), delete_branch=args.get("delete_branch", False))
            return ToolResult("git_worktree", True, output=json.dumps(res, ensure_ascii=False))
        return ToolResult("git_worktree", False, error=f"Unsupported git_worktree action: {action!r} (use create, list, diff, or remove)")

    _add(ToolSpec(
        name="git_worktree",
        description="Create or list worker checkouts. Review diffs, owner overlaps and conflicts. Removal requires a clean Jaeger checkout.",
        schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "list", "diff", "remove"]},
                "repo_path": {"type": "string", "description": "Optional git repository path (defaults to workspace)"},
                "task_name": {"type": "string", "description": "Short task slug for branch naming on create"},
                "base_ref": {"type": "string", "description": "Base git ref (default HEAD)"},
                "worktree_path": {"type": "string", "description": "Target worktree path for diff/remove"},
                "delete_branch": {"type": "boolean", "description": "Also delete the temporary jaeger/wt-* branch on remove"},
            },
            "required": ["action"],
        },
        handler=_git_worktree,
        tier="write_local",
        read_only=False,
        tags=("git", "worktree", "isolation", "coder", "branch"),
    ))

    def _git_inspect(args: Mapping[str, Any]) -> ToolResult:
        from .worktree import git_inspect_repo

        raw_repo = str(args.get("repo_path") or "").strip()
        repo = _safe_resolve(ws, raw_repo, allow_outside_workspace=_full_access()) if raw_repo else ws
        res = git_inspect_repo(
            repo,
            action=str(args.get("action") or "status"),
            ref=str(args.get("ref") or ""),
            path=str(args.get("path") or ""),
            max_lines=int(args.get("max_lines") or 200),
        )
        return ToolResult("git_inspect", True, output=json.dumps(res, ensure_ascii=False))

    _add(ToolSpec(
        name="git_inspect",
        description="Read-only Git inspection (show commit/patch, diff, status, log, branch, rev_parse) safe for read-only reviewers and audits.",
        schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["show", "diff", "status", "log", "branch", "rev_parse"], "default": "status"},
                "ref": {"type": "string", "description": "Optional commit SHA, ref, or range (e.g. 'ff306c68d' or 'HEAD~1..HEAD')."},
                "path": {"type": "string", "description": "Optional repo-relative path filter."},
                "repo_path": {"type": "string", "description": "Optional repository or worktree path (defaults to workspace)."},
                "max_lines": {"type": "integer", "default": 200},
            },
            "required": ["action"],
        },
        handler=_git_inspect,
        tier="read_only",
        read_only=True,
        tags=("git", "review", "audit", "diff", "inspect", "code"),
    ))

    # 6. glob + search_files + repo_map
    def _glob(args: Mapping[str, Any]) -> ToolResult:
        return glob_files(
            ws,
            args,
            resolve_fn=_safe_resolve,
            extra_read_roots=(*extra_read_roots, *_extra_writable()),
            allow_outside_workspace=_full_access(),
        )

    _add(ToolSpec(
        name="glob",
        description="Find files matching a glob pattern (e.g. '**/*.py') in the workspace or an optional authorized directory path.",
        schema={
            "type": "object",
            "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}},
            "required": ["pattern"],
        },
        handler=_glob,
        tier="read_only",
        read_only=True,
        tags=("find", "files", "glob"),
    ))

    def _search_files(args: Mapping[str, Any]) -> ToolResult:
        return search_files_in_root(
            ws,
            args,
            resolve_fn=_safe_resolve,
            extra_read_roots=(*extra_read_roots, *_extra_writable()),
            allow_outside_workspace=_full_access(),
        )

    _add(ToolSpec(
        name="search_files",
        description="Fast ripgrep-backed regex search across text files in the workspace or an authorized host repo path (respects .gitignore).",
        schema={
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "subpath": {"type": "string"},
                "glob": {"type": "string"},
                "max_results": {"type": "integer"},
                "context_lines": {"type": "integer"},
                "case_sensitive": {"type": "boolean"},
            },
            "required": ["pattern"],
        },
        handler=_search_files,
        tier="read_only",
        read_only=True,
        tags=("grep", "search", "code"),
    ))

    def _repo_map(args: Mapping[str, Any]) -> ToolResult:
        sub = str(args.get("subpath") or "").strip()
        map_root = ws
        map_sub = sub
        if sub and (Path(sub).is_absolute() or sub.startswith("~")):
            resolved = _safe_resolve(
                ws,
                sub,
                extra_read_roots=(*extra_read_roots, *_extra_writable()),
                allow_outside_workspace=_full_access(),
            )
            map_root = resolved if resolved.is_dir() else resolved.parent
            map_sub = ""
        out = build_repo_map(
            map_root,
            subpath=map_sub,
            query=str(args.get("query") or ""),
            max_chars=int(args.get("max_chars") or 4000),
        )
        return ToolResult("repo_map", True, output=out or "(empty)")

    _add(ToolSpec(
        name="repo_map",
        description="Generate a PageRank-weighted symbol outline of the repository.",
        schema={
            "type": "object",
            "properties": {
                "subpath": {"type": "string"},
                "query": {"type": "string"},
                "max_chars": {"type": "integer"},
            },
        },
        handler=_repo_map,
        tier="read_only",
        read_only=True,
        tags=("outline", "symbols", "map"),
    ))

    from .builtins_extra import register_extra_builtin_tools
    register_extra_builtin_tools(
        registry,
        _add=_add,
        ws=ws,
        memory=memory,
        workflows=workflows,
        include_macos=include_macos,
        include_process_tools=include_process_tools,
        allow_network=allow_network,
        shell_timeout_s=shell_timeout_s,
        _full_access=_full_access,
        _extra_writable=_extra_writable,
    )

    # 11. Progressive tool disclosure bridge (Hermes tools/tool_search.py pattern)
    registered.extend(register_progressive_tool_bridge(registry, include_tool_call=True))

    return registered




__all__ = ["register_builtin_tools", "register_progressive_tool_bridge"]

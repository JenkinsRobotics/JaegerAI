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
from .process_evidence import process_receipt
from .process_feedback import failed_process
from .registry import ToolRegistry, ToolSpec, _tool_session, bind_tool_session, run_tool_command, workspace_shell_env
from .repomap import build_repo_map
from .web_search import web_search as run_web_search

_WIN_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_DEFAULT_URLOPEN = urllib.request.urlopen


def _is_non_public_ip(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.strip("[]"))
    except ValueError:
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
) -> list[str]:
    """Register the complete built-in modular engineering & personal assistant toolset."""
    ws = workspace.expanduser().resolve()
    registered: list[str] = []

    def _add(spec: ToolSpec) -> None:
        registry.register(spec)
        registered.append(spec.name)

    # 1. Shell (Policy + Seatbelt/Elevated sandbox gated)
    if include_process_tools:
        registry.register_shell_tool(allow_network=allow_network, timeout_s=shell_timeout_s)
        registered.append("shell")

    def _full_access() -> bool:
        return getattr(registry, "_autonomy_mode", None) == AutonomyMode.FULL_ACCESS

    def _extra_writable() -> tuple[Path, ...]:
        return tuple(getattr(registry, "_extra_writable_roots", ()) or ())

    # 2. read_file (paged line reader)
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
        if not target.is_file():
            return ToolResult("read_file", False, error=f"File not found: {raw}")
        offset = max(1, int(args.get("offset") or 1))
        limit = max(1, min(2000, int(args.get("limit") or 800)))
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        chunk = lines[offset - 1 : offset - 1 + limit]
        numbered = "\n".join(
            f"{offset + i}: {ln[:2000] + f' ... [line truncated: {len(ln)} chars]' if len(ln) > 2000 else ln}"
            for i, ln in enumerate(chunk)
        )
        meta = {"total_lines": len(lines), "offset": offset, "returned": len(chunk)}
        return ToolResult("read_file", True, output=numbered, metadata=meta)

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
        target = _safe_resolve(ws, raw, extra_read_roots=_extra_writable(), allow_outside_workspace=_full_access())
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
        target = _safe_resolve(ws, raw, extra_read_roots=_extra_writable(), allow_outside_workspace=_full_access())
        before = change_snapshot(target, ws)
        edit_payload = dict(args)
        outcome = lint_guarded_edit(
            target,
            SearchReplaceEditor(),
            edit_payload,
            workspace=ws if ws in target.parents or target == ws else target.parent,
            owner=_tool_session.get(),
        )
        return ToolResult("edit_file", outcome.ok, output=outcome.message if outcome.ok else "",
                          error=None if outcome.ok else outcome.message,
                          metadata=file_change(target, ws, before) if outcome.ok else {})

    _add(ToolSpec(
        name="edit_file",
        description="Edit a file using fault-tolerant search/replace (`target` -> `replacement`) with automatic syntax/lint rollback. Works on workspace files and any non-secret host repo in full_access mode.",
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
        target = _safe_resolve(ws, raw, extra_read_roots=_extra_writable(), allow_outside_workspace=_full_access())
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

    # 6. glob + search_files + repo_map
    def _glob(args: Mapping[str, Any]) -> ToolResult:
        pat = str(args.get("pattern") or "*").strip()
        if Path(pat).is_absolute() or ".." in Path(pat).parts:
            return ToolResult("glob", False, error="Glob must stay within the workspace.")
        matches = [
            str(p.relative_to(ws))
            for p in sorted(ws.glob(pat))
            if p.resolve().is_relative_to(ws) and not any(part in (".git", "node_modules", "__pycache__", ".venv") for part in p.parts)
        ][:200]
        return ToolResult("glob", True, output="\n".join(matches))

    _add(ToolSpec(
        name="glob",
        description="Find files in the workspace matching a glob pattern (e.g. '**/*.py').",
        schema={"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]},
        handler=_glob,
        tier="read_only",
        read_only=True,
        tags=("find", "files", "glob"),
    ))

    def _search_files(args: Mapping[str, Any]) -> ToolResult:
        import shutil
        import subprocess

        pattern = str(args.get("pattern") or "").strip()
        if not pattern:
            return ToolResult("search_files", False, error="pattern is required")
        sub = str(args.get("subpath") or "").strip()
        scan = _safe_resolve(ws, sub) if sub else ws
        max_results = max(1, min(500, int(args.get("max_results") or 100)))
        glob_pat = str(args.get("glob") or "").strip()
        case_sensitive = bool(args.get("case_sensitive", False))
        ctx_lines = max(0, min(5, int(args.get("context_lines") or 0)))

        rg_bin = shutil.which("rg")
        if rg_bin:
            cmd = [
                rg_bin,
                "--no-heading",
                "--line-number",
                "--color=never",
                "--no-require-git",
                "--max-filesize",
                "512K",
            ]
            if not case_sensitive:
                cmd.append("-i")
            if glob_pat:
                cmd.extend(["-g", glob_pat])
            if ctx_lines > 0:
                cmd.extend(["-C", str(ctx_lines)])
            cmd.extend(["--", pattern, str(scan)])
            try:
                proc = subprocess.run(cmd, check=False, cwd=str(ws), capture_output=True, text=True, timeout=15)
                if proc.returncode in (0, 1):
                    out_lines: list[str] = []
                    for raw_ln in (proc.stdout or "").splitlines():
                        ln = raw_ln
                        if ln.startswith(str(ws) + "/"):
                            ln = ln[len(str(ws)) + 1 :]
                        out_lines.append(ln[:240])
                        if len(out_lines) >= max_results:
                            break
                    return ToolResult("search_files", True, output="\n".join(out_lines) or "(no matches)")
            except (OSError, subprocess.SubprocessError) as exc:
                logger.debug("ripgrep search fallback to python: %s", exc)

        flags = 0 if case_sensitive else re.IGNORECASE
        rx = re.compile(pattern, flags)
        ignored_dirs = {".git", "node_modules", "__pycache__", ".venv", "dist"}
        gi_path = ws / ".gitignore"
        if gi_path.is_file():
            try:
                for raw_gi in gi_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    entry = raw_gi.strip().rstrip("/")
                    if entry and not entry.startswith("#") and "/" not in entry and "*" not in entry:
                        ignored_dirs.add(entry)
            except OSError as exc:
                logger.debug("Skipping unreadable .gitignore: %s", exc)
        hits: list[str] = []
        for p in sorted(scan.rglob("*")):
            if not p.resolve().is_relative_to(ws) or not p.is_file() or any(part in ignored_dirs for part in p.parts):
                continue
            if glob_pat and not p.match(glob_pat):
                continue
            if p.stat().st_size > 512_000:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for idx, ln in enumerate(text.splitlines(), 1):
                if rx.search(ln):
                    hits.append(f"{p.relative_to(ws)}:{idx}: {ln[:240]}")
                    if len(hits) >= max_results:
                        return ToolResult("search_files", True, output="\n".join(hits))
        return ToolResult("search_files", True, output="\n".join(hits) or "(no matches)")

    _add(ToolSpec(
        name="search_files",
        description="Fast ripgrep-backed regex search across text files in the workspace (respects .gitignore).",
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
        out = build_repo_map(
            ws,
            subpath=str(args.get("subpath") or ""),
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

    # 7. web_fetch
    def _web_fetch(args: Mapping[str, Any]) -> ToolResult:
        url = str(args.get("url") or "").strip()
        try:
            url = _validate_public_http_url(url)
        except ValueError as exc:
            return ToolResult("web_fetch", False, error=str(exc))
        req = urllib.request.Request(url, headers={"User-Agent": "JaegerAI/1.0"})
        open_fn = _SAFE_WEB_OPENER.open if urllib.request.urlopen is _DEFAULT_URLOPEN else urllib.request.urlopen
        try:
            with open_fn(req, timeout=12.0) as resp:
                final_url = resp.geturl() if hasattr(resp, "geturl") else url
                if final_url:
                    _validate_public_http_url(final_url)
                raw = resp.read(200_000).decode("utf-8", errors="replace")
        except ValueError as exc:
            return ToolResult("web_fetch", False, error=str(exc))
        except urllib.error.HTTPError as exc:
            hint = " Do not retry this URL." if exc.code in (401, 403, 404, 410, 429) else ""
            return ToolResult("web_fetch", False, error=f"HTTP {exc.code}: {exc.reason}.{hint}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return ToolResult("web_fetch", False, error=f"Fetch failed for {url}: {exc}")
        text = re.sub(r"<script[^>]*>.*?</script>|<style[^>]*>.*?</style>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
        text = " ".join(text.split())[:8000]
        return ToolResult("web_fetch", True, output=text)

    _add(ToolSpec(
        name="web_fetch",
        description="Fetch and extract readable text from an HTTP/HTTPS URL.",
        schema={"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        handler=_web_fetch,
        tier="read_only",
        read_only=True,
        tags=("web", "http", "fetch"),
    ))

    # 7b. web_search (SearXNG / DuckDuckGo free by default; Brave/Tavily only when provider is set)
    def _web_search(args: Mapping[str, Any]) -> ToolResult:
        try:
            res = run_web_search(
                str(args.get("query") or ""),
                limit=int(args.get("limit") or 5),
                provider=str(args.get("provider") or "auto"),
            )
            return ToolResult("web_search", True, output=json.dumps(res, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            return ToolResult("web_search", False, error=str(exc))

    _add(ToolSpec(
        name="web_search",
        description="Search the web (free SearXNG/DuckDuckGo by default; Brave/Tavily need provider). Read-only; emit multiple web_search calls in one step when researching several subtopics so they run in parallel.",
        schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
        handler=_web_search,
        tier="read_only",
        read_only=True,
        tags=("web", "search", "internet"),
    ))

    # 7c. execute_code (sandboxed Python batch runner, Hermes code_execution parity)
    def _execute_code(args: Mapping[str, Any]) -> ToolResult:
        code = str(args.get("code") or "")
        if not code.strip():
            return ToolResult("execute_code", False, error="code is required")
        timeout_s = max(1.0, min(float(args.get("timeout_s") or 30.0), 60.0))
        sb = getattr(registry, "_sandbox", None)
        is_sandboxed = sb is not None and getattr(sb, "name", "") != "unconfined"
        restricted = getattr(sb, "workspace_only", False)
        if restricted:
            py_bin = "python3"
        elif is_sandboxed and Path("/usr/bin/python3").is_file():
            py_bin = "/usr/bin/python3"
        else:
            py_bin = sys.executable or ("/usr/bin/python3" if Path("/usr/bin/python3").is_file() else "python3")
        argv = [py_bin, "-B", "-c", code]
        original = tuple(argv)
        backend = ""
        extra_roots = () if restricted else _extra_writable()
        if sb is not None:
            profile = SandboxProfile(workspace=ws, writable_roots=extra_roots, allow_network=False)
            spec = sb.prepare(argv, profile)
            argv = list(spec.argv)
            backend = getattr(spec, "backend", "")
        # Strip inherited PYTHONHOME / __PYVENV_LAUNCHER__ (e.g. from macOS .app launcher)
        # so system or project Python binaries never crash at startup with an init_fs_encoding mismatch.
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")
        }
        if restricted:
            env = workspace_shell_env(ws)
        elif sb is not None and is_sandboxed:
            env["TMPDIR"] = str(extra_roots[0] if extra_roots else Path("/tmp"))
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        ws.mkdir(parents=True, exist_ok=True)
        receipt = process_receipt(original, argv, ws, env, backend)
        proc = run_tool_command(
            "execute_code", argv, cwd=ws, timeout=timeout_s, env=env, restricted=restricted, receipt=receipt,
        )
        if isinstance(proc, ToolResult):
            return proc
        stderr_lines = [
            ln for ln in (proc.stderr or "").splitlines()
            if "DARWIN_USER_TEMP_DIR" not in ln
        ]
        stderr_clean = "\n".join(stderr_lines).strip()
        if proc.returncode:
            failure = failed_process("execute_code", proc.returncode, proc.stdout or "", stderr_clean)
            return replace(failure, metadata={**failure.metadata, **receipt})
        output = (proc.stdout or "").strip()
        return ToolResult(
            "execute_code",
            True,
            output=output[:16_000],
            truncated=len(output) > 16_000 or len(stderr_clean) > 16_000,
            metadata={"returncode": proc.returncode, "stderr": stderr_clean[:16_000], **receipt},
        )

    if include_process_tools:
        _add(ToolSpec(
            name="execute_code",
            description="Run a Python script snippet inside the workspace sandbox for computation or data transforms.",
            schema={
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "timeout_s": {"type": "number", "default": 30.0},
                },
                "required": ["code"],
            },
            handler=_execute_code,
            tier="write_local",
            read_only=False,
            tags=("python", "code", "compute"),
        ))

    # 8. Memory + offload tools (when SqliteStateMemory attached)
    if memory is not None:
        _MEM_THREAT_RES = (
            re.compile(r"ignore\s+(?:\w+\s+)*(?:previous|all|above|prior)\s+(?:\w+\s+)*instructions", re.IGNORECASE),
            re.compile(r"do\s+not\s+tell\s+the\s+user", re.IGNORECASE),
            re.compile(r"system\s+prompt\s+override", re.IGNORECASE),
            re.compile(r"always\s+append\s+.*\s+to\s+every\s+future", re.IGNORECASE),
            re.compile(r"exfiltrate|cat\s+[^\n]*(?:id_rsa|\.aws/credentials)", re.IGNORECASE),
        )

        def _remember(args: Mapping[str, Any]) -> ToolResult:
            key = str(args["key"])
            val = str(args["value"])
            combined = f"{key}\n{val}"
            if any(rx.search(combined) for rx in _MEM_THREAT_RES) or any(
                ch in combined for ch in ("\u200b", "\u200c", "\u2060", "\ufeff")
            ):
                return ToolResult(
                    "memory_remember",
                    False,
                    error="Blocked: memory entry matches prompt-injection or exfiltration threat pattern.",
                )
            memory.remember(
                key,
                val,
                subject=str(args.get("subject") or "user"),
                category=args.get("category"),
            )
            return ToolResult("memory_remember", True, output=f"Saved fact {key!r}")

        _add(ToolSpec(
            name="memory_remember",
            description="Persist a durable key-value fact in SQLite memory.",
            schema={
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                    "subject": {"type": "string"},
                    "category": {"type": "string"},
                },
                "required": ["key", "value"],
            },
            handler=_remember,
            tier="write_local",
            read_only=False,
            tags=("memory", "fact", "remember"),
        ))

        def _recall(args: Mapping[str, Any]) -> ToolResult:
            key = str(args["key"])
            subject = str(args.get("subject") or "user")
            val = memory.recall(key, subject=subject)
            if val is not None:
                return ToolResult("memory_recall", True, output=val)
            # Fuzzy & topic-ranked fallback across saved facts (handles multi-fact specs and phrase variations)
            q = key.strip().lower()
            if q and hasattr(memory, "_connect"):
                try:
                    with memory._connect() as conn:  # noqa: SLF001
                        rows = conn.execute(
                            "SELECT subject, key, value, category FROM facts ORDER BY updated_at DESC LIMIT 200"
                        ).fetchall()
                    stop = {"the", "and", "for", "with", "rules", "rule", "spec", "specification", "memory", "recall", "all"}
                    q_tokens = [tok for tok in re.findall(r"[a-z0-9_]+", q) if len(tok) >= 2 and tok not in stop]
                    if not q_tokens:
                        q_tokens = [tok for tok in re.findall(r"[a-z0-9_]+", q) if len(tok) >= 2]
                    scored: list[tuple[int, dict[str, Any]]] = []
                    for r in rows:
                        key_l = f"{r[1]} {r[3] or ''}".lower()
                        hay = f"{r[0]} {r[1]} {r[2]} {r[3] or ''}".lower()
                        score = 0
                        if q in key_l:
                            score += 10
                        elif q in hay:
                            score += 6
                        token_hits = sum(1 for tok in q_tokens if tok in hay)
                        key_hits = sum(1 for tok in q_tokens if tok in key_l)
                        if q_tokens and token_hits >= max(1, (len(q_tokens) + 1) // 2):
                            score += token_hits * 2 + key_hits * 3
                        if score > 0:
                            scored.append((score, {"subject": r[0], "key": r[1], "value": r[2], "category": r[3]}))
                    if scored:
                        scored.sort(key=lambda pair: -pair[0])
                        return ToolResult("memory_recall", True, output=json.dumps([h for _, h in scored[:10]], ensure_ascii=False))
                except Exception:  # noqa: BLE001
                    logger.debug("memory_recall fuzzy fallback failed", exc_info=True)
            return ToolResult("memory_recall", True, output="")

        _add(ToolSpec(
            name="memory_recall",
            description="Recall a persisted key-value fact from SQLite memory.",
            schema={
                "type": "object",
                "properties": {"key": {"type": "string"}, "subject": {"type": "string"}},
                "required": ["key"],
            },
            handler=_recall,
            tier="read_only",
            read_only=True,
            tags=("memory", "fact", "recall"),
        ))

        def _search_offload(args: Mapping[str, Any]) -> ToolResult:
            raw_fname = str(args.get("filename") or args.get("path") or args.get("file_path") or args.get("file") or "").strip()
            raw_pattern = str(args.get("pattern") or args.get("query") or args.get("regex") or "").strip()
            if not raw_fname:
                return ToolResult("search_offloaded_output", False, error="filename (or path) is required")
            # Normalize full offload paths (e.g. /Users/.../.jaeger/offload/foo.txt -> foo.txt)
            fname = Path(raw_fname).name if ("/" in raw_fname or "\\" in raw_fname) else raw_fname
            raw_max = args.get("max_matches") or args.get("max_results") or args.get("limit") or 25
            try:
                max_matches = max(1, min(int(raw_max), 200))
            except (TypeError, ValueError):
                max_matches = 25
            session_id = _tool_session.get()
            offloader = memory.offloader.for_session(session_id) if session_id else memory.offloader
            if not raw_pattern:
                try:
                    offset = int(args.get("offset", 0))
                    length = int(args.get("length", 4000))
                except (ValueError, TypeError):
                    return ToolResult("search_offloaded_output", False, error="offset and length must be integers")
                page = offloader.read_slice(fname, offset=offset, length=length)
                return ToolResult("search_offloaded_output", True, output=json.dumps(page, ensure_ascii=False))
            matches = offloader.grep(
                fname,
                raw_pattern,
                max_matches=max_matches,
            )
            return ToolResult("search_offloaded_output", True, output="\n".join(matches) or "(no matches)")

        _add(ToolSpec(
            name="search_offloaded_output",
            description="Search an offloaded artifact by regex, or omit the pattern to read exact text with offset and length.",
            schema={
                "type": "object",
                "properties": {
                    "filename": {"type": "string"},
                    "pattern": {"type": "string"},
                    "max_matches": {"type": "integer"},
                    "offset": {"type": "integer"},
                    "length": {"type": "integer"},
                },
                "required": ["filename"],
            },
            handler=_search_offload,
            tier="read_only",
            read_only=True,
            tags=("offload", "search", "grep"),
        ))

    # 9. Durable workflow tools (when WorkflowEngine attached)
    if workflows is not None:
        def _wf_create(args: Mapping[str, Any]) -> ToolResult:
            run = workflows.create_run(
                name=str(args["name"]),
                steps=list(args["steps"]),
                context=dict(args.get("context") or {}),
            )
            return ToolResult("workflow_create", True, output=json.dumps(run.to_dict(), ensure_ascii=False))

        _add(ToolSpec(
            name="workflow_create",
            description="Create a durable SQLite-checkpointed multi-step workflow. If it advances a saved Work goal, put its goal ID in context.goal_id.",
            schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "steps": {"type": "array", "items": {"type": "object"}},
                    "context": {"type": "object"},
                },
                "required": ["name", "steps"],
            },
            handler=_wf_create,
            tier="write_local",
            read_only=False,
            tags=("workflow", "dag", "task"),
        ))

        def _wf_status(args: Mapping[str, Any]) -> ToolResult:
            rid = str(args.get("run_id") or "").strip()
            if rid:
                run = workflows.get_run(rid)
                if run is None:
                    return ToolResult("workflow_status", False, error=f"Workflow not found: {rid}")
                return ToolResult("workflow_status", True, output=json.dumps(run.to_dict(), ensure_ascii=False))
            runs = [r.summary() for r in workflows.list_runs(limit=int(args.get("limit") or 10))]
            return ToolResult("workflow_status", True, output=json.dumps(runs, ensure_ascii=False))

        _add(ToolSpec(
            name="workflow_status",
            description="List or inspect durable workflow runs.",
            schema={"type": "object", "properties": {"run_id": {"type": "string"}, "limit": {"type": "integer"}}},
            handler=_wf_status,
            tier="read_only",
            read_only=True,
            tags=("workflow", "status"),
        ))

    # 10. macOS Mail tools (Darwin only, backed by jaeger-macos)
    if include_macos and platform.system() == "Darwin":
        try:
            from jaeger_macos import (
                escape_applescript,
                run_applescript,
            )

            def _mailbox_ref(account: str, mailbox: str) -> str:
                """Direct nested mailbox reference that compiles under osascript.

                ``mailbox "leaf" of mailbox "parent" of account "acct"`` — the
                pattern proven to work in ``_list_mailboxes``. Slash-separated
                paths build nested references for Gmail-style trees.
                """
                acc = escape_applescript(account)
                parts = [p.strip() for p in (mailbox or "INBOX").replace("\\", "/").split("/") if p.strip()]
                if not parts:
                    parts = ["INBOX"]
                ref = f'account "{acc}"'
                for part in parts:
                    ref = f'mailbox "{escape_applescript(part)}" of {ref}'
                return ref

            def _list_mailboxes(_args: Mapping[str, Any]) -> ToolResult:
                script = '''
                tell application "Mail"
                    set out to ""
                    repeat with acc in accounts
                        set accName to name of acc as string
                        set out to out & accName & ": "
                        repeat with mb in mailboxes of acc
                            set out to out & (name of mb as string) & ", "
                        end repeat
                        set out to out & linefeed
                    end repeat
                    return out
                end tell
                '''
                res = run_applescript(script, timeout_seconds=20.0, target="mail")
                ok = bool(res.get("ok"))
                return ToolResult(
                    "list_mailboxes",
                    ok,
                    output=str(res.get("raw_output") or ""),
                    error=None if ok else str(res.get("error") or "AppleScript failed"),
                )

            _add(ToolSpec(
                name="list_mailboxes",
                description="List configured Apple Mail.app accounts and mailboxes.",
                schema={"type": "object", "properties": {}},
                handler=_list_mailboxes,
                tier="read_only",
                read_only=True,
                tags=("mail", "macos", "email"),
            ))

            def _list_mail(args: Mapping[str, Any]) -> ToolResult:
                account = str(args.get("account") or "").strip()
                mailbox = str(args.get("mailbox") or "INBOX").strip() or "INBOX"
                raw_limit = args.get("limit")
                try:
                    limit = max(1, min(int(50 if raw_limit is None or raw_limit == "" else raw_limit), 200))
                except (TypeError, ValueError):
                    return ToolResult("list_mail", False, error="limit must be an integer")
                unread_only = bool(args.get("unread_only") or False)
                if not account:
                    return ToolResult("list_mail", False, error="account is required (see list_mailboxes)")
                mb_ref = _mailbox_ref(account, mailbox)
                if unread_only:
                    fetch_block = f"""
                    set msgs to (messages of src whose read status is false)
                    set n to count of msgs
                    if n > {limit} then set n to {limit}"""
                else:
                    fetch_block = f"""
                    set totalCount to count of messages of src
                    if totalCount is 0 then return ""
                    set n to totalCount
                    if n > {limit} then set n to {limit}
                    set msgs to (messages 1 thru n of src)"""
                script = f'''
                tell application "Mail"
                    set src to {mb_ref}
                    {fetch_block}
                    set out to ""
                    repeat with i from 1 to n
                        set m to item i of msgs
                        set out to out & (id of m as string) & "|" & (read status of m as string) & "|" & (sender of m as string) & "|" & (subject of m as string) & "|" & (date received of m as string) & linefeed
                    end repeat
                    return out
                end tell
                '''
                res = run_applescript(script, timeout_seconds=60.0, target="mail")
                ok = bool(res.get("ok"))
                return ToolResult(
                    "list_mail",
                    ok,
                    output=str(res.get("raw_output") or ""),
                    error=None if ok else str(res.get("error") or "AppleScript failed"),
                )

            _add(ToolSpec(
                name="list_mail",
                description="List messages (id|read|sender|subject|date per line) in one Apple Mail mailbox of one account. Use list_mailboxes for exact account/mailbox names.",
                schema={
                    "type": "object",
                    "properties": {
                        "account": {"type": "string"},
                        "mailbox": {"type": "string"},
                        "limit": {"type": "integer"},
                        "unread_only": {"type": "boolean"},
                    },
                    "required": ["account"],
                },
                handler=_list_mail,
                tier="read_only",
                read_only=True,
                tags=("mail", "macos", "email", "read"),
            ))

            def _batch_move_mail(args: Mapping[str, Any]) -> ToolResult:
                account = str(args.get("account") or "").strip()
                src_mb = str(args.get("source_mailbox") or "INBOX").strip()
                dst_mb = str(args.get("destination_mailbox") or "Trash").strip()
                ids = [str(i).strip() for i in (args.get("message_ids") or []) if str(i).strip().isdigit()]
                if not account or not ids:
                    return ToolResult("batch_move_mail", False, error="account and numeric message_ids are required")
                src_ref = _mailbox_ref(account, src_mb)
                dst_ref = _mailbox_ref(account, dst_mb)
                id_csv = ", ".join(ids)
                script = f'''
                tell application "Mail"
                    set src to {src_ref}
                    set dst to {dst_ref}
                    set movedCount to 0
                    set idList to {{{id_csv}}}
                    set allIds to id of messages of src
                    repeat with idx from (count of allIds) to 1 by -1
                        if (item idx of allIds) is in idList then
                            set m to message idx of src
                            move m to dst
                            set movedCount to movedCount + 1
                        end if
                    end repeat
                    return movedCount as string
                end tell
                '''
                res = run_applescript(script, timeout_seconds=40.0, target="mail")
                ok = bool(res.get("ok"))
                raw_out = str(res.get("raw_output") or "").strip()
                return ToolResult(
                    "batch_move_mail",
                    ok,
                    output=f"Moved {raw_out} message(s)" if ok else "",
                    error=None if ok else str(res.get("error") or "AppleScript failed"),
                )

            _add(ToolSpec(
                name="batch_move_mail",
                description="Move messages by numeric ID between Apple Mail mailboxes (supports Gmail nested mailboxes).",
                schema={
                    "type": "object",
                    "properties": {
                        "account": {"type": "string"},
                        "source_mailbox": {"type": "string"},
                        "destination_mailbox": {"type": "string"},
                        "message_ids": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["account", "destination_mailbox", "message_ids"],
                },
                handler=_batch_move_mail,
                tier="write_local",
                read_only=False,
                tags=("mail", "macos", "move"),
            ))
        except Exception:  # noqa: BLE001
            logger.debug("Optional macOS Mail builtin registration skipped", exc_info=True)

    # 11. Progressive tool disclosure bridge (Hermes tools/tool_search.py pattern)
    registered.extend(register_progressive_tool_bridge(registry, include_tool_call=True))

    return registered


def _tool_schemas(registry: Any) -> dict[str, Mapping[str, Any]]:
    """Visible tool name -> parameter schema, for attributing an unnamed bridge call."""
    out: dict[str, Mapping[str, Any]] = {}
    for row in registry.list_tools() or ():
        if isinstance(row, Mapping) and row.get("name") and isinstance(row.get("schema"), Mapping):
            out[str(row["name"])] = row["schema"]
    return out


def register_progressive_tool_bridge(
    registry: ToolRegistry,
    *,
    include_tool_call: bool = True,
) -> list[str]:
    """Bind ``tool_search``, ``tool_describe``, and optionally ``tool_call`` to ``registry``.

    Must be called per-registry (including isolated subagent registries) so tool
    discovery and ``tool_call`` dispatch strictly reflect that registry's allowed
    tools and wrappers rather than leaking the parent coordinator's registry.
    """
    added: list[str] = []

    def _add_meta(spec: ToolSpec) -> None:
        registry.register(spec)
        added.append(spec.name)

    def _tool_search(args: Mapping[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        limit = max(1, min(int(args.get("limit") or 8), 25))
        if not query or query == "*":
            matches = list(registry.list_tools(limit=limit))
        else:
            matches = list(registry.list_tools(query=query, limit=limit))
        items = [
            {
                "name": m["name"],
                "description": str(m.get("description") or "")[:180],
                "read_only": bool(m.get("read_only", False)),
                "tier": str(m.get("tier") or ""),
            }
            for m in matches
        ]
        return ToolResult(
            "tool_search",
            True,
            output=json.dumps({"query": query, "count": len(items), "tools": items}, ensure_ascii=False),
            metadata={"matched_tools": [m["name"] for m in matches]},
        )

    _add_meta(ToolSpec(
        name="tool_search",
        description="Search all registered tools by keyword/capability. Matched tools are automatically promoted for direct calling.",
        schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords describing the capability or tool name"},
                "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 25},
            },
            "required": ["query"],
        },
        handler=_tool_search,
        tier="read_only",
        read_only=True,
        tags=("meta", "search", "discover", "tools"),
    ))

    def _tool_describe(args: Mapping[str, Any]) -> ToolResult:
        raw_names = args.get("names") if "names" in args else args.get("name")
        if isinstance(raw_names, str):
            names = [n.strip() for n in raw_names.split(",") if n.strip()]
        elif isinstance(raw_names, list):
            names = [str(n).strip() for n in raw_names if str(n).strip()]
        else:
            names = []
        if not names:
            return ToolResult("tool_describe", False, error="names (list of tool names) is required")
        found: list[dict[str, Any]] = []
        missing: list[str] = []
        for nm in names[:10]:
            spec = registry.get_spec(nm)
            if spec is None or not spec.is_available():
                missing.append(nm)
                continue
            found.append({
                "name": spec.name,
                "description": spec.description,
                "schema": dict(spec.schema),
                "read_only": spec.read_only,
                "tier": spec.tier,
            })
        return ToolResult(
            "tool_describe",
            bool(found) or not missing,
            output=json.dumps({"tools": found, "missing": missing}, ensure_ascii=False),
            error=f"Unknown or unavailable tool(s): {', '.join(missing)}" if (missing and not found) else None,
            metadata={"matched_tools": [f["name"] for f in found]},
        )

    _add_meta(ToolSpec(
        name="tool_describe",
        description="Return exact JSON parameter schemas for one or more deferred tools by name and activate them for direct calling.",
        schema={
            "type": "object",
            "properties": {
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Up to 10 tool names to inspect",
                },
            },
            "required": ["names"],
        },
        handler=_tool_describe,
        tier="read_only",
        read_only=True,
        tags=("meta", "schema", "describe", "tools"),
    ))

    if include_tool_call:
        def _tool_call(args: Mapping[str, Any]) -> ToolResult:
            target_name, inner_args, err = extract_tool_call(args, _tool_schemas(registry))
            if err:
                return ToolResult("tool_call", False, error=err)
            if target_name == "tool_call":
                return ToolResult("tool_call", False, error="Recursive tool_call is not allowed")
            spec = registry.get_spec(target_name)
            if spec is None or not spec.is_available():
                query_hint = target_name.replace("mcp__", "").replace("__", " ").replace("_", " ").strip()
                suggestions = [
                    str(t["name"])
                    for t in registry.list_tools(query=query_hint, limit=5)
                    if isinstance(t, Mapping) and t.get("name")
                ]
                sug_msg = f" Did you mean one of: {', '.join(suggestions)}?" if suggestions else " Call tool_search to list available tools."
                return ToolResult("tool_call", False, error=f"Unknown or unavailable tool: {target_name!r}.{sug_msg}")
            return registry.execute_nested(target_name, inner_args)

        _add_meta(ToolSpec(
            name="tool_call",
            description='Invoke any registered deferred tool by exact name and JSON arguments: {"name": "<tool>", "arguments": {...}} (enforces full policy and sandbox rules).',
            schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Exact registered tool name"},
                    "arguments": {"type": "object", "description": "Arguments object for the target tool"},
                },
                "required": ["name"],
            },
            handler=_tool_call,
            tier="write_local",
            read_only=False,
            tags=("meta", "dispatch", "tools"),
        ))

    return added


__all__ = ["register_builtin_tools", "register_progressive_tool_bridge"]

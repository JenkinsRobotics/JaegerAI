"""Workspace-aware bounded file reading, globbing, and ripgrep/Python search helpers."""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Mapping

from jaeger_contracts import ToolResult

logger = logging.getLogger(__name__)

_MAX_READ_BYTES = 40_000
_IGNORED_SEARCH_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "dist"})


def read_file_paged(
    target: Path,
    raw_path: str,
    *,
    offset: int = 1,
    limit: int = 800,
    max_bytes: int = _MAX_READ_BYTES,
) -> ToolResult:
    """Read a text file with explicit line-range header, byte budget, and next_offset guidance."""
    if not target.is_file():
        return ToolResult("read_file", False, error=f"File not found: {raw_path}")
    start_line = max(1, int(offset or 1))
    line_limit = max(1, min(2000, int(limit or 800)))
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total_lines = len(lines)
    chunk = lines[start_line - 1 : start_line - 1 + line_limit]

    rendered: list[str] = []
    byte_count = 0
    truncated_by_bytes = False
    for idx, ln in enumerate(chunk):
        line_no = start_line + idx
        display = f"{ln[:2000]} ... [line truncated: {len(ln)} chars]" if len(ln) > 2000 else ln
        row = f"{line_no}: {display}"
        row_bytes = len(row.encode("utf-8")) + 1
        if rendered and byte_count + row_bytes > max_bytes:
            truncated_by_bytes = True
            break
        rendered.append(row)
        byte_count += row_bytes

    returned = len(rendered)
    end_line = start_line + returned - 1 if returned else start_line - 1
    parts: list[str] = []
    if rendered:
        parts.append("\n".join(rendered))
    if end_line < total_lines or start_line > 1:
        if end_line < total_lines:
            reason = "byte limit" if truncated_by_bytes else "line limit"
            parts.append(
                f"[Showing lines {start_line}-{end_line} of {total_lines}; "
                f"{total_lines - end_line} more lines remain ({reason}); call read_file with offset={end_line + 1}]"
            )
        else:
            parts.append(f"[Showing lines {start_line}-{end_line} of {total_lines} (EOF)]")
    meta = {
        "total_lines": total_lines,
        "offset": start_line,
        "returned": returned,
        "end_line": end_line,
        "truncated_by_bytes": truncated_by_bytes,
    }
    return ToolResult("read_file", True, output="\n".join(parts), metadata=meta)


def glob_files(
    ws: Path,
    args: Mapping[str, Any],
    *,
    resolve_fn: Callable[..., Path],
    extra_read_roots: tuple[Path, ...],
    allow_outside_workspace: bool,
) -> ToolResult:
    """Find files matching a glob pattern inside workspace or an authorized root."""
    pat = str(args.get("pattern") or "*").strip()
    raw_root = str(args.get("path") or args.get("root") or args.get("subpath") or "").strip()
    if raw_root:
        base = resolve_fn(
            ws,
            raw_root,
            extra_read_roots=extra_read_roots,
            allow_outside_workspace=allow_outside_workspace,
        )
    else:
        base = ws
    if Path(pat).is_absolute() or ".." in Path(pat).parts:
        return ToolResult("glob", False, error="Glob pattern must be relative to the target directory.")
    if not base.is_dir():
        return ToolResult("glob", False, error=f"Directory not found: {raw_root or base}")
    base_res = base.resolve()
    matches: list[str] = []
    for p in sorted(base_res.glob(pat)):
        try:
            resolved = p.resolve()
        except OSError:
            logger.debug("Skipping unresolvable glob candidate %s", p)
            continue
        if not resolved.is_relative_to(base_res):
            continue
        if any(part in _IGNORED_SEARCH_DIRS for part in p.parts):
            continue
        try:
            rel = str(p.relative_to(ws)) if p.resolve().is_relative_to(ws.resolve()) else str(resolved)
        except ValueError:
            rel = str(resolved)
        matches.append(rel)
        if len(matches) >= 200:
            break
    return ToolResult("glob", True, output="\n".join(matches))


def search_files_in_root(
    ws: Path,
    args: Mapping[str, Any],
    *,
    resolve_fn: Callable[..., Path],
    extra_read_roots: tuple[Path, ...],
    allow_outside_workspace: bool,
) -> ToolResult:
    """Fast ripgrep-backed regex search across workspace or authorized external roots."""
    pattern = str(args.get("pattern") or "").strip()
    if not pattern:
        return ToolResult("search_files", False, error="pattern is required")
    sub = str(args.get("subpath") or args.get("path") or "").strip()
    scan = (
        resolve_fn(
            ws,
            sub,
            extra_read_roots=extra_read_roots,
            allow_outside_workspace=allow_outside_workspace,
        )
        if sub
        else ws
    )
    if not scan.exists():
        return ToolResult("search_files", False, error=f"Search path not found: {sub or scan}")
    max_results = max(1, min(500, int(args.get("max_results") or 100)))
    glob_pat = str(args.get("glob") or "").strip()
    case_sensitive = bool(args.get("case_sensitive", False))
    ctx_lines = max(0, min(5, int(args.get("context_lines") or 0)))

    scan_cwd = scan if scan.is_dir() else scan.parent
    ws_prefix = str(ws.resolve()) + "/"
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
            proc = subprocess.run(cmd, check=False, cwd=str(scan_cwd), capture_output=True, text=True, timeout=15)
            if proc.returncode in (0, 1):
                out_lines: list[str] = []
                for raw_ln in (proc.stdout or "").splitlines():
                    ln = raw_ln[len(ws_prefix) :] if raw_ln.startswith(ws_prefix) else raw_ln
                    out_lines.append(ln[:240])
                    if len(out_lines) >= max_results:
                        break
                return ToolResult("search_files", True, output="\n".join(out_lines) or "(no matches)")
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("ripgrep search fallback to python: %s", exc)

    flags = 0 if case_sensitive else re.IGNORECASE
    rx = re.compile(pattern, flags)
    ignored_dirs = set(_IGNORED_SEARCH_DIRS)
    gi_path = scan_cwd / ".gitignore"
    if gi_path.is_file():
        try:
            for raw_gi in gi_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                entry = raw_gi.strip().rstrip("/")
                if entry and not entry.startswith("#") and "/" not in entry and "*" not in entry:
                    ignored_dirs.add(entry)
        except OSError as exc:
            logger.debug("Skipping unreadable .gitignore: %s", exc)

    scan_res = scan.resolve()
    ws_res = ws.resolve()
    candidates = [scan_res] if scan_res.is_file() else sorted(scan_res.rglob("*"))
    hits: list[str] = []
    for p in candidates:
        try:
            p_res = p.resolve()
        except OSError:
            logger.debug("Skipping unresolvable search candidate %s", p)
            continue
        if not p_res.is_relative_to(scan_res) or not p_res.is_file() or any(part in ignored_dirs for part in p.parts):
            continue
        if glob_pat and not p.match(glob_pat):
            continue
        if p_res.stat().st_size > 512_000:
            continue
        try:
            text = p_res.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            logger.debug("Skipping unreadable search candidate %s", p_res)
            continue
        label = str(p_res.relative_to(ws_res)) if p_res.is_relative_to(ws_res) else str(p_res)
        for idx, ln in enumerate(text.splitlines(), 1):
            if rx.search(ln):
                hits.append(f"{label}:{idx}: {ln[:240]}")
                if len(hits) >= max_results:
                    return ToolResult("search_files", True, output="\n".join(hits))
    return ToolResult("search_files", True, output="\n".join(hits) or "(no matches)")

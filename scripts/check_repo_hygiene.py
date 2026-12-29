#!/usr/bin/env python3
"""Repository hygiene gate for JaegerAI.

Ensures the repository stays free of tracked or working-tree cache/runtime junk
such as __pycache__, *.pyc, .ruff_cache, .pytest_cache, .mypy_cache, .coverage,
and local runtime state directories (.jaeger_ai, .jaeger_agent).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

TRACKED_FORBIDDEN_RE = re.compile(
    r"(?:^|/)(?:__pycache__|\.ruff_cache|\.pytest_cache|\.mypy_cache|\.coverage|htmlcov|\.DS_Store|\.jaeger_ai|\.jaeger_agent)(?:/|$)"
    r"|\.py[co]$"
)
WORKTREE_FORBIDDEN_RE = re.compile(
    r"(?:^|/)(?:__pycache__|\.ruff_cache|\.pytest_cache|\.mypy_cache|\.coverage|htmlcov|\.jaeger_ai|\.jaeger_agent)(?:/|$)"
)
RECOMMENDED_GITIGNORE = (
    "__pycache__/",
    "*.pyc",
    ".ruff_cache/",
    ".pytest_cache/",
    ".coverage",
    "htmlcov/",
)


def find_tracked_offenders(repo_root: Path) -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=repo_root, text=True)
    return [line for line in out.splitlines() if line and TRACKED_FORBIDDEN_RE.search(line)]


def find_worktree_offenders(repo_root: Path) -> list[str]:
    out = subprocess.check_output(["git", "status", "--porcelain", "--ignored"], cwd=repo_root, text=True)
    offenders: list[str] = []
    for line in out.splitlines():
        if not line:
            continue
        path_part = line[3:].strip()
        if WORKTREE_FORBIDDEN_RE.search(path_part):
            offenders.append(line)
    return offenders


def find_missing_gitignore_entries(repo_root: Path) -> list[str]:
    gi = repo_root / ".gitignore"
    if not gi.is_file():
        return list(RECOMMENDED_GITIGNORE)
    lines = {
        line.strip()
        for line in gi.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    return [entry for entry in RECOMMENDED_GITIGNORE if entry not in lines]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify zero tracked or working-tree cache/runtime junk.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--tracked-only", action="store_true", help="Check only git-tracked files.")
    parser.add_argument(
        "--require-gitignore",
        action="store_true",
        help="Fail if recommended cache patterns are missing from .gitignore.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON summary.")
    args = parser.parse_args(argv)

    tracked = find_tracked_offenders(args.repo_root)
    worktree = [] if args.tracked_only else find_worktree_offenders(args.repo_root)
    missing_gi = find_missing_gitignore_entries(args.repo_root)

    ok = not tracked and not worktree and (not args.require_gitignore or not missing_gi)
    summary = {
        "ok": ok,
        "tracked_offenders": tracked,
        "worktree_offenders": worktree,
        "missing_gitignore_entries": missing_gi,
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        status = "PASS" if ok else "FAIL"
        print(
            f"[check_repo_hygiene] {status}: tracked={len(tracked)}, "
            f"worktree={len(worktree)}, missing_gitignore={len(missing_gi)}"
        )
        for item in tracked:
            print(f"  - [tracked] {item}")
        for item in worktree:
            print(f"  - [worktree] {item}")
        for item in missing_gi:
            prefix = "ERROR" if args.require_gitignore else "WARN"
            print(f"  - [gitignore:{prefix}] missing recommended pattern: {item}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

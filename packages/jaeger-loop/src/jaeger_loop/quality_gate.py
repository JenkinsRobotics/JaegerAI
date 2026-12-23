"""Engineering Quality Feedback Loop (Phase 8B — standalone jaeger-loop AST gate).

Inspects newly modified Python files before turn completion to catch newly introduced:
  - Oversized functions (> max_function_lines, default 65)
  - High cyclomatic complexity (> max_cyclomatic_complexity, default 15)
  - Excessive nesting depth (> max_nesting_depth, default 4)
  - Silent broad exception handlers (`except:` / `except Exception:` with only `pass`/`...`)

Compares against a pre-edit baseline per file so Jaeger ONLY refactors newly
introduced or worsened debt and never rewrites unrelated existing code.
"""

from __future__ import annotations

import ast
import logging
import os

_LOG = logging.getLogger(__name__)
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_MAX_FUNCTION_LINES = 65
DEFAULT_MAX_CYCLOMATIC_COMPLEXITY = 15
DEFAULT_MAX_NESTING_DEPTH = 4

_BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.IfExp,
    ast.Assert,
)


@dataclass(frozen=True)
class QualityFinding:
    """One actionable maintainability violation in a modified Python file."""

    rel_path: str
    lineno: int
    symbol: str
    kind: str
    measured: int
    limit: int
    detail: str


def _cyclomatic_complexity(node: ast.AST) -> int:
    cc = 1
    for child in ast.walk(node):
        if isinstance(child, _BRANCH_NODES):
            cc += 1
        elif isinstance(child, ast.BoolOp):
            cc += max(0, len(child.values) - 1)
        elif isinstance(child, ast.comprehension):
            cc += 1 + len(child.ifs)
        elif hasattr(ast, "MatchCase") and isinstance(child, ast.MatchCase):
            cc += 1
    return cc


def _max_nesting_depth(node: ast.AST, current: int = 0) -> int:
    best = current
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        inc = 1 if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)) else 0
        sub = _max_nesting_depth(child, current + inc)
        if sub > best:
            best = sub
    return best


def _is_broad_handler(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name) and handler.type.id in ("Exception", "BaseException"):
        return True
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in ("Exception", "BaseException")
            for elt in handler.type.elts
        )
    return False


def _is_silent_body(body: Sequence[ast.stmt]) -> bool:
    if not body:
        return True
    for stmt in body:
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
            continue
        return False
    return True


def inspect_python_file_quality(
    path: Path,
    *,
    rel_path: str | None = None,
    max_function_lines: int = DEFAULT_MAX_FUNCTION_LINES,
    max_cyclomatic_complexity: int = DEFAULT_MAX_CYCLOMATIC_COMPLEXITY,
    max_nesting_depth: int = DEFAULT_MAX_NESTING_DEPTH,
) -> list[QualityFinding]:
    """Return maintainability findings for one Python file (empty on syntax error or non-Python)."""
    if path.suffix.lower() != ".py" or not path.is_file():
        return []
    label = rel_path or path.name
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=str(path))
    except (OSError, SyntaxError) as exc:
        _LOG.debug("Skipping quality gate AST inspection for %s: %s", path, exc)
        return []

    findings: list[QualityFinding] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end_line = getattr(node, "end_lineno", node.lineno) or node.lineno
            fn_lines = max(1, int(end_line) - int(node.lineno) + 1)
            if fn_lines > max_function_lines:
                findings.append(
                    QualityFinding(
                        rel_path=label,
                        lineno=int(node.lineno),
                        symbol=node.name,
                        kind="oversized_function",
                        measured=fn_lines,
                        limit=max_function_lines,
                        detail=f"function `{node.name}` is {fn_lines} lines (limit {max_function_lines}); extract cohesive helpers",
                    )
                )
            cc = _cyclomatic_complexity(node)
            if cc > max_cyclomatic_complexity:
                findings.append(
                    QualityFinding(
                        rel_path=label,
                        lineno=int(node.lineno),
                        symbol=node.name,
                        kind="high_cyclomatic_complexity",
                        measured=cc,
                        limit=max_cyclomatic_complexity,
                        detail=f"function `{node.name}` has cyclomatic complexity {cc} (limit {max_cyclomatic_complexity}); split dispatch/branch helpers",
                    )
                )
            depth = _max_nesting_depth(node, 0)
            if depth > max_nesting_depth:
                findings.append(
                    QualityFinding(
                        rel_path=label,
                        lineno=int(node.lineno),
                        symbol=node.name,
                        kind="excessive_nesting",
                        measured=depth,
                        limit=max_nesting_depth,
                        detail=f"function `{node.name}` nests {depth} levels deep (limit {max_nesting_depth}); flatten with guard clauses",
                    )
                )
        elif isinstance(node, ast.ExceptHandler):
            if _is_broad_handler(node) and _is_silent_body(node.body):
                findings.append(
                    QualityFinding(
                        rel_path=label,
                        lineno=int(node.lineno),
                        symbol="except",
                        kind="silent_except",
                        measured=1,
                        limit=0,
                        detail="silent broad `except: pass` swallows errors; narrow the exception type or log/handle explicitly",
                    )
                )
    findings.sort(key=lambda f: (f.rel_path, f.lineno, f.kind))
    return findings


def _finding_key(f: QualityFinding) -> tuple[str, str, str]:
    return (f.rel_path, f.symbol, f.kind)


def snapshot_file_quality_baseline(
    workspace: Path | None,
    candidate_paths: Iterable[str],
    baseline: dict[str, dict[tuple[str, str, str], int]],
) -> None:
    """Capture pre-edit violation magnitudes once per Python file before the first edit in a turn."""
    if workspace is None:
        return
    root = Path(workspace).resolve()
    for raw in candidate_paths:
        text = str(raw or "").strip()
        if not text:
            continue
        p = Path(text)
        resolved = p.resolve() if p.is_absolute() else (root / p).resolve()
        if resolved.suffix.lower() != ".py":
            continue
        try:
            rel = resolved.relative_to(root).as_posix()
        except ValueError:
            rel = resolved.name
        if rel in baseline:
            continue
        if not resolved.is_file():
            # Brand-new file: empty baseline so every newly introduced violation is caught.
            baseline[rel] = {}
            continue
        counts: dict[tuple[str, str, str], int] = {}
        for f in inspect_python_file_quality(resolved, rel_path=rel):
            key = _finding_key(f)
            counts[key] = max(counts.get(key, 0), f.measured)
        baseline[rel] = counts


def extract_mutating_python_paths(tool_calls: Sequence[Mapping[str, Any]]) -> list[str]:
    """Extract candidate Python file paths from pending mutating file-edit tool calls."""
    paths: list[str] = []
    for call in tool_calls or ():
        name = str(call.get("name") or "").strip().lower()
        if name not in ("write_file", "edit_file", "apply_patch"):
            continue
        args = call.get("arguments")
        if not isinstance(args, Mapping):
            continue
        for key in ("path", "file_path", "target_path"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                paths.append(val.strip())
        patch_text = args.get("patch") or args.get("diff")
        if isinstance(patch_text, str):
            for line in patch_text.splitlines():
                if line.startswith(("+++ b/", "--- a/", "*** Update File: ", "*** Add File: ")):
                    cand = line.split(": ", 1)[-1].removeprefix("+++ b/").removeprefix("--- a/").strip()
                    if cand.endswith(".py"):
                        paths.append(cand)
    return paths


def format_quality_gate_nudge(
    workspace: Path | None,
    mutated_files: Sequence[str],
    baseline: Mapping[str, Mapping[tuple[str, str, str], int]],
) -> str | None:
    """Return a concise refactoring nudge ONLY when newly introduced Python quality debt exists."""
    if os.environ.get("JAEGER_QUALITY_GATE", "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    if workspace is None or not mutated_files:
        return None
    root = Path(workspace).resolve()
    new_findings: list[QualityFinding] = []
    seen_files: set[str] = set()
    for raw in mutated_files:
        text = str(raw or "").strip()
        if not text:
            continue
        p = Path(text)
        resolved = p.resolve() if p.is_absolute() else (root / p).resolve()
        if resolved.suffix.lower() != ".py" or not resolved.is_file():
            continue
        try:
            rel = resolved.relative_to(root).as_posix()
        except ValueError:
            rel = resolved.name
        if rel in seen_files:
            continue
        seen_files.add(rel)
        # Skip pure unit-test files for function-length checks? Still check silent excepts & extreme CC.
        is_test = Path(rel).name.startswith("test_") or "/tests/" in f"/{rel}"
        findings = inspect_python_file_quality(
            resolved,
            rel_path=rel,
            max_function_lines=100 if is_test else DEFAULT_MAX_FUNCTION_LINES,
            max_cyclomatic_complexity=20 if is_test else DEFAULT_MAX_CYCLOMATIC_COMPLEXITY,
            max_nesting_depth=5 if is_test else DEFAULT_MAX_NESTING_DEPTH,
        )
        prev = baseline.get(rel, {})
        for f in findings:
            prev_val = prev.get(_finding_key(f), 0)
            if f.measured > prev_val:
                new_findings.append(f)

    if not new_findings:
        return None
    bullets = [f"- `{f.rel_path}:{f.lineno}` — {f.detail}" for f in new_findings[:8]]
    return (
        "[Engineering Quality Gate] Newly introduced maintainability issues detected in files you modified:\n"
        + "\n".join(bullets)
        + "\nRefactor ONLY these newly introduced issues into clean, small helpers (do not rewrite unrelated existing code), "
        "then re-run your behavioral tests to confirm everything still passes before finishing."
    )


def snapshot_quality_if_needed(
    workspace: Path | None,
    has_edit_tool: bool,
    tool_calls: Sequence[Mapping[str, Any]],
    quality_baseline: dict[str, dict[tuple[str, str, str], int]],
) -> None:
    if not (has_edit_tool and tool_calls):
        return
    if cand_py := extract_mutating_python_paths(tool_calls):
        snapshot_file_quality_baseline(workspace, cand_py, quality_baseline)


def maybe_quality_gate_nudge(
    loop: Any,
    *,
    step: int,
    has_edit_tool: bool,
    mutated_files: Sequence[str],
    quality_checked: list[bool] | None,
    quality_baseline: Mapping[str, Mapping[tuple[str, str, str], int]] | None,
) -> str | None:
    candidate_mutated = list(dict.fromkeys([*mutated_files, *(quality_baseline or {}).keys()]))
    if not (has_edit_tool and quality_checked is not None and not quality_checked[0] and candidate_mutated):
        return None
    quality_checked[0] = True
    nudge = format_quality_gate_nudge(loop._workspace, candidate_mutated, quality_baseline or {})
    if nudge:
        loop._emit("turn.quality_gate_nudge", {"step": step, "files": candidate_mutated})
    return nudge


__all__ = [
    "DEFAULT_MAX_CYCLOMATIC_COMPLEXITY",
    "DEFAULT_MAX_FUNCTION_LINES",
    "DEFAULT_MAX_NESTING_DEPTH",
    "QualityFinding",
    "extract_mutating_python_paths",
    "format_quality_gate_nudge",
    "inspect_python_file_quality",
    "maybe_quality_gate_nudge",
    "snapshot_file_quality_baseline",
    "snapshot_quality_if_needed",
]

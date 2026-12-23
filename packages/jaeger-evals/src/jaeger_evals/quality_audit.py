"""Blind independent engineering quality auditor (`jaeger-evals`, Phase 7D).

Evaluates delivered software beyond test pass/fail using strictly objective
static, architectural, dependency, accessibility, performance, and
documentation-accuracy checks — plus anonymized candidate bundle export for
blind human or third-party model review. Neither agent ever grades its own work.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import random
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_STDLIB_NAMES: frozenset[str] = frozenset(getattr(sys, "stdlib_module_names", ()))
_JUNK_RE = re.compile(r"(?:^|/)(?:tmp_[^/]+\.py|\.wtest[^/]*|__pycache__/.*\.pyc|.*\.pyc)$")
_README_ROUTE_RE = re.compile(r"`(?:GET|POST|PUT|PATCH|DELETE)\s+(/[A-Za-z0-9_/:{}.-]+)`")
_BRAND_TOKENS = ("jaeger", "hermes", "openclaw", "codex", "antigravity")

_BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.IfExp,
    ast.comprehension,
)


@dataclass(frozen=True)
class QualityAuditReport:
    """Objective static + structural + optional live-a11y + doc-accuracy quality report."""

    python_files: int
    total_python_loc: int
    max_function_lines: int
    max_cyclomatic_complexity: int
    avg_cyclomatic_complexity: float
    max_nesting_depth: int
    silent_except_count: int
    ruff_error_count: int
    unexpected_third_party_imports: tuple[str, ...]
    workspace_clean: bool
    junk_files: tuple[str, ...]
    doc_routes_checked: int
    doc_routes_matched: int
    a11y_passed: bool | None = None
    a11y_issues: tuple[str, ...] = ()
    quality_warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def doc_accuracy_ratio(self) -> float:
        return (self.doc_routes_matched / self.doc_routes_checked) if self.doc_routes_checked else 1.0

    @property
    def maintainability_pass(self) -> bool:
        return (
            self.workspace_clean
            and self.ruff_error_count == 0
            and self.silent_except_count == 0
            and not self.unexpected_third_party_imports
            and self.max_nesting_depth <= 7
            and (self.a11y_passed is not False)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "python_files": self.python_files,
            "total_python_loc": self.total_python_loc,
            "max_function_lines": self.max_function_lines,
            "max_cyclomatic_complexity": self.max_cyclomatic_complexity,
            "avg_cyclomatic_complexity": round(self.avg_cyclomatic_complexity, 2),
            "max_nesting_depth": self.max_nesting_depth,
            "silent_except_count": self.silent_except_count,
            "ruff_error_count": self.ruff_error_count,
            "unexpected_third_party_imports": list(self.unexpected_third_party_imports),
            "workspace_clean": self.workspace_clean,
            "junk_files": list(self.junk_files),
            "doc_routes_checked": self.doc_routes_checked,
            "doc_routes_matched": self.doc_routes_matched,
            "doc_accuracy_ratio": round(self.doc_accuracy_ratio, 3),
            "a11y_passed": self.a11y_passed,
            "a11y_issues": list(self.a11y_issues),
            "maintainability_pass": self.maintainability_pass,
            "quality_warnings": list(self.quality_warnings),
        }


def _function_complexity(node: ast.AST) -> int:
    score = 1
    for child in ast.walk(node):
        if isinstance(child, _BRANCH_NODES):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += max(0, len(child.values) - 1)
    return score


def _max_nesting(node: ast.AST, depth: int = 0) -> int:
    best = depth
    for child in ast.iter_child_nodes(node):
        inc = 1 if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)) else 0
        best = max(best, _max_nesting(child, depth + inc))
    return best


def _is_silent_except(handler: ast.ExceptHandler) -> bool:
    if len(handler.body) != 1:
        return False
    # Graceful Ctrl+C shutdown (`except KeyboardInterrupt: pass`) is idiomatic, not broad error swallowing.
    if isinstance(handler.type, ast.Name) and handler.type.id == "KeyboardInterrupt":
        return False
    stmt = handler.body[0]
    return isinstance(stmt, (ast.Pass, ast.Continue)) or (
        isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis
    )


def _local_module_roots(workspace: Path) -> set[str]:
    roots: set[str] = set()
    for p in workspace.iterdir():
        if p.name.startswith("."):
            continue
        if p.is_file() and p.suffix == ".py":
            roots.add(p.stem)
        elif p.is_dir() and ((p / "__init__.py").is_file() or any(p.glob("*.py"))):
            roots.add(p.name)
    return roots


def _run_ruff_check(py_files: Sequence[Path]) -> int:
    if not py_files:
        return 0
    ruff_bin = shutil.which("ruff") or str(Path(sys.executable).parent / "ruff")
    if not Path(ruff_bin).is_file():
        return 0
    proc = subprocess.run(
        [ruff_bin, "check", "--no-cache", "--select", "E9,F", "--output-format", "json", *(str(p) for p in py_files)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    try:
        items = json.loads(proc.stdout or "[]")
        return len(items) if isinstance(items, list) else 0
    except ValueError:
        return 0 if proc.returncode == 0 else 1


def _audit_readme_routes(workspace: Path, all_code: str) -> tuple[int, int]:
    readme = workspace / "README.md"
    if not readme.is_file():
        return 0, 0
    text = readme.read_text(encoding="utf-8", errors="ignore")
    routes = list(dict.fromkeys(_README_ROUTE_RE.findall(text)))
    if not routes:
        return 0, 0
    matched = 0
    for route in routes:
        # Match either the exact route string or its static prefix before a param placeholder
        static_prefix = re.split(r"[:{<]", route, maxsplit=1)[0].rstrip("/") or route
        if route in all_code or static_prefix in all_code:
            matched += 1
    return len(routes), matched


def audit_web_accessibility_live(url: str, *, timeout_s: float = 15.0) -> tuple[bool, tuple[str, ...]]:
    """Run a live headless Chromium DOM accessibility & layout check on a local URL."""
    script = r"""
import json, sys
from playwright.sync_api import sync_playwright

url = sys.argv[1]
issues = []
with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    try:
        for label, w, h in (("desktop", 1440, 900), ("mobile", 390, 844)):
            ctx = b.new_context(viewport={"width": w, "height": h})
            page = ctx.new_page()
            page.on("pageerror", lambda e: issues.append(f"{label}: pageerror {str(e)[:160]}"))
            page.on("console", lambda m: issues.append(f"{label}: console.error {str(m.text)[:160]}") if m.type == "error" else None)
            page.goto(url, wait_until="domcontentloaded", timeout=10000)
            page.wait_for_timeout(150)
            res = page.evaluate('''() => {
                const out = [];
                if (!document.documentElement.getAttribute('lang')) out.push('missing <html lang>');
                if (!document.querySelector('meta[name="viewport"]')) out.push('missing viewport meta');
                if (!document.querySelector('h1')) out.push('missing <h1> heading');
                if (!document.querySelector('main, [role="main"]')) out.push('missing <main> landmark');
                const inputs = Array.from(document.querySelectorAll('input:not([type="hidden"]), select, textarea'));
                let unlabeled = 0;
                for (const el of inputs) {
                    const id = el.getAttribute('id');
                    const hasLabel = (id && document.querySelector(`label[for="${id}"]`)) || el.closest('label') || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby');
                    if (!hasLabel) unlabeled++;
                }
                if (unlabeled > 0) out.push(`${unlabeled} form control(s) missing accessible label`);
                const overflow = Math.max(0, Math.round(document.documentElement.scrollWidth - window.innerWidth));
                if (overflow > 2) out.push(`horizontal overflow ${overflow}px`);
                return out;
            }''')
            for item in res:
                issues.append(f"{label}: {item}")
            ctx.close()
    finally:
        b.close()
print(json.dumps({"ok": len(issues) == 0, "issues": issues[:20]}))
"""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run(
        [sys.executable, "-B", "-c", script, url],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        return False, (f"a11y runner exited {proc.returncode}",)
    try:
        data = json.loads((proc.stdout or "").strip().splitlines()[-1])
        return bool(data.get("ok")), tuple(str(x) for x in (data.get("issues") or ()))
    except (ValueError, IndexError):
        return False, ("malformed a11y audit output",)


def _audit_single_python_file(
    pf: Path,
    ws: Path,
    local_roots: set[str],
    allowed_ext: set[str],
) -> tuple[int, int, list[int], int, int, set[str], list[str]]:
    try:
        src = pf.read_text(encoding="utf-8")
    except OSError:
        logger.debug("Skipping unreadable python file %s", pf, exc_info=True)
        return 0, 0, [], 0, 0, set(), []
    loc = len(src.splitlines())
    try:
        tree = ast.parse(src, filename=str(pf))
    except SyntaxError:
        return loc, 0, [], 0, 0, set(), [f"syntax error in {pf.relative_to(ws)}"]

    max_fn_lines = 0
    complexities: list[int] = []
    max_nest = 0
    silent_excepts = 0
    unexpected_imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            max_fn_lines = max(max_fn_lines, max(1, end - node.lineno + 1))
            complexities.append(_function_complexity(node))
            max_nest = max(max_nest, _max_nesting(node))
        elif isinstance(node, ast.ExceptHandler) and _is_silent_except(node):
            silent_excepts += 1
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top not in _STDLIB_NAMES and top not in local_roots and top not in allowed_ext:
                    unexpected_imports.add(top)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            top = node.module.split(".", 1)[0]
            if top not in _STDLIB_NAMES and top not in local_roots and top not in allowed_ext:
                unexpected_imports.add(top)
    return loc, max_fn_lines, complexities, max_nest, silent_excepts, unexpected_imports, []


def audit_workspace_quality(
    workspace: Path | str,
    *,
    allowed_third_party: Sequence[str] = (),
    live_ui_url: str = "",
) -> QualityAuditReport:
    """Compute objective engineering quality metrics on a finished workspace."""
    ws = Path(workspace).resolve()
    local_roots = _local_module_roots(ws)
    allowed_ext = {str(x).strip() for x in allowed_third_party if str(x).strip()}

    py_files: list[Path] = []
    junk: list[str] = []
    all_code_parts: list[str] = []
    for item in sorted(ws.rglob("*")):
        if ".git" in item.parts or ".jaeger" in item.parts or "node_modules" in item.parts:
            continue
        rel = item.relative_to(ws).as_posix()
        if _JUNK_RE.search(rel):
            junk.append(rel)
            continue
        if item.is_file() and item.suffix == ".py":
            py_files.append(item)
        if item.is_file() and item.suffix in (".py", ".js", ".ts", ".html", ".css"):
            try:
                all_code_parts.append(item.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                logger.debug("Skipping unreadable file %s during quality audit", item, exc_info=True)

    total_loc = 0
    max_fn_lines = 0
    complexities: list[int] = []
    max_nest = 0
    silent_excepts = 0
    unexpected_imports: set[str] = set()
    warnings: list[str] = []

    for pf in py_files:
        loc, fn_lines, ccs, nest, silents, unexp, file_warns = _audit_single_python_file(
            pf, ws, local_roots, allowed_ext,
        )
        total_loc += loc
        max_fn_lines = max(max_fn_lines, fn_lines)
        complexities.extend(ccs)
        max_nest = max(max_nest, nest)
        silent_excepts += silents
        unexpected_imports.update(unexp)
        warnings.extend(file_warns)

    ruff_errs = _run_ruff_check(py_files)
    routes_checked, routes_matched = _audit_readme_routes(ws, "\n".join(all_code_parts))
    a11y_passed: bool | None = None
    a11y_issues: tuple[str, ...] = ()
    if live_ui_url:
        a11y_passed, a11y_issues = audit_web_accessibility_live(live_ui_url)

    if max_fn_lines > 120:
        warnings.append(f"long function ({max_fn_lines} lines)")
    if complexities and max(complexities) > 15:
        warnings.append(f"high cyclomatic complexity ({max(complexities)})")
    if silent_excepts > 0:
        warnings.append(f"{silent_excepts} silent except handler(s)")
    if unexpected_imports:
        warnings.append(f"unexpected third-party imports: {', '.join(sorted(unexpected_imports))}")
    if routes_checked > 0 and routes_matched < routes_checked:
        warnings.append(f"README documents {routes_checked - routes_matched} route(s) not found in code")

    return QualityAuditReport(
        python_files=len(py_files),
        total_python_loc=total_loc,
        max_function_lines=max_fn_lines,
        max_cyclomatic_complexity=max(complexities) if complexities else 0,
        avg_cyclomatic_complexity=(sum(complexities) / len(complexities)) if complexities else 0.0,
        max_nesting_depth=max_nest,
        silent_except_count=silent_excepts,
        ruff_error_count=ruff_errs,
        unexpected_third_party_imports=tuple(sorted(unexpected_imports)),
        workspace_clean=len(junk) == 0,
        junk_files=tuple(junk[:10]),
        doc_routes_checked=routes_checked,
        doc_routes_matched=routes_matched,
        a11y_passed=a11y_passed,
        a11y_issues=a11y_issues,
        quality_warnings=tuple(warnings),
    )


def _scrub_brand_hints(text: str) -> str:
    out = text
    for tok in _BRAND_TOKENS:
        out = re.sub(rf"(?i)\b{re.escape(tok)}\b", "[REDACTED_AGENT]", out)
    return out


def export_blind_review_pack(
    candidates: Mapping[str, Path],
    *,
    scenario_id: str,
    out_dir: Path,
    seed: int = 0,
    quality_reports: Mapping[str, QualityAuditReport] | None = None,
) -> dict[str, Any]:
    """Export anonymized Candidate A/B/C code snapshots + blind key for independent review."""
    out_dir.mkdir(parents=True, exist_ok=True)
    agent_names = sorted(candidates.keys())
    mix_seed = int(hashlib.sha256(f"{seed}:{scenario_id}".encode()).hexdigest()[:8], 16)
    rng = random.Random(mix_seed)
    rng.shuffle(agent_names)

    blind_key: dict[str, str] = {}
    rubric_lines = [
        f"# Blind Independent Quality Review Pack — `{scenario_id}`",
        "",
        "Evaluate each anonymized candidate strictly on engineering quality:",
        "1. Architecture & modularity",
        "2. Maintainability & readability",
        "3. Complexity discipline (no over-engineering or dead code)",
        "4. Accessibility & visual craft (if UI present)",
        "5. Performance & regression safety",
        "6. Documentation accuracy",
        "",
    ]
    for idx, agent in enumerate(agent_names):
        alias = f"candidate_{chr(ord('A') + idx)}"
        blind_key[alias] = agent
        ws = Path(candidates[agent]).resolve()
        bundle_parts = [f"# {alias} — Anonymized Workspace Snapshot\n"]
        if quality_reports and agent in quality_reports:
            q = quality_reports[agent].to_dict()
            bundle_parts.append(f"## Automated Quality Metrics\n```json\n{json.dumps(q, indent=2)}\n```\n")
        for item in sorted(ws.rglob("*")):
            if ".git" in item.parts or ".jaeger" in item.parts or "__pycache__" in item.parts:
                continue
            if not item.is_file() or item.suffix not in (".py", ".js", ".ts", ".html", ".css", ".md", ".sql", ".json"):
                continue
            rel = item.relative_to(ws).as_posix()
            content = _scrub_brand_hints(item.read_text(encoding="utf-8", errors="ignore")[:24_000])
            bundle_parts.append(f"## File: `{rel}`\n```\n{content}\n```\n")
        (out_dir / f"{alias}.md").write_text("\n".join(bundle_parts), encoding="utf-8")
        rubric_lines.append(f"- `{alias}.md`")

    (out_dir / "REVIEW_RUBRIC.md").write_text("\n".join(rubric_lines) + "\n", encoding="utf-8")
    key_path = out_dir / "blind_key.json"
    key_path.write_text(json.dumps({"scenario_id": scenario_id, "blind_map": blind_key}, indent=2) + "\n", encoding="utf-8")
    return {"out_dir": str(out_dir), "blind_key_path": str(key_path), "candidates": list(blind_key.keys())}


__all__ = [
    "QualityAuditReport",
    "audit_web_accessibility_live",
    "audit_workspace_quality",
    "export_blind_review_pack",
]

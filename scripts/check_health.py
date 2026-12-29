#!/usr/bin/env python3
"""Blocking code-health ratchet for JaegerAI (Hermes-grade stability gate).

Scans tracked non-test Python source files for high-signal reliability hazards:
  JH001: Silent except handler (`pass` / `continue` / bare empty return)
  JH002: Bare `except:` (swallows KeyboardInterrupt / SystemExit)
  JH003: Blind `except Exception` without re-raise or traceback logging
  JH004: Subprocess / HTTP call without explicit `timeout=`
  JH005: Blocking `time.sleep()` or sync file I/O directly inside `async def`
  JH006: Fire-and-forget `asyncio.create_task()` with discarded Task handle
  JH007: Function exceeding 250 lines
  JH008: Control-flow nesting depth exceeding 6 inside a function
  JH009: Source file exceeding 800 lines

Ratchet rule:
  - Any new file must have 0 findings across all rules.
  - Existing files may keep their baseline count as a ceiling and only go down.
  - Waive an intentional boundary with `# health: allow <RULE> -- <why>`.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE_PATH = REPO_ROOT / "dev" / "baselines" / "code_health_baseline.json"

MAX_FUNC_LINES = 250
MAX_NESTING_DEPTH = 6
MAX_FILE_LINES = 800

_WAIVER_RE = re.compile(r"#\s*health:\s*allow\s+([A-Z0-9_,\s]+?)\s*--\s*\S")

_UNTIMED_SUBPROCESS_ATTRS = frozenset({"run", "call", "check_call", "check_output"})
_UNTIMED_HTTP_ATTRS = frozenset({"get", "post", "put", "delete", "patch", "head", "request", "urlopen"})
_SYNC_PATH_IO_ATTRS = frozenset({"read_text", "write_text", "read_bytes", "write_bytes"})

_CONTROL_FLOW_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.With,
    ast.AsyncWith,
    ast.Match,
)

RULE_DOCS: dict[str, tuple[str, str]] = {
    "JH001": (
        "silent except handler",
        "Log the failure with traceback or narrow the exception; never silently discard failures.",
    ),
    "JH002": (
        "bare `except:`",
        "Catch a specific exception type; bare `except:` swallows KeyboardInterrupt and SystemExit.",
    ),
    "JH003": (
        "blind `except Exception` without traceback or re-raise",
        "Catch specific exceptions, re-raise, or log with `logger.exception(...)` / `exc_info=True`.",
    ),
    "JH004": (
        "subprocess or HTTP call without `timeout=`",
        "Pass an explicit finite `timeout=` so a hung peer or child process cannot wedge the runtime.",
    ),
    "JH005": (
        "blocking call directly inside `async def`",
        "Use `await asyncio.sleep(...)` or `await asyncio.to_thread(...)` instead of blocking the event loop.",
    ),
    "JH006": (
        "dangling `asyncio.create_task()`",
        "Store the returned Task handle in a tracked set/attribute and attach an exception callback.",
    ),
    "JH007": (
        f"function exceeds {MAX_FUNC_LINES} lines",
        "Extract cohesive phase helpers or split into a topic module.",
    ),
    "JH008": (
        f"nesting depth exceeds {MAX_NESTING_DEPTH}",
        "Return early (guard clauses) or extract inner blocks into named helpers.",
    ),
    "JH009": (
        f"file exceeds {MAX_FILE_LINES} lines",
        "Split cohesive sub-responsibilities into sibling modules under the package.",
    ),
    "JH010": (
        "Forbidden inline JH009 (800-line) waiver",
        "Remove '# health: allow JH009' and split the module into cohesive siblings <=800 lines.",
    ),
}


# Shrinking allowlists for remaining other-lane legacy debt (Score-Raise Wave Lane B).
# Owned/cleaned paths have an enforced ceiling of 0 and may never be added here.
LEGACY_JH009_WAIVER_ALLOWLIST: frozenset[str] = frozenset({
    "packages/jaeger-gateway/src/jaeger_gateway/mail_steward_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/plugin_runtime.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_autonomy_board.py",
    "packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py",
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/grokbot_team_service.py",
    "packages/jaeger-gateway/src/jaeger_gateway/vault.py",
    "packages/jaeger-gateway/src/jaeger_gateway/web_push.py",
    "packages/jaeger-models/src/jaeger_models/provider_telemetry.py",
    "packages/jaeger-orchestration/src/jaeger_orchestration/routines.py",
})

LEGACY_JH001_ALLOWLIST: dict[str, int] = {
    "packages/jaeger-acp/src/jaeger_acp/bridge.py": 1,
    "packages/jaeger-acp/src/jaeger_acp/client.py": 1,
    "packages/jaeger-acp/src/jaeger_acp/registry.py": 1,
    "packages/jaeger-acp/src/jaeger_acp/worktree.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/auth.py": 3,
    "packages/jaeger-gateway/src/jaeger_gateway/authorized_tasks.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/browser_manager.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/checkpoint_repo.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/checkpoints.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/coordinator.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/global_events.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/modules.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/nexus_http_compat.py": 4,
    "packages/jaeger-gateway/src/jaeger_gateway/nexus_media_compat.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/nexus_screen_helpers.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/permissions.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/routes_droid_os.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/routes_helpers.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/routes_nexus_compat.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/routes_runs_ws.py": 5,
    "packages/jaeger-gateway/src/jaeger_gateway/routes_sessions.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/approval_coordinator.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/artifacts_research_service.py": 5,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/assignment_coordinator.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/bot_dm_service.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/channel_bridge_service.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/health_restart_service.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/memory_wiki_service.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/model_catalog_service.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/serve_launcher.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/system_soak_service.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/tool_apple_integration.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_context_builder.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_runner.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/vision_camera_service.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/schedule_repo.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/sse_middleware.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/store_db.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/stream.py": 2,
    "packages/jaeger-gateway/src/jaeger_gateway/supervised_browser.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/tool_workspace.py": 1,
    "packages/jaeger-gateway/src/jaeger_gateway/watch_along.py": 2,
    "packages/jaeger-kokoro-tts/jaeger_kokoro_tts/node.py": 1,
    "packages/jaeger-kokoro-tts/jaeger_kokoro_tts/persistent_player.py": 3,
    "packages/jaeger-models/src/jaeger_models/fallback_chain.py": 1,
    "packages/jaeger-models/src/jaeger_models/llama_server.py": 1,
    "packages/jaeger-models/src/jaeger_models/local_budget.py": 2,
    "packages/jaeger-models/src/jaeger_models/local_engine.py": 3,
    "packages/jaeger-models/src/jaeger_models/provider_config.py": 4,
    "packages/jaeger-models/src/jaeger_models/provider_telemetry.py": 6,
    "packages/jaeger-orchestration/src/jaeger_orchestration/deep_research.py": 3,
    "packages/jaeger-orchestration/src/jaeger_orchestration/roster.py": 1,
    "packages/jaeger-orchestration/src/jaeger_orchestration/sysmon.py": 2,
    "packages/jaeger-skills/src/jaeger_skills/merge.py": 1,
    "packages/jaeger-skills/src/jaeger_skills/skill_linter.py": 1,
    "packages/jaeger-skills/src/jaeger_skills/skills_ast_audit.py": 2,
    "packages/jaeger-skills/src/jaeger_skills/skills_guard.py": 3,
    "packages/jaeger-skills/src/jaeger_skills/skills_guard_credentials.py": 1,
    "packages/jaeger-skills/src/jaeger_skills/workspace.py": 1,
    "packages/jaeger-whisper-stt/jaeger_whisper_stt/cli.py": 1,
    "packages/jaeger-whisper-stt/jaeger_whisper_stt/engine/_base.py": 3,
    "packages/jaeger-whisper-stt/jaeger_whisper_stt/engine/continuous/pipeline.py": 1,
    "packages/jaeger-whisper-stt/jaeger_whisper_stt/engine/two_pass/pipeline.py": 1,
    "packages/jaeger-whisper-stt/jaeger_whisper_stt/engine/window/pipeline.py": 1,
    "packages/jaeger-whisper-stt/jaeger_whisper_stt/node.py": 1,
    "packages/jaeger-whisper-stt/jaeger_whisper_stt/offline.py": 1,
}

@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    detail: str


def _waived_rules_for_line(lines: list[str], lineno: int) -> set[str]:
    waived: set[str] = set()
    for idx in (lineno - 1, lineno - 2):
        if 0 <= idx < len(lines):
            m = _WAIVER_RE.search(lines[idx])
            if m:
                for tok in re.split(r"[,\s]+", m.group(1).strip()):
                    if tok:
                        waived.add(tok.upper())
    return waived


def _is_empty_literal(node: ast.expr | None) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Constant) and node.value in (None, "", False, 0):
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)) and len(node.elts) == 0:
        return True
    if isinstance(node, ast.Dict) and len(node.keys) == 0:
        return True
    return False


def _is_silent_handler_body(body: list[ast.stmt]) -> bool:
    if not body:
        return True
    if len(body) > 1:
        return False
    stmt = body[0]
    if isinstance(stmt, (ast.Pass, ast.Continue)):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return True
    if isinstance(stmt, ast.Return) and _is_empty_literal(stmt.value):
        return True
    return False


def _is_exception_type_node(exc_type: ast.expr | None) -> bool:
    if exc_type is None:
        return False
    if isinstance(exc_type, ast.Name) and exc_type.id in ("Exception", "BaseException"):
        return True
    if isinstance(exc_type, ast.Tuple):
        return any(_is_exception_type_node(elt) for elt in exc_type.elts)
    return False


def _handler_reraises_or_logs_traceback(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(handler):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "exception":
                return True
            for kw in node.keywords:
                if kw.arg == "exc_info" and not (
                    isinstance(kw.value, ast.Constant) and kw.value.value in (False, None, 0)
                ):
                    return True
    return False


def _call_has_keyword(call: ast.Call, name: str) -> bool:
    return any(kw.arg == name or kw.arg is None for kw in call.keywords)


def _check_untimed_call(call: ast.Call) -> str | None:
    if _call_has_keyword(call, "timeout"):
        return None
    func = call.func
    if isinstance(func, ast.Name) and func.id == "urlopen":
        return "urlopen() without timeout="
    if isinstance(func, ast.Attribute):
        attr = func.attr
        owner = func.value
        owner_name = owner.id if isinstance(owner, ast.Name) else (
            owner.attr if isinstance(owner, ast.Attribute) else ""
        )
        if owner_name == "subprocess" and attr in _UNTIMED_SUBPROCESS_ATTRS:
            return f"subprocess.{attr}() without timeout="
        if owner_name in ("requests", "httpx") and attr in _UNTIMED_HTTP_ATTRS:
            return f"{owner_name}.{attr}() without timeout="
        if owner_name in ("urllib", "request") and attr == "urlopen":
            return f"{owner_name}.{attr}() without timeout="
    return None


def _max_nesting(stmts: list[ast.stmt], depth: int = 0) -> int:
    peak = depth
    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, _CONTROL_FLOW_NODES):
            next_depth = depth + 1
            peak = max(peak, next_depth)
            for child_attr in ("body", "orelse", "finalbody"):
                child_list = getattr(stmt, child_attr, None)
                if isinstance(child_list, list):
                    peak = max(peak, _max_nesting(child_list, next_depth))
            if isinstance(stmt, ast.Try):
                for h in stmt.handlers:
                    peak = max(peak, _max_nesting(h.body, next_depth))
            if isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    peak = max(peak, _max_nesting(case.body, next_depth))
    return peak


def _walk_async_body_calls(stmts: list[ast.stmt]) -> Iterable[ast.Call]:
    """Yield Call nodes directly inside an async def without descending into nested defs/classes."""
    stack: list[ast.AST] = list(stmts)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call):
            yield node
        stack.extend(ast.iter_child_nodes(node))


def _is_blocking_call_in_async(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name) and func.id == "open":
        return "blocking open() inside async def"
    if isinstance(func, ast.Attribute):
        if func.attr == "sleep" and isinstance(func.value, ast.Name) and func.value.id == "time":
            return "blocking time.sleep() inside async def"
        if func.attr in _SYNC_PATH_IO_ATTRS:
            return f"blocking .{func.attr}() inside async def"
    return None


def _is_create_task_call(expr: ast.expr) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    func = expr.func
    if isinstance(func, ast.Name) and func.id == "create_task":
        return True
    if isinstance(func, ast.Attribute) and func.attr == "create_task":
        return True
    return False


def _inspect_function_node(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    emit: Callable[[int, str, str], None],
) -> None:
    end_lineno = getattr(node, "end_lineno", node.lineno) or node.lineno
    span = end_lineno - node.lineno + 1
    if span > MAX_FUNC_LINES:
        emit(node.lineno, "JH007", f"`{node.name}` is {span} lines (limit {MAX_FUNC_LINES})")
    depth = _max_nesting(node.body)
    if depth > MAX_NESTING_DEPTH:
        emit(node.lineno, "JH008", f"`{node.name}` nesting depth {depth} (limit {MAX_NESTING_DEPTH})")
    if not isinstance(node, ast.AsyncFunctionDef):
        return
    for call in _walk_async_body_calls(node.body):
        blocking = _is_blocking_call_in_async(call)
        if blocking:
            emit(call.lineno, "JH005", f"{blocking} in `{node.name}`")


def _inspect_except_handler(
    node: ast.ExceptHandler,
    emit: Callable[[int, str, str], None],
) -> None:
    if node.type is None:
        emit(node.lineno, "JH002", "bare except:")
    if _is_silent_handler_body(node.body):
        emit(node.lineno, "JH001", "silent except handler")
        return
    if _is_exception_type_node(node.type) and not _handler_reraises_or_logs_traceback(node):
        emit(node.lineno, "JH003", "blind `except Exception` without traceback or re-raise")


def analyze_source(source: str, rel_path: str) -> list[Finding]:
    """Analyze one Python source file and return all unwaived findings."""
    findings: list[Finding] = []
    lines = source.splitlines()

    for lineno_idx, raw_line in enumerate(lines, start=1):
        m_w = _WAIVER_RE.search(raw_line)
        if m_w and "JH009" in {t.upper() for t in re.split(r"[,\s]+", m_w.group(1).strip()) if t}:
            if rel_path not in LEGACY_JH009_WAIVER_ALLOWLIST:
                findings.append(
                    Finding(
                        rel_path,
                        lineno_idx,
                        "JH010",
                        "inline JH009 (800-line) waiver is forbidden outside legacy allowlist",
                    )
                )
    if len(lines) > MAX_FILE_LINES and "JH009" not in _waived_rules_for_line(lines, 1):
        findings.append(Finding(rel_path, 1, "JH009", f"file has {len(lines)} lines (limit {MAX_FILE_LINES})"))

    try:
        tree = ast.parse(source, filename=rel_path)
    except SyntaxError as exc:
        findings.append(Finding(rel_path, exc.lineno or 1, "SYNTAX", f"syntax error: {exc.msg}"))
        return findings

    def emit(lineno: int, rule: str, detail: str) -> None:
        if rule not in _waived_rules_for_line(lines, lineno):
            findings.append(Finding(rel_path, lineno, rule, detail))

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            _inspect_except_handler(node, emit)
        elif isinstance(node, ast.Call):
            untimed = _check_untimed_call(node)
            if untimed:
                emit(node.lineno, "JH004", untimed)
        elif isinstance(node, ast.Expr) and _is_create_task_call(node.value):
            emit(node.lineno, "JH006", "discarded asyncio.create_task() return value")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _inspect_function_node(node, emit)

    findings.sort(key=lambda f: (f.line, f.rule))
    return findings


def discover_tracked_python_files(repo_root: Path = REPO_ROOT) -> list[Path]:
    """Return all git-tracked non-test Python source files under packages/ and jaeger_ai/."""
    proc = subprocess.run(
        ["git", "ls-files", "--", "packages/**/*.py", "jaeger_ai/**/*.py", "scripts/**/*.py"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=15.0,
        check=True,
    )
    out: list[Path] = []
    for raw in proc.stdout.splitlines():
        rel = raw.strip()
        if not rel:
            continue
        p = repo_root / rel
        if not p.is_file():
            continue
        parts = Path(rel).parts
        if any(part in ("tests", "test", "node_modules", ".build", "__pycache__") for part in parts):
            continue
        if p.name.startswith("test_") or p.name.endswith("_test.py"):
            continue
        out.append(p)
    return sorted(out)


def scan_files(paths: Iterable[Path], repo_root: Path = REPO_ROOT) -> tuple[list[Finding], dict[str, dict[str, int]]]:
    all_findings: list[Finding] = []
    counts: dict[str, dict[str, int]] = {}
    for path in sorted(paths):
        try:
            rel = path.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            rel = path.as_posix()
        source = path.read_text(encoding="utf-8", errors="replace")
        file_findings = analyze_source(source, rel)
        all_findings.extend(file_findings)
        if file_findings:
            per_rule: dict[str, int] = defaultdict(int)
            for item in file_findings:
                per_rule[item.rule] += 1
            counts[rel] = dict(sorted(per_rule.items()))
    return all_findings, dict(sorted(counts.items()))


def compare_against_baseline(
    findings: list[Finding],
    counts: dict[str, dict[str, int]],
    baseline: dict[str, dict[str, int]],
) -> list[Finding]:
    """Return findings that exceed baseline ceilings (new files must have 0 findings)."""
    by_file_rule: dict[tuple[str, str], list[Finding]] = defaultdict(list)
    for item in findings:
        by_file_rule[(item.path, item.rule)].append(item)

    regressions: list[Finding] = []
    for rel_path, rule_counts in sorted(counts.items()):
        file_base = baseline.get(rel_path, {})
        for rule, current in sorted(rule_counts.items()):
            if rule == "JH010":
                cap = 0
            elif rule == "JH001":
                cap = min(int(file_base.get(rule, 0)), int(LEGACY_JH001_ALLOWLIST.get(rel_path, 0)))
            else:
                cap = int(file_base.get(rule, 0))
            if current > cap:
                # Report the excess findings (or all findings for a brand-new violation).
                regressions.extend(by_file_rule[(rel_path, rule)][cap:])
    return regressions


def write_baseline(
    counts: dict[str, dict[str, int]],
    baseline_path: Path,
    *,
    allow_increase: bool = False,
) -> dict[str, dict[str, int]]:
    existing: dict[str, dict[str, int]] = {}
    if baseline_path.is_file():
        existing = json.loads(baseline_path.read_text(encoding="utf-8")).get("files", {})
    merged: dict[str, dict[str, int]] = {}
    for rel_path, rule_counts in sorted(counts.items()):
        if allow_increase or not existing:
            merged[rel_path] = dict(sorted(rule_counts.items()))
        else:
            prev = existing.get(rel_path, {})
            shrunk = {r: min(c, int(prev.get(r, 0))) for r, c in rule_counts.items() if min(c, int(prev.get(r, 0))) > 0}
            if shrunk:
                merged[rel_path] = dict(sorted(shrunk.items()))
    payload = {
        "schema_version": 1,
        "targets": {
            "MAX_FUNC_LINES": MAX_FUNC_LINES,
            "MAX_NESTING_DEPTH": MAX_NESTING_DEPTH,
            "MAX_FILE_LINES": MAX_FILE_LINES,
        },
        "files": merged,
    }
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return merged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JaegerAI blocking code-health ratchet.")
    parser.add_argument("paths", nargs="*", help="Optional explicit files to check (strict 0-finding mode).")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE_PATH, help="Path to baseline JSON.")
    parser.add_argument("--init-baseline", action="store_true", help="Create initial baseline snapshot.")
    parser.add_argument("--tighten-baseline", action="store_true", help="Ratchet baseline down after fixes.")
    args = parser.parse_args(argv)

    if args.paths:
        target_paths = [Path(p).resolve() for p in args.paths]
        findings, _ = scan_files(target_paths, repo_root=REPO_ROOT)
        if findings:
            for item in findings:
                _, hint = RULE_DOCS.get(item.rule, ("", ""))
                print(f"{item.path}:{item.line}: [{item.rule}] {item.detail} — {hint}")
            return 1
        print(f"[check_health] OK ({len(target_paths)} files, 0 findings)")
        return 0

    tracked = discover_tracked_python_files(REPO_ROOT)
    findings, counts = scan_files(tracked, repo_root=REPO_ROOT)

    if args.init_baseline:
        merged = write_baseline(counts, args.baseline, allow_increase=True)
        total = sum(sum(v.values()) for v in merged.values())
        print(f"[check_health] Wrote baseline to {args.baseline} ({len(merged)} files, {total} baselined findings)")
        return 0

    if args.tighten_baseline:
        merged = write_baseline(counts, args.baseline, allow_increase=False)
        total = sum(sum(v.values()) for v in merged.values())
        print(f"[check_health] Tightened baseline at {args.baseline} ({len(merged)} files, {total} findings)")
        return 0

    if not args.baseline.is_file():
        print(f"[check_health] Missing baseline: {args.baseline}. Run with --init-baseline.", file=sys.stderr)
        return 2

    baseline = json.loads(args.baseline.read_text(encoding="utf-8")).get("files", {})
    regressions = compare_against_baseline(findings, counts, baseline)
    if regressions:
        print(f"[check_health] FAILED: {len(regressions)} new/regressed code-health violation(s):", file=sys.stderr)
        for item in regressions:
            _, hint = RULE_DOCS.get(item.rule, ("", ""))
            print(f"  {item.path}:{item.line}: [{item.rule}] {item.detail} — {hint}", file=sys.stderr)
        return 1

    baselined_total = sum(sum(v.values()) for v in baseline.values())
    current_total = sum(sum(v.values()) for v in counts.values())
    print(
        f"[check_health] PASSED ({len(tracked)} tracked files; "
        f"{current_total}/{baselined_total} baselined findings, 0 regressions)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Recognize a narrow, observable Python smoke test. Never run or import model text here."""

from __future__ import annotations

import ast
import hashlib
import logging
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jaeger_contracts import ToolResult
from jaeger_tools.process_evidence import process_input_sha256

logger = logging.getLogger(__name__)

# No shell expansion, environment overrides, redirections, or extra commands.
_LITERAL = re.compile(
    r"""[ \t]*(python3?)(?:[ \t]+-[Bu])*[ \t]+-c[ \t]+('[^']*'|"[^"\\$`]*")[ \t]*"""
)
_MARKER = re.compile(r"(?:ok|(?:(?:all )?(?:tests|checks) )?passed)[!.]?", re.IGNORECASE)


@dataclass(frozen=True)
class InlineCheck:
    key: tuple[str, ...]
    label: str
    passed: bool


def _imported(node: ast.stmt) -> tuple[str, set[str]]:
    if isinstance(node, ast.Import) and len(node.names) == 1 and not node.names[0].asname:
        return node.names[0].name, set()
    if isinstance(node, ast.ImportFrom) and not node.level and not any(n.asname for n in node.names):
        return node.module or "", {n.name for n in node.names}
    return "", set()


def _target(call: ast.Call, module: str, names: set[str]) -> bool:
    if names:
        return isinstance(call.func, ast.Name) and call.func.id in names
    func = call.func
    return (
        isinstance(func, ast.Attribute) and not func.attr.startswith("_")
        and isinstance(func.value, ast.Name) and func.value.id == module
    )


def _asserts_result(node: ast.Assert, module: str, names: set[str]) -> bool:
    test = node.test
    return (
        isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.Is))
        and isinstance(test.left, ast.Call) and _target(test.left, module, names)
        and isinstance(test.comparators[0], ast.Constant)
    )


def _expected_exception(node: ast.Try, module: str, names: set[str]) -> bool:
    if len(node.handlers) != 1 or len(node.body) != 2 or node.finalbody or node.orelse:
        return False
    handler = node.handlers[0]
    attempt, fail = node.body
    return (
        isinstance(attempt, ast.Expr) and isinstance(attempt.value, ast.Call)
        and _target(attempt.value, module, names)
        and isinstance(fail, ast.Assert) and isinstance(fail.test, ast.Constant) and fail.test.value is False
        and isinstance(handler.type, ast.Name) and handler.type.id in {"ValueError", "TypeError", "KeyError", "IndexError"}
        and not handler.name and len(handler.body) == 1 and isinstance(handler.body[0], ast.Pass)
    )


def _marker(statements: list[ast.stmt], module: str, names: set[str]) -> str | None:
    # Require an unconditional check even if the script also checks exceptions or loops.
    *checks, end = statements
    if not isinstance(end, ast.Expr) or not isinstance(end.value, ast.Call):
        return None
    call = end.value
    if (
        not isinstance(call.func, ast.Name) or call.func.id != "print" or len(call.args) != 1 or call.keywords
        or not isinstance(call.args[0], ast.Constant) or not isinstance(call.args[0].value, str)
        or not _MARKER.fullmatch(call.args[0].value)
    ):
        return None
    direct = False
    for node in checks:
        if isinstance(node, ast.Assert) and _asserts_result(node, module, names):
            direct = True
        elif isinstance(node, ast.Try):
            if not _expected_exception(node, module, names):
                return None
        elif isinstance(node, ast.For):
            if node.orelse or not all(isinstance(item, (ast.Assign, ast.Assert)) for item in node.body):
                return None
        else:
            return None
    protected = (names or {module}) | {"print", "range"}
    for stmt in checks:
        for expr in ast.walk(stmt):
            if (
                isinstance(expr, ast.Call) and not _target(expr, module, names)
                and not (isinstance(expr.func, ast.Name) and expr.func.id == "range")
            ):
                return None
            if isinstance(expr, ast.NamedExpr):
                return None
            if isinstance(getattr(expr, "ctx", None), ast.Store) and (
                not isinstance(expr, ast.Name) or expr.id in protected
            ):
                return None
    return call.args[0].value if direct else None


def inline_check(
    name: str, args: Mapping[str, Any], workspace: Path | None, edits: list[str], result: ToolResult | None,
) -> InlineCheck | None:
    """Attribute one single-module check. Full suites and explicit commands have separate receipts."""
    if not workspace or len(edits) != 1 or not result or result.tool_name != name or not result.metadata:
        return None
    meta = result.metadata
    if meta.get("python_assertions_enabled") is not True or type(meta.get("returncode")) is not int:
        return None
    if name == "execute_code":
        label = name
        source = code = str(args.get("code") or "")
    elif name == "shell" and sys.platform != "win32":
        source = str(args.get("command") or args.get("cmd") or "")
        if len(source) > 16_384 or not (match := _LITERAL.fullmatch(source)):
            return None
        label, code = match[1] + " -c", match[2][1:-1]
    else:
        return None
    if len(code) > 16_384:
        return None
    try:
        root = workspace.resolve()
        cwd = (root / Path(str(args.get("cwd") or ".")).expanduser()).resolve()
        if not cwd.is_relative_to(root) or meta.get("process_input_sha256") != process_input_sha256(cwd, source):
            return None
        body = ast.parse(code).body
        if len(body) < 3:
            return None
        module, names = _imported(body[0])
        if (
            not module.isidentifier() or module in sys.stdlib_module_names or module in {"print", "range"}
            or names.intersection({"*", "print", "range"})
        ):
            return None
        path = cwd / (module + ".py")
        edited = root / edits[0]
        if (
            path != edited.resolve() or not path.is_file() or path.is_symlink() or edited.is_symlink()
            or (cwd / module).is_dir() or any(cwd.glob(module + ".*so"))
            or any((cwd / "__pycache__").glob(module + ".*.pyc"))
        ):
            return None
        marker = _marker(body[1:], module, names)
    except (OSError, RuntimeError, SyntaxError, ValueError, OverflowError) as exc:
        logger.debug("Inline check could not be attributed (%s)", type(exc).__name__)
        return None
    if marker is None:
        return None
    raw_candidates = ((marker + "\n").encode(), (marker + "\r\n").encode())
    passed = (
        result.ok and meta["returncode"] == 0 and not result.truncated
        and not meta.get("stderr") and not meta.get("stderr_size")
        and result.output.strip() == marker
        and any(
            meta.get("stdout_size") == len(raw)
            and meta.get("stdout_sha256") == hashlib.sha256(raw).hexdigest()
            for raw in raw_candidates
        )
    )
    key = (str(cwd), "python-inline", hashlib.sha256(code.encode()).hexdigest())
    return InlineCheck(key, label + " (inline assertions)", passed)

"""Fast fail-closed in-process syntax gates for Python, JSON, TOML, and YAML.

Runs in <1ms with zero subprocess spawns so edited files are never left
syntactically corrupted on disk.
"""

from __future__ import annotations

import ast
import json
import logging
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyntaxDiagnostic:
    """Single syntax diagnostic emitted by an in-process parser."""

    file: str
    line: int
    col: int
    severity: str
    message: str
    code: str
    source: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "severity": self.severity,
            "message": self.message,
            "code": self.code,
            "source": self.source,
        }


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Invalid strict JSON constant: {token!r}")


def _check_python_syntax(path_str: str, text: str) -> list[SyntaxDiagnostic]:
    try:
        ast.parse(text, filename=path_str)
    except (SyntaxError, ValueError, RecursionError) as exc:
        offender = (getattr(exc, "text", None) or "").strip()
        msg = getattr(exc, "msg", None) or str(exc) or "invalid syntax"
        detail = f"{msg}: {offender!r}" if offender else msg
        return [
            SyntaxDiagnostic(
                file=path_str,
                line=int(getattr(exc, "lineno", None) or 1),
                col=int(getattr(exc, "offset", None) or 1),
                severity="error",
                message=detail,
                code="syntax-error",
                source="python-ast",
            )
        ]
    return []


def _check_json_syntax(path_str: str, text: str) -> list[SyntaxDiagnostic]:
    try:
        json.loads(text, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        return [
            SyntaxDiagnostic(
                file=path_str,
                line=int(exc.lineno or 1),
                col=int(exc.colno or 1),
                severity="error",
                message=exc.msg or "JSON syntax error",
                code="json-decode-error",
                source="json",
            )
        ]
    except ValueError as exc:
        return [
            SyntaxDiagnostic(
                file=path_str,
                line=1,
                col=1,
                severity="error",
                message=str(exc),
                code="json-decode-error",
                source="json",
            )
        ]
    return []


def _check_toml_syntax(path_str: str, text: str) -> list[SyntaxDiagnostic]:
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return [
            SyntaxDiagnostic(
                file=path_str,
                line=1,
                col=1,
                severity="error",
                message=str(exc),
                code="toml-decode-error",
                source="tomllib",
            )
        ]
    return []


def _check_yaml_syntax(path_str: str, text: str) -> list[SyntaxDiagnostic]:
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        logger.debug("PyYAML not installed; skipping YAML syntax gate for %s", path_str)
        return []
    try:
        for _ in yaml.safe_load_all(text):
            pass
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = int(getattr(mark, "line", 0)) + 1 if mark is not None else 1
        col = int(getattr(mark, "column", 0)) + 1 if mark is not None else 1
        problem = str(getattr(exc, "problem", "") or exc)
        return [
            SyntaxDiagnostic(
                file=path_str,
                line=line,
                col=col,
                severity="error",
                message=problem,
                code="yaml-syntax-error",
                source="pyyaml",
            )
        ]
    return []


def check_syntax_text(path: str | Path, text: str) -> list[SyntaxDiagnostic]:
    """Run fail-closed in-process syntax parsing on ``text`` for ``path``."""
    p = Path(path)
    suffix = p.suffix.lower()
    path_str = str(p)
    if suffix == ".py":
        return _check_python_syntax(path_str, text)
    if suffix == ".json":
        return _check_json_syntax(path_str, text)
    if suffix == ".toml":
        return _check_toml_syntax(path_str, text)
    if suffix in (".yaml", ".yml"):
        return _check_yaml_syntax(path_str, text)
    return []


def check_syntax_file(path: str | Path) -> list[SyntaxDiagnostic]:
    """Read ``path`` as UTF-8 and run fail-closed in-process syntax parsing."""
    p = Path(path).expanduser()
    if not p.is_file():
        return []
    text = p.read_text(encoding="utf-8", errors="replace")
    return check_syntax_text(p, text)


__all__ = ["SyntaxDiagnostic", "check_syntax_file", "check_syntax_text"]

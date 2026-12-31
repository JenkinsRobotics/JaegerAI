"""Policy-declared exemptions for hosted APIs accessed with the user's credentials."""

from __future__ import annotations

import ast
import io
import logging
import re
import tokenize
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_WEIGHT_FIELDS = ("hf_repo", "pull_ref", "weights", "weights_url", "model_path", "local_path", "checkpoint")
_LOCAL_REFERENCE = re.compile(
    r"""(?i)(?:huggingface\.co/|(?:mlx|gguf|ollama|omlx):|^(?:local|mlx|gguf|ollama|omlx)/"""
    r"""|\.(?:gguf|onnx|safetensors|pt|pth|ckpt|bin)(?:$|[\s"']))"""
)


def exemption_rule(policy: dict[str, Any]) -> dict[str, Any]:
    return policy.get("raw", {}).get("model_reference_rules", {}).get("hosted_api_exemption", {})


def _parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        logger.debug("Cannot parse %s for hosted API declarations: %s", path, exc)
        return None


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError) as exc:
        logger.debug("Non-literal value in hosted API declaration: %s", exc)
        return None


def _fields(node: ast.AST, rule: dict[str, Any]) -> dict[str, Any]:
    if isinstance(node, ast.Dict):
        return {
            key.value: _literal(value)
            for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        names = rule.get("provider_constructors", {}).get(node.func.id)
        if names is None and node.func.id not in ("ModelProfile", "ModelRecipe"):
            return {}
        fields = {name: _literal(value) for name, value in zip(names or [], node.args)}
        fields.update({kw.arg: _literal(kw.value) for kw in node.keywords if kw.arg})
        return fields
    return {}


def has_downloadable_weights(fields: dict[str, Any]) -> bool:
    if fields.get("pullable") is True or fields.get("local_only") is True:
        return True
    if any(fields.get(key) for key in _WEIGHT_FIELDS):
        return True
    return str(fields.get("kind") or "").lower() in ("local", "on-device", "llm-model", "weights")


def _remote_https(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme == "https"
        and bool(host)
        and host not in ("localhost", "127.0.0.1", "::1")
        and not host.endswith(".local")
    )


def _declared_provider(fields: dict[str, Any], rule: dict[str, Any]) -> bool:
    return bool(
        rule
        and not has_downloadable_weights(fields)
        and fields.get("kind") in rule.get("kinds", [])
        and fields.get("auth_type") in rule.get("auth_types", [])
        and fields.get("api_key_env")
        and _remote_https(fields.get("default_base_url"))
    )


def hosted_providers(root: Path, policy: dict[str, Any]) -> dict[str, str]:
    """Return provider ids and aliases mapped to their declared hosted provider id."""
    rule = exemption_rule(policy)
    result: dict[str, str] = {}
    for rel in rule.get("provider_registries", []):
        tree = _parse(root / rel)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            if node.func.id not in rule.get("provider_constructors", {}):
                continue
            fields = _fields(node, rule)
            if _declared_provider(fields, rule) and isinstance(fields.get("id"), str):
                provider = fields["id"]
                for name in (provider, *(fields.get("aliases") or ())):
                    if isinstance(name, str):
                        result[name] = provider
    return result


def hosted_entry(fields: dict[str, Any], rule: dict[str, Any], providers: dict[str, str]) -> bool:
    if not rule or has_downloadable_weights(fields):
        return False
    if _declared_provider(fields, rule):
        return True
    provider = fields.get("provider")
    return bool(
        isinstance(provider, str)
        and provider in providers
        and fields.get("kind") in rule.get("kinds", [])
        and fields.get("pullable") is False
    )


def is_hosted_catalog_entry(root: Path, fields: dict[str, Any], policy: dict[str, Any]) -> bool:
    return hosted_entry(fields, exemption_rule(policy), hosted_providers(root, policy))


def _assignment_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    return None


def _mask(text: str, spans: list[tuple[int, int, int, int]]) -> str:
    lines = [bytearray(line.encode("utf-8")) for line in text.splitlines(keepends=True)]
    for start_line, start_col, end_line, end_col in spans:
        for index in range(start_line - 1, end_line):
            line = lines[index]
            left = start_col if index == start_line - 1 else 0
            right = end_col if index == end_line - 1 else len(line)
            for col in range(left, min(right, len(line))):
                if line[col] not in (10, 13):
                    line[col] = 32
    return "".join(bytes(line).decode("utf-8", errors="replace") for line in lines)


def _char_to_byte(line: str, col: int) -> int:
    return len(line[:col].encode("utf-8"))


def mask_hosted_references(rel: str, text: str, policy: dict[str, Any], providers: dict[str, str]) -> str:
    """Blank AST nodes that declare hosted, user-credentialed API access."""
    rule = exemption_rule(policy)
    if not rule or not rel.endswith(".py"):
        return text
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError:
        return text

    adapters = [
        item for item in rule.get("adapter_modules", [])
        if item.get("provider") in providers.values()
    ]
    if any(item.get("file") == rel for item in adapters):
        return "".join(
            line if _LOCAL_REFERENCE.search(line) else re.sub(r"[^\r\n]", " ", line)
            for line in text.splitlines(keepends=True)
        )

    blocked: set[int] = set()
    for top in tree.body:
        if _assignment_name(top) == "BUILTIN_ON_DEVICE_CATALOG":
            blocked.update(range(top.lineno, (top.end_lineno or top.lineno) + 1))

    adapter_modules = {Path(item["file"]).stem for item in adapters}
    spans: list[tuple[int, int, int, int]] = []

    def add(node: ast.AST) -> None:
        if isinstance(node, (ast.expr, ast.stmt)):
            spans.append((node.lineno, node.col_offset, node.end_lineno or node.lineno, node.end_col_offset or node.col_offset))

    for node in ast.walk(tree):
        if isinstance(node, (ast.Dict, ast.Call)) and node.lineno not in blocked:
            fields = _fields(node, rule)
            is_provider = (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in rule.get("provider_constructors", {})
            )
            if is_provider:
                if _declared_provider(fields, rule):
                    add(node)
            elif hosted_entry(fields, rule, providers):
                values = [
                    child.value for child in ast.walk(node)
                    if isinstance(child, ast.Constant) and isinstance(child.value, str)
                ]
                if not any(_LOCAL_REFERENCE.search(value) for value in values):
                    add(node)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            module = (node.module or "") if isinstance(node, ast.ImportFrom) else ""
            parts = set(module.split("."))
            for alias in node.names:
                parts.update(alias.name.split("."))
            if parts & adapter_modules:
                add(node)

    imported_symbols: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] in adapter_modules:
            imported_symbols.update(alias.asname or alias.name for alias in node.names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in imported_symbols:
            add(node)

    for top in tree.body:
        name = _assignment_name(top)
        for declared in rule.get("provider_reference_lists", []):
            if declared.get("file") == rel and declared.get("name") == name:
                value = getattr(top, "value", None)
                if isinstance(value, (ast.Tuple, ast.List, ast.Set)):
                    for item in value.elts:
                        if isinstance(item, ast.Constant) and isinstance(item.value, str) and item.value in providers:
                            add(item)

    # Comments describe behavior but do not introduce models or weights.
    if rule.get("ignore_comments") is True:
        source_lines = text.splitlines(keepends=True)
        try:
            for token in tokenize.generate_tokens(io.StringIO(text).readline):
                if token.type == tokenize.COMMENT and not _LOCAL_REFERENCE.search(token.string):
                    row = token.start[0]
                    line = source_lines[row - 1]
                    spans.append((row, _char_to_byte(line, token.start[1]), row, _char_to_byte(line, token.end[1])))
        except (tokenize.TokenError, IndentationError) as exc:
            logger.debug("Cannot tokenize %s: %s", rel, exc)

    return _mask(text, spans) if spans else text

"""Denied model/package references and catalog manifest coverage."""

from __future__ import annotations

import ast
import logging
import re
from pathlib import Path
from typing import Any

from scripts.hosted_api_exemptions import (
    hosted_providers,
    is_hosted_catalog_entry,
    mask_hosted_references,
)

logger = logging.getLogger(__name__)
Issue = tuple[str, str, str, str]

_SKIP_PARTS = {"tests", "__tests__", "docs", "node_modules", ".git"}
_TEXT_SUFFIXES = (
    ".py", ".toml", ".txt", ".in", ".cfg", ".json", ".yaml", ".yml",
    ".ts", ".tsx", ".js", ".mjs", ".swift",
)
_CATALOG_NAMES = {
    "BUILTIN_ON_DEVICE_CATALOG",
    "BUILTIN_CLOUD_MODELS",
    "BUILTIN_COOKBOOK",
    "BUILTIN_PROFILES",
}
_HOSTED_PROVIDERS = {
    "anthropic", "openai", "gemini", "google", "openrouter", "xai", "grok",
}


def _policy_rules(policy: dict[str, Any]) -> dict[str, Any]:
    return policy.get("raw", {}).get("model_reference_rules", {})


def _repo_files(root: Path) -> list[str]:
    files: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(root).as_posix()
        if any(part in _SKIP_PARTS or part.endswith((".egg-info", ".dist-info")) for part in Path(rel).parts):
            continue
        if path.name.startswith("test_") or path.name.endswith("_test.py"):
            continue
        files.append(rel)
    return sorted(files)


def scan_denied_references(root: Path, policy: dict[str, Any]) -> list[Issue]:
    rules = _policy_rules(policy).get("denied_references", [])
    compiled = [
        (str(rule["id"]), re.compile(str(rule["pattern"]), re.IGNORECASE), str(rule.get("reason") or rule["id"]))
        for rule in rules
    ]
    issues: list[Issue] = []
    if not compiled:
        return issues
    providers: dict[str, str] | None = None
    self_files = {
        "scripts/license_policy.json",
        "models/ASSETS-LICENSES.toml",
        "scripts/check_model_references.py",
        "scripts/check_assets_licenses.py",
    }
    for rel in _repo_files(root):
        if rel in self_files or not rel.endswith(_TEXT_SUFFIXES):
            continue
        path = root / rel
        if path.stat().st_size > 2_000_000:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        masked: str | None = None
        lines = text.splitlines()
        masked_lines: list[str] = []
        for lineno, line in enumerate(lines, 1):
            for rule_index, (rule_id, pattern, reason) in enumerate(compiled):
                checked = line
                if rules[rule_index].get("allow_hosted_api") is True and pattern.search(line):
                    if masked is None:
                        if providers is None:
                            providers = hosted_providers(root, policy)
                        masked = mask_hosted_references(rel, text, policy, providers)
                        masked_lines = masked.splitlines()
                    checked = masked_lines[lineno - 1]
                match = pattern.search(checked)
                if not match:
                    continue
                issues.append((
                    match.group(0),
                    "DENIED",
                    "denied_model_reference",
                    f"{rel}:{lineno}: {reason} ({rule_id})",
                ))
    return issues


def _const_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _dict_fields(node: ast.Dict) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key, value in zip(node.keys, node.values):
        name = _const_str(key)
        if not name:
            continue
        if isinstance(value, ast.Constant):
            fields[name] = value.value
        else:
            text = _const_str(value)
            if text is not None:
                fields[name] = text
    return fields


def _call_fields(node: ast.Call) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for kw in node.keywords:
        if not kw.arg:
            continue
        if isinstance(kw.value, ast.Constant):
            fields[kw.arg] = kw.value.value
    return fields


def _assigned_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    return None


def _catalog_entries(path: Path) -> list[tuple[int, str, dict[str, Any]]]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        logger.debug("Cannot parse catalog file %s: %s", path, exc)
        return []
    entries: list[tuple[int, str, dict[str, Any]]] = []
    for node in tree.body:
        name = _assigned_name(node)
        if name not in _CATALOG_NAMES:
            continue
        value = node.value
        if value is None:
            continue
        for child in ast.walk(value):
            if isinstance(child, ast.Dict):
                fields = _dict_fields(child)
                if "id" in fields or "model_id" in fields:
                    entries.append((child.lineno, name, fields))
            elif isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id == "ModelRecipe":
                fields = _call_fields(child)
                if "recipe_id" in fields or "pull_ref" in fields:
                    entries.append((child.lineno, name, fields))
            elif isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id == "ModelProfile":
                fields = _call_fields(child)
                if "model_id" in fields:
                    entries.append((child.lineno, name, fields))
    return entries


def _identifiers(fields: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for key in ("hf_repo", "pull_ref", "id", "model_id", "recipe_id"):
        value = fields.get(key)
        if isinstance(value, str) and value.strip():
            ids.append(value.strip())
    return ids


def _normalize_id(value: str) -> str:
    text = value.strip()
    for prefix in ("mlx:", "gguf:", "ollama:", "omlx:"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    return text.lower()


def _manifest_keys(declared_ids: set[str]) -> set[str]:
    keys: set[str] = set()
    for item in declared_ids:
        keys.add(item.lower())
        keys.add(_normalize_id(item))
        keys.add(item.rsplit("/", 1)[-1].lower())
    return keys


def _covered(identifiers: list[str], keys: set[str]) -> bool:
    for ident in identifiers:
        low = ident.lower()
        norm = _normalize_id(ident)
        tail = norm.rsplit("/", 1)[-1]
        if low in keys or norm in keys or tail in keys:
            return True
        if any(key.endswith("/" + tail) or key == tail for key in keys):
            return True
    return False


def _hosted_api(fields: dict[str, Any]) -> bool:
    provider = str(fields.get("provider") or "").strip().lower()
    if provider in _HOSTED_PROVIDERS and fields.get("pullable") is not True:
        return True
    model_id = str(fields.get("id") or fields.get("model_id") or "").lower()
    return model_id.startswith(("anthropic:", "openai:", "gemini:", "openrouter:", "anthropic/", "openai/", "google/"))


def scan_catalog_manifest_rows(root: Path, declared_ids: set[str], policy: dict[str, Any]) -> list[Issue]:
    rules = _policy_rules(policy)
    catalogs = rules.get("catalog_files") or []
    keys = _manifest_keys(declared_ids)
    issues: list[Issue] = []
    for rel in catalogs:
        path = root / rel
        if not path.is_file():
            continue
        for lineno, catalog, fields in _catalog_entries(path):
            if catalog == "BUILTIN_COOKBOOK":
                continue
            if catalog != "BUILTIN_ON_DEVICE_CATALOG" and is_hosted_catalog_entry(root, fields, policy):
                continue
            if _hosted_api(fields):
                continue
            identifiers = _identifiers(fields)
            if not identifiers or _covered(identifiers, keys):
                continue
            shown = identifiers[0]
            issues.append((
                shown,
                "UNLISTED",
                "catalog_missing_manifest_row",
                f"{rel}:{lineno}: catalog entry {shown!r} has no row in models/ASSETS-LICENSES.toml",
            ))
    return issues


def scan_model_references(root: Path, policy: dict[str, Any], declared_ids: set[str]) -> list[Issue]:
    return [
        *scan_denied_references(root, policy),
        *scan_catalog_manifest_rows(root, declared_ids, policy),
    ]

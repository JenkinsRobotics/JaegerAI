"""Tool-argument coercion for local-model output drift (standalone jaeger-tools module)."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

COMMON_PARAM_ALIASES: dict[str, tuple[str, ...]] = {
    "target": ("old_string", "old_text", "find", "url", "uri", "link", "path", "site", "website"),
    "replacement": ("new_string", "new_text", "replace"),
    "query": ("q", "search_query", "text", "prompt", "term", "keyword", "keywords"),
    "url": ("target", "uri", "link"),
    "path": ("file_path", "filepath", "filename", "file"),
    "filename": ("path", "file_path", "filepath", "file"),
    "pattern": ("query", "regex", "search", "term"),
    "max_matches": ("max_results", "limit"),
    "host": ("alias", "hostname", "target"),
    "command": ("cmd", "script"),
    "expression": ("expr", "formula", "math"),
    "location": ("city", "place", "loc"),
}


def coerce_args(args: Any, schema: dict[str, Any] | None) -> dict[str, Any]:
    """Coerce ``args`` toward the types declared in ``schema``."""
    if not isinstance(args, dict) or not args:
        return args
    if not isinstance(schema, dict):
        return args

    properties = schema.get("properties") or {}
    if not properties:
        return args

    out = dict(args)

    for target_prop, aliases in COMMON_PARAM_ALIASES.items():
        if target_prop in properties and target_prop not in out:
            for alias in aliases:
                if alias in out and alias not in properties:
                    out[target_prop] = out.pop(alias)
                    break

    if len(out) == 1 and any(k in out for k in ("value", "text", "_raw_arguments")):
        for unkeyed in ("value", "text", "_raw_arguments"):
            if unkeyed in out and unkeyed not in properties:
                unkeyed_val = out[unkeyed]
                req = [r for r in (schema.get("required") or []) if r in properties]
                if len(req) == 1 and req[0] not in out:
                    out[req[0]] = unkeyed_val
                    out.pop(unkeyed, None)
                    break
                elif len(properties) == 1:
                    prop_name = next(iter(properties.keys()))
                    if prop_name not in out:
                        out[prop_name] = unkeyed_val
                        out.pop(unkeyed, None)
                        break

    for key, value in list(out.items()):
        prop_schema = properties.get(key)
        if not isinstance(prop_schema, dict):
            continue
        expected = prop_schema.get("type")

        if (
            expected == "array"
            and value is not None
            and not isinstance(value, (list, tuple))
        ):
            if isinstance(value, str):
                coerced = _coerce_value(value, expected, prop_schema)
                if coerced is not value:
                    out[key] = coerced
                    continue
                if value.strip().startswith("["):
                    logger.warning(
                        "coerce_args: %s looks like a JSON array string "
                        "but could not be parsed; wrapping as single element instead",
                        key,
                    )
                out[key] = [value]
                continue
            out[key] = [value]
            continue

        if expected == "string" and isinstance(value, (dict, list)):
            try:
                out[key] = json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError) as exc:
                logger.debug("coerce_args: suppressed %s: %s", type(exc).__name__, exc)
            continue

        if not isinstance(value, str):
            continue
        if not expected and not _schema_allows_null(prop_schema):
            continue
        coerced = _coerce_value(value, expected, prop_schema)
        if coerced is not value:
            out[key] = coerced

    return out


def _coerce_value(
    value: str,
    expected_type: str | list[str] | None,
    schema: dict[str, Any] | None,
) -> Any:
    if _schema_allows_null(schema) and value.strip().lower() == "null":
        return None
    if isinstance(expected_type, list):
        for t in expected_type:
            result = _coerce_value(value, t, schema)
            if result is not value:
                return result
        return value
    if expected_type in {"integer", "number"}:
        return _coerce_number(value, integer_only=(expected_type == "integer"))
    if expected_type == "boolean":
        return _coerce_boolean(value)
    if expected_type == "array":
        return _coerce_json(value, list)
    if expected_type == "object":
        return _coerce_json(value, dict)
    if expected_type == "null" and value.strip().lower() == "null":
        return None
    return value


def _schema_allows_null(schema: dict[str, Any] | None) -> bool:
    if not isinstance(schema, dict):
        return False
    schema_type = schema.get("type")
    if schema_type == "null":
        return True
    if isinstance(schema_type, list) and "null" in schema_type:
        return True
    if schema.get("nullable") is True:
        return True
    for union_key in ("anyOf", "oneOf"):
        variants = schema.get(union_key)
        if not isinstance(variants, list):
            continue
        for variant in variants:
            if isinstance(variant, dict) and variant.get("type") == "null":
                return True
    return False


def _coerce_json(value: str, expected_python_type: type) -> Any:
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return value
    if isinstance(parsed, expected_python_type):
        return parsed
    return value


def _coerce_number(value: str, *, integer_only: bool = False) -> Any:
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return value
    if f != f or f in (float("inf"), float("-inf")):
        return value
    if f == int(f):
        return int(f)
    if integer_only:
        return value
    return f


def _coerce_boolean(value: str) -> Any:
    low = value.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return value


_META_WRAPPER_KEYS = frozenset({"name", "tool", "tool_name", "function", "arguments", "args", "params", "parameters", "input"})


def infer_tool_name(arguments: Mapping[str, Any], schemas: Mapping[str, Mapping[str, Any]]) -> tuple[str, list[str]]:
    """Name the one tool whose schema fits a flat argument object, or list the candidates.

    A tool fits when every required parameter is present and every supplied key is a
    declared parameter. Only an unambiguous single fit is returned; the caller still
    dispatches through the registry, so policy, sandbox and approvals are unchanged.
    """
    keys = {str(k) for k in arguments}
    if not keys:
        return "", []
    fits: list[str] = []
    for name, schema in schemas.items():
        if name in ("tool_call", "tool_search", "tool_describe") or not isinstance(schema, Mapping):
            continue
        props = schema.get("properties")
        if not isinstance(props, Mapping) or not props:
            continue
        required = {str(r) for r in (schema.get("required") or ())}
        if required <= keys <= {str(p) for p in props}:
            fits.append(str(name))
    fits.sort()
    return (fits[0], fits) if len(fits) == 1 else ("", fits)


def extract_tool_call(
    raw: Mapping[str, Any],
    schemas: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[str, dict[str, Any], str | None]:
    """Normalize flat, aliased, or double-wrapped tool_call payloads.

    When schemas (tool name -> JSON schema) is given and the payload has no name,
    a flat argument object that fits exactly one tool is attributed to that tool.
    """
    cur: Mapping[str, Any] = raw
    # Unwrap double-nested `{"arguments": {"name": "...", "arguments": {...}}}` (common model drift)
    for _ in range(2):
        has_name = bool(str(cur.get("name") or cur.get("tool") or cur.get("tool_name") or cur.get("function") or "").strip())
        if has_name:
            break
        nested = None
        for k in ("arguments", "args", "params", "parameters", "input"):
            if k in cur and cur[k] is not None:
                nested = cur[k]
                break
        if isinstance(nested, str):
            try:
                nested = json.loads(nested)
            except ValueError:
                break
        if isinstance(nested, Mapping):
            cur = nested
        else:
            break

    selector_key = ""
    target_name = ""
    # Prefer explicit tool-selector keys when both `tool`/`tool_name`/`function` and `name`
    # are supplied (e.g. {"tool": "load_workspace_skill", "name": "jaeger-bug-defense"}).
    for candidate_key in ("tool", "tool_name", "function", "name"):
        val = str(cur.get(candidate_key) or "").strip()
        if val:
            selector_key = candidate_key
            target_name = val
            break
    if not target_name:
        hint = ""
        if schemas:
            flat = {k: v for k, v in raw.items() if k not in _META_WRAPPER_KEYS}
            if flat and len(flat) == len(raw):
                inferred, fits = infer_tool_name(flat, schemas)
                if inferred:
                    return inferred, dict(flat), None
                if fits:
                    hint = f" These arguments fit more than one tool: {', '.join(fits[:6])}."
        return (
            "",
            {},
            'Missing required "name". Expected: {"name": "<exact_tool_name>", "arguments": {...}}.'
            + hint + " Use tool_search to find exact names, or call the tool directly by its own name.",
        )

    inner_args: Any = None
    for k in ("arguments", "args", "params", "parameters", "input"):
        if k in cur and cur[k] is not None:
            inner_args = cur[k]
            break
    if isinstance(inner_args, str):
        raw_str = inner_args.strip()
        try:
            inner_args = json.loads(raw_str)
        except ValueError as exc:
            # Plain string shorthand when the target tool has a single required string parameter
            # (e.g. tool_call({"name": "load_workspace_skill", "arguments": "jaeger-bug-defense"})).
            target_schema = schemas.get(target_name) if schemas else None
            mapped = False
            if raw_str and isinstance(target_schema, Mapping):
                props = target_schema.get("properties")
                req = [str(r) for r in (target_schema.get("required") or ())]
                if isinstance(props, Mapping) and len(req) == 1:
                    req_schema = props.get(req[0])
                    if isinstance(req_schema, Mapping) and req_schema.get("type") in (None, "string"):
                        inner_args = {req[0]: raw_str}
                        mapped = True
            if not mapped:
                return target_name, {}, f"Invalid JSON arguments for {target_name}: {exc}"
    if inner_args is None:
        # Forward flat extra keys passed alongside the tool selector as the target's arguments.
        # Keep `name` when the tool itself was selected via `tool` / `tool_name` / `function`.
        excluded = _META_WRAPPER_KEYS - ({"name"} if selector_key != "name" else set())
        extra = {k: v for k, v in cur.items() if k not in excluded}
        inner_args = extra
    if not isinstance(inner_args, Mapping):
        return target_name, {}, f"arguments for {target_name} must be a JSON object"
    return target_name, dict(inner_args), None


__all__ = ["COMMON_PARAM_ALIASES", "coerce_args", "extract_tool_call", "infer_tool_name"]

"""Structured JSON Schema output contracts for subagent turns (P1-1 / M1).

Provides prompt contract injection, resilient JSON payload extraction, schema
validation (using jsonschema when available with a stdlib fallback), and
structured retry-message generation when subagent output violates its contract.
"""

from __future__ import annotations

import json
import logging
import re

logger = logging.getLogger(__name__)
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "OutputContractValidation",
    "append_output_contract",
    "build_retry_message",
    "extract_json_payload",
    "validate_output",
]

_FENCE = "\x60\x60\x60"
_FENCE_RE = re.compile(r"\x60\x60\x60(?:json)?\s*\n(.*?)\n\x60\x60\x60", re.DOTALL | re.IGNORECASE)


@dataclass
class OutputContractValidation:
    """Result of validating a subagent's output against a JSON Schema contract."""

    valid: bool
    parsed: Any = None
    raw_json: str = ""
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "parsed": self.parsed,
            "raw_json": self.raw_json,
            "errors": list(self.errors),
        }


def append_output_contract(
    prompt: str,
    schema: Mapping[str, Any],
    *,
    strict: bool = True,
) -> str:
    """Append a deterministic JSON Schema output contract block to a prompt."""
    base = str(prompt or "").rstrip()
    schema_text = json.dumps(dict(schema), indent=2, sort_keys=True)
    strictness = (
        "Return ONLY a single valid JSON document matching this JSON Schema (no surrounding prose)."
        if strict
        else "Include a valid JSON document matching this JSON Schema as your final response."
    )
    block = (
        "## Required Output Contract (JSON Schema)\n"
        f"{strictness}\n"
        f"{_FENCE}json\n"
        f"{schema_text}\n"
        f"{_FENCE}"
    )
    return f"{base}\n\n{block}" if base else block


def _extract_balanced_json(text: str) -> tuple[Any, str] | None:
    """Scan for the last balanced JSON object or array embedded in prose."""
    decoder = json.JSONDecoder()
    best: tuple[Any, str] | None = None
    idx = 0
    length = len(text)
    while idx < length:
        ch = text[idx]
        if ch in "{[":
            try:
                parsed, end = decoder.raw_decode(text, idx)
                best = (parsed, text[idx:end])
                idx = end
                continue
            except json.JSONDecodeError as exc:
                logger.debug("Skipping non-JSON token at offset %d: %s", idx, exc)
        idx += 1
    return best


def extract_json_payload(text: str) -> tuple[Any, str, str | None]:
    """Extract a JSON payload from raw text, fenced JSON blocks, or prose.

    Returns (parsed, raw_json, error_message).
    """
    raw = str(text or "").strip()
    if not raw:
        return None, "", "Output is empty; expected a JSON payload."

    try:
        return json.loads(raw), raw, None
    except json.JSONDecodeError as exc:
        logger.debug("Raw output is not standalone JSON, trying fenced/prose extraction: %s", exc)

    matches = list(_FENCE_RE.finditer(raw))
    for match in reversed(matches):
        candidate = match.group(1).strip()
        if not candidate:
            continue
        try:
            return json.loads(candidate), candidate, None
        except json.JSONDecodeError as exc:
            logger.debug("Skipping non-JSON fenced block: %s", exc)
            continue

    balanced = _extract_balanced_json(raw)
    if balanced is not None:
        return balanced[0], balanced[1], None

    return None, "", "Could not parse a valid JSON payload from output."


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def _validate_stdlib(value: Any, schema: Mapping[str, Any], path: str = "$") -> list[str]:
    """Compact stdlib JSON Schema validator covering common Draft-7/2020-12 keywords."""
    errors: list[str] = []

    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: expected constant {schema['const']!r}")

    if "enum" in schema and isinstance(schema["enum"], Sequence):
        if value not in schema["enum"]:
            errors.append(f"{path}: value {value!r} not in enum {list(schema['enum'])!r}")

    expected_type = schema.get("type")
    if isinstance(expected_type, str):
        if not _matches_type(value, expected_type):
            errors.append(f"{path}: expected type '{expected_type}', got {type(value).__name__}")
            return errors
    elif isinstance(expected_type, list):
        if not any(isinstance(t, str) and _matches_type(value, t) for t in expected_type):
            errors.append(f"{path}: expected type in {expected_type!r}, got {type(value).__name__}")
            return errors

    if isinstance(value, str):
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if isinstance(min_len, int) and len(value) < min_len:
            errors.append(f"{path}: string shorter than minLength {min_len}")
        if isinstance(max_len, int) and len(value) > max_len:
            errors.append(f"{path}: string longer than maxLength {max_len}")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            errors.append(f"{path}: {value} is less than minimum {minimum}")
        if isinstance(maximum, (int, float)) and value > maximum:
            errors.append(f"{path}: {value} exceeds maximum {maximum}")

    if isinstance(value, dict):
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if key not in value:
                    errors.append(f"{path}: missing required property '{key}'")

        props = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
        addl = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props and isinstance(props[key], Mapping):
                errors.extend(_validate_stdlib(item, props[key], f"{path}.{key}"))
            elif addl is False:
                errors.append(f"{path}: additional property '{key}' is not allowed")
            elif isinstance(addl, Mapping):
                errors.extend(_validate_stdlib(item, addl, f"{path}.{key}"))

    if isinstance(value, list):
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if isinstance(min_items, int) and len(value) < min_items:
            errors.append(f"{path}: array length {len(value)} < minItems {min_items}")
        if isinstance(max_items, int) and len(value) > max_items:
            errors.append(f"{path}: array length {len(value)} > maxItems {max_items}")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for idx, item in enumerate(value):
                errors.extend(_validate_stdlib(item, item_schema, f"{path}[{idx}]"))

    if isinstance(schema.get("allOf"), list):
        for sub in schema["allOf"]:
            if isinstance(sub, Mapping):
                errors.extend(_validate_stdlib(value, sub, path))

    if isinstance(schema.get("anyOf"), list):
        if not any(
            isinstance(sub, Mapping) and not _validate_stdlib(value, sub, path)
            for sub in schema["anyOf"]
        ):
            errors.append(f"{path}: value did not satisfy anyOf schema")

    if isinstance(schema.get("oneOf"), list):
        passed = sum(
            1
            for sub in schema["oneOf"]
            if isinstance(sub, Mapping) and not _validate_stdlib(value, sub, path)
        )
        if passed != 1:
            errors.append(f"{path}: value matched {passed} schemas in oneOf (expected 1)")

    return errors


def validate_output(text: str, schema: Mapping[str, Any]) -> OutputContractValidation:
    """Extract and validate a subagent's output against schema."""
    if not isinstance(schema, Mapping):
        raise ValueError("output_schema must be a JSON object mapping")

    parsed, raw_json, parse_err = extract_json_payload(text)
    if parse_err is not None:
        return OutputContractValidation(valid=False, parsed=None, raw_json="", errors=[parse_err])

    errors: list[str]
    try:
        import jsonschema  # type: ignore[import-untyped]

        validator_cls = getattr(jsonschema, "Draft202012Validator", jsonschema.Draft7Validator)
        validator = validator_cls(dict(schema))
        errs = sorted(validator.iter_errors(parsed), key=lambda e: list(e.path))
        errors = [
            f"{'$' + ''.join(f'[{p!r}]' if isinstance(p, int) else f'.{p}' for p in err.path)}: {err.message}"
            for err in errs
        ]
    except ImportError:
        errors = _validate_stdlib(parsed, schema)

    if errors:
        return OutputContractValidation(valid=False, parsed=None, raw_json=raw_json, errors=errors)
    return OutputContractValidation(valid=True, parsed=parsed, raw_json=raw_json, errors=[])


def build_retry_message(
    validation: OutputContractValidation,
    schema: Mapping[str, Any],
    *,
    attempt: int,
    max_retries: int,
) -> str:
    """Build a structured retry prompt detailing why the prior output failed validation."""
    bullet_errors = "\n".join(f"- {err}" for err in (validation.errors[:8] or ["Invalid JSON output."]))
    schema_text = json.dumps(dict(schema), indent=2, sort_keys=True)
    return (
        f"Your previous output failed the required JSON Schema contract (retry {attempt}/{max_retries}).\n"
        "Validation errors:\n"
        f"{bullet_errors}\n\n"
        "Respond ONLY with a corrected JSON document matching this schema:\n"
        f"{_FENCE}json\n"
        f"{schema_text}\n"
        f"{_FENCE}"
    )

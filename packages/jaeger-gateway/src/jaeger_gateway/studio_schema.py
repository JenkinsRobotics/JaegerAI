"""The native Studio renderer accepts data only, scoped to one registered tool."""

from __future__ import annotations

import json
import math
import re
from typing import Any

from .plugin_runtime_catalog import SENSITIVE_KEY_RE


def label(value, limit=80):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("Invalid studio label.")
    return value.strip()


def declaration(
    ctx, tool, *, title, action, fields, multiline=(), required=(), description=""
):
    entry = ctx.tool_entries.get(tool)
    if (
        not entry
        or tool in ctx.studios
        or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", tool)
    ):
        raise ValueError("Register a unique callable tool before its studio.")
    schema = entry.parameters or {}
    mandatory = set(required).union(schema.get("required", []))
    if (
        not isinstance(fields, dict)
        or len(fields) > 24
        or not mandatory.issubset(fields)
        or not set(multiline).issubset(fields)
    ):
        raise ValueError("Invalid studio field selection.")
    controls = []
    for name, caption in fields.items():
        prop = schema.get("properties", {}).get(name, {})
        kind = prop.get("type")
        if (
            kind not in {"string", "number", "integer", "boolean", "array"}
            or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", name)
            or name in {"constructor", "prototype"}
            or SENSITIVE_KEY_RE.search(name)
            or SENSITIVE_KEY_RE.search(str(caption))
        ):
            raise ValueError("Unsupported studio field.")
        choices = prop.get("enum", [])
        if (
            not isinstance(choices, list)
            or len(choices) > 64
            or (choices and kind != "string")
        ):
            raise ValueError("Invalid studio options.")
        control: dict[str, Any] = dict(
            name=name,
            label=label(caption),
            kind=kind,
            required=name in mandatory,
            multiline=name in multiline,
            choices=[label(x, 128) for x in choices],
            hint=label(prop["description"], 512) if prop.get("description") else "",
        )
        for key in (
            "maximum",
            "minimum",
            "maxLength",
            "minLength",
            "maxItems",
            "minItems",
        ):
            if key in prop:
                if type(prop[key]) not in (float, int) or not math.isfinite(prop[key]):
                    raise ValueError("Invalid field constraint.")
                control[key] = prop[key]
        controls.append(control)
    return dict(
        id=f"{ctx.plugin_id}/{tool}",
        plugin=ctx.plugin_id,
        tool=tool,
        title=label(title),
        action=label(action),
        description=label(description or entry.description, 1024)
        if description or entry.description
        else "",
        fields=controls,
    )


def validate(spec, args):
    if (
        not isinstance(args, dict)
        or len(json.dumps(args, allow_nan=False)) > 131072
        or args.keys() - {f["name"] for f in spec["fields"]}
    ):
        raise ValueError("Unexpected or oversized studio inputs.")
    for field in spec["fields"]:
        key = field["name"]
        if not field["required"] and key not in args:
            continue
        value = args.get(key)
        kind = field["kind"]
        if kind == "string":
            valid = (
                isinstance(value, str)
                and bool(value.strip())
                and field.get("minLength", 0)
                <= len(value)
                <= field.get("maxLength", 32768)
                and (not field["choices"] or value in field["choices"])
            )
        elif kind == "boolean":
            valid = isinstance(value, bool)
        elif kind == "array":
            valid = isinstance(value, list) and field.get("minItems", 0) <= len(
                value
            ) <= field.get("maxItems", 256)
        else:
            valid = (
                type(value) is int or (kind == "number" and type(value) is float)
            ) and field.get("minimum", -1e15) <= value <= field.get("maximum", 1e15)
        if not valid:
            raise ValueError(f"Check {field['label']}.")

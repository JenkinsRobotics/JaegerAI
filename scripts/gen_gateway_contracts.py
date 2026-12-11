#!/usr/bin/env python3
"""Generate TypeScript wire types directly from Python Pydantic contracts.

Single source of truth:
  packages/jaeger-gateway/src/jaeger_gateway/contracts/
    -> frontend/web/apps/desktop/src/lib/jaeger-gateway-contract.generated.ts

Run with `--check` in CI (or via `test_contract_codegen.py`) to fail on any drift.
"""

from __future__ import annotations

import argparse
import inspect
import json
import sys
import types
from enum import Enum
from pathlib import Path
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel
from pydantic_core import PydanticUndefined

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TS_OUT = REPO_ROOT / "frontend/web/apps/desktop/src/lib/jaeger-gateway-contract.generated.ts"

for _pkg_src in sorted((REPO_ROOT / "packages").glob("jaeger-*/src")):
    _src_str = str(_pkg_src)
    if _src_str not in sys.path:
        sys.path.insert(0, _src_str)


def _is_model_type(tp: Any) -> bool:
    return inspect.isclass(tp) and issubclass(tp, BaseModel)


def _is_enum_type(tp: Any) -> bool:
    return inspect.isclass(tp) and issubclass(tp, Enum)


def _collect_types(
    root_models: list[type[BaseModel]],
) -> tuple[list[type[Enum]], list[type[BaseModel]]]:
    seen_models: dict[str, type[BaseModel]] = {}
    seen_enums: dict[str, type[Enum]] = {}

    def visit_type(tp: Any) -> None:
        if tp is None or tp is type(None):
            return
        if _is_enum_type(tp):
            seen_enums[tp.__name__] = tp
            return
        if _is_model_type(tp):
            if tp.__name__ in seen_models:
                return
            seen_models[tp.__name__] = tp
            tp.model_rebuild()
            for field in tp.model_fields.values():
                visit_type(field.annotation)
            return
        origin = get_origin(tp)
        if origin is not None:
            for arg in get_args(tp):
                visit_type(arg)

    for model in root_models:
        visit_type(model)

    enums = [seen_enums[name] for name in sorted(seen_enums)]
    models = [seen_models[name] for name in sorted(seen_models)]
    return enums, models


def _ts_type(tp: Any) -> str:
    if tp is Any or tp is object:
        return "unknown"
    if tp is None or tp is type(None):
        return "null"
    if tp is bool:
        return "boolean"
    if tp in (int, float):
        return "number"
    if tp is str:
        return "string"
    if _is_enum_type(tp) or _is_model_type(tp):
        return tp.__name__

    origin = get_origin(tp)
    args = get_args(tp)
    if origin is Literal:
        return " | ".join(json.dumps(arg) for arg in args)
    if origin in (list, tuple, set, frozenset):
        elem = _ts_type(args[0]) if args else "unknown"
        return f"Array<{elem}>"
    if origin is dict:
        key_ts = _ts_type(args[0]) if len(args) >= 1 else "string"
        val_ts = _ts_type(args[1]) if len(args) >= 2 else "unknown"
        return f"Record<{key_ts}, {val_ts}>"
    if origin in (Union, types.UnionType):
        parts: list[str] = []
        for arg in args:
            rendered = _ts_type(arg)
            if rendered not in parts:
                parts.append(rendered)
        return " | ".join(parts)
    return "unknown"


def _field_is_optional(field: Any) -> bool:
    return field.default is not PydanticUndefined or field.default_factory is not None


def _render_enum(enum_cls: type[Enum]) -> str:
    members = " | ".join(json.dumps(member.value) for member in enum_cls)
    return f"export type {enum_cls.__name__} = {members};"


def _render_interface(model_cls: type[BaseModel]) -> str:
    model_cls.model_rebuild()
    lines = [f"export interface {model_cls.__name__} {{"]
    for field_name, field in model_cls.model_fields.items():
        opt = "?" if _field_is_optional(field) else ""
        ts_t = _ts_type(field.annotation)
        lines.append(f"  {field_name}{opt}: {ts_t};")
    lines.append("}")
    return "\n".join(lines)


def _render_frame_envelopes() -> list[str]:
    return [
        "export interface JsonRpcErrorObject {",
        "  code: number;",
        "  message: string;",
        "  field_path?: string;",
        "}",
        "",
        "export interface JsonRpcRequestFrame<M extends keyof RpcMethods = keyof RpcMethods> {",
        '  jsonrpc: "2.0";',
        "  id: string;",
        "  method: M;",
        "  params: RpcMethods[M][\"params\"];",
        "}",
        "",
        "export interface JsonRpcResponseFrame<M extends keyof RpcMethods = keyof RpcMethods> {",
        '  jsonrpc: "2.0";',
        "  id: string;",
        "  result?: RpcMethods[M][\"result\"];",
        "  error?: JsonRpcErrorObject;",
        "}",
        "",
        "export interface JsonRpcServerRequestFrame<M extends keyof ServerRequestMap = keyof ServerRequestMap> {",
        '  jsonrpc: "2.0";',
        "  id: string;",
        "  method: M;",
        "  params: ServerRequestMap[M][\"params\"];",
        "}",
        "",
        "export interface JsonRpcEventFrame<E extends keyof GatewayEventMap = keyof GatewayEventMap> {",
        '  jsonrpc: "2.0";',
        '  method: "event";',
        "  params: {",
        "    event: E;",
        "    seq: number;",
        "    authority_epoch: number;",
        "    session_id?: string;",
        "    execution_generation?: number;",
        "    timestamp_ms: number;",
        "    payload: GatewayEventMap[E];",
        "  };",
        "}",
    ]


def render_typescript() -> str:
    """Render the complete generated TypeScript contract file (LF line endings)."""
    from jaeger_gateway.contracts import (
        CANONICAL_METHODS,
        CANONICAL_WS_PATH,
        GATEWAY_EVENTS,
        PROTOCOL_VERSION,
        SERVER_REQUESTS,
    )

    root_models: list[type[BaseModel]] = []
    for spec in CANONICAL_METHODS.values():
        root_models.extend([spec.params, spec.result])
    for spec in SERVER_REQUESTS.values():
        root_models.extend([spec.params, spec.result])
    for spec in GATEWAY_EVENTS.values():
        root_models.append(spec.payload)

    enums, models = _collect_types(root_models)

    blocks: list[str] = [
        "/* eslint-disable */",
        "// AUTO-GENERATED BY scripts/gen_gateway_contracts.py — DO NOT EDIT BY HAND.",
        "// Source of truth: packages/jaeger-gateway/src/jaeger_gateway/contracts/",
        "",
        f"export const JAEGER_GATEWAY_PROTOCOL = {json.dumps(PROTOCOL_VERSION)} as const;",
        f"export const JAEGER_GATEWAY_WS_PATH = {json.dumps(CANONICAL_WS_PATH)} as const;",
        "",
    ]

    for enum_cls in enums:
        blocks.append(_render_enum(enum_cls))
    if enums:
        blocks.append("")

    for model_cls in models:
        blocks.append(_render_interface(model_cls))
        blocks.append("")

    blocks.append("export interface RpcMethods {")
    for name in sorted(CANONICAL_METHODS):
        spec = CANONICAL_METHODS[name]
        blocks.append(
            f"  {json.dumps(name)}: {{ params: {spec.params.__name__}; result: {spec.result.__name__} }};"
        )
    blocks.append("}")
    blocks.append("")

    blocks.append("export interface ServerRequestMap {")
    for name in sorted(SERVER_REQUESTS):
        spec = SERVER_REQUESTS[name]
        blocks.append(
            f"  {json.dumps(name)}: {{ params: {spec.params.__name__}; result: {spec.result.__name__} }};"
        )
    blocks.append("}")
    blocks.append("")

    blocks.append("export interface GatewayEventMap {")
    for name in sorted(GATEWAY_EVENTS):
        spec = GATEWAY_EVENTS[name]
        blocks.append(f"  {json.dumps(name)}: {spec.payload.__name__};")
    blocks.append("}")
    blocks.append("")

    blocks.extend(_render_frame_envelopes())
    blocks.append("")
    return "\n".join(blocks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate TypeScript wire contract from Python Pydantic models.")
    parser.add_argument("--out", type=Path, default=DEFAULT_TS_OUT, help="Destination .ts file path.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if committed file differs.")
    args = parser.parse_args(argv)

    rendered = render_typescript()
    if args.check:
        if not args.out.is_file():
            print(f"[gen_gateway_contracts] Missing generated contract: {args.out}", file=sys.stderr)
            return 1
        existing = args.out.read_text(encoding="utf-8")
        if existing != rendered:
            print(
                f"[gen_gateway_contracts] DRIFT DETECTED in {args.out}. "
                "Re-run: python scripts/gen_gateway_contracts.py",
                file=sys.stderr,
            )
            return 1
        print(f"[gen_gateway_contracts] OK ({args.out} matches Python contracts)")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(rendered.encode("utf-8"))
    print(f"[gen_gateway_contracts] Wrote {args.out} ({len(rendered)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

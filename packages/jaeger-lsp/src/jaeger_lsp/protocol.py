"""Minimal LSP JSON-RPC 2.0 Content-Length wire framing and diff-aware line shifting.

Layering invariant: stdlib-only inside `jaeger-lsp`.
Attribution: JSON-RPC Content-Length framing and diff-aware diagnostic range
shifting concepts adapted from Nous Research's `hermes-agent` (`agent/lsp/`, MIT License).
"""

from __future__ import annotations

import asyncio
import difflib
import json
from collections.abc import Callable, Mapping
from typing import Any

ERROR_CONTENT_MODIFIED = -32801
ERROR_METHOD_NOT_FOUND = -32601

_MAX_HEADER_BYTES = 8192
_MAX_BODY_BYTES = 32 * 1024 * 1024

LineShift = Callable[[int], int | None]


class LSPProtocolError(RuntimeError):
    """Raised when stdio JSON-RPC Content-Length framing or JSON envelope is invalid."""


class LSPRequestError(RuntimeError):
    """Raised when an LSP server returns a JSON-RPC error response."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"LSP error {code}: {message}")
        self.code = code
        self.message = message
        self.data = data


def encode_message(obj: Mapping[str, Any]) -> bytes:
    """Encode a JSON-RPC 2.0 payload with an exact UTF-8 Content-Length header."""
    body = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


async def _read_headers(reader: asyncio.StreamReader) -> dict[str, str] | None:
    headers: dict[str, str] = {}
    header_bytes = 0
    while True:
        try:
            line = await reader.readuntil(b"\r\n")
        except asyncio.IncompleteReadError as exc:
            if not exc.partial and not headers:
                return None
            raise LSPProtocolError(f"Unexpected EOF in LSP headers (partial={exc.partial!r})") from exc
        header_bytes += len(line)
        if header_bytes > _MAX_HEADER_BYTES:
            raise LSPProtocolError("LSP header block exceeded 8 KiB limit")
        raw = line[:-2]
        if not raw:
            return headers
        try:
            key, sep, value = raw.decode("ascii").partition(":")
        except UnicodeDecodeError as exc:
            raise LSPProtocolError(f"Non-ASCII LSP header line: {raw!r}") from exc
        if not sep or not key.strip():
            raise LSPProtocolError(f"Malformed LSP header line: {raw!r}")
        headers[key.strip().lower()] = value.strip()


async def read_message(reader: asyncio.StreamReader) -> dict[str, Any] | None:
    """Read one JSON-RPC 2.0 framed message, or return ``None`` on clean EOF."""
    headers = await _read_headers(reader)
    if headers is None:
        return None
    raw_len = headers.get("content-length")
    if raw_len is None:
        raise LSPProtocolError(f"LSP frame missing Content-Length header: {headers!r}")
    try:
        length = int(raw_len)
    except ValueError as exc:
        raise LSPProtocolError(f"Invalid Content-Length header: {raw_len!r}") from exc
    if length < 0 or length > _MAX_BODY_BYTES:
        raise LSPProtocolError(f"Out-of-bounds Content-Length: {length}")
    try:
        body = await reader.readexactly(length)
    except asyncio.IncompleteReadError as exc:
        raise LSPProtocolError(f"Truncated LSP body: expected {length} bytes, got {len(exc.partial)}") from exc
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise LSPProtocolError(f"Invalid UTF-8/JSON LSP body: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LSPProtocolError("LSP JSON-RPC body must be a JSON object")
    return parsed


def make_request(req_id: int, method: str, params: Any = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def make_notification(method: str, params: Any = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def make_response(req_id: Any, result: Any = None) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def build_line_shift(pre_text: str, post_text: str) -> LineShift:
    """Map 0-indexed pre-edit line numbers to post-edit line numbers (or ``None`` if deleted/replaced)."""
    pre_lines = pre_text.splitlines() if pre_text else []
    post_lines = post_text.splitlines() if post_text else []
    if pre_lines == post_lines:
        return lambda line: line
    opcodes = difflib.SequenceMatcher(a=pre_lines, b=post_lines, autojunk=False).get_opcodes()

    def _shift(line: int) -> int | None:
        for tag, i1, i2, j1, _j2 in opcodes:
            if i1 <= line < i2:
                return line - i1 + j1 if tag == "equal" else None
            if line < i1:
                break
        return max(0, len(post_lines) - 1) if post_lines else None

    return _shift


def diagnostic_key(diag: Mapping[str, Any]) -> tuple[Any, ...]:
    """Stable deduplication/delta key for an LSP diagnostic dict."""
    rng = diag.get("range") if isinstance(diag.get("range"), Mapping) else {}
    start = rng.get("start") if isinstance(rng.get("start"), Mapping) else {}
    return (
        int(diag.get("severity") or 1),
        str(diag.get("code") or ""),
        str(diag.get("source") or ""),
        str(diag.get("message") or "").strip(),
        int(start.get("line") or 0),
        int(start.get("character") or 0),
    )


def diff_introduced_diagnostics(
    baseline: list[dict[str, Any]],
    current: list[dict[str, Any]],
    *,
    pre_text: str | None,
    post_text: str,
) -> list[dict[str, Any]]:
    """Return only diagnostics in ``current`` that were not already present in ``baseline``."""
    if not current or not baseline or pre_text is None:
        return list(current)
    shift = build_line_shift(pre_text, post_text)
    shifted_keys: set[tuple[Any, ...]] = set()
    for diag in baseline:
        if not isinstance(diag, Mapping):
            continue
        rng = diag.get("range") if isinstance(diag.get("range"), Mapping) else {}
        start = rng.get("start") if isinstance(rng.get("start"), Mapping) else {}
        new_line = shift(int(start.get("line") or 0))
        if new_line is None:
            continue
        shifted = {
            **diag,
            "range": {
                **rng,
                "start": {"line": new_line, "character": int(start.get("character") or 0)},
            },
        }
        shifted_keys.add(diagnostic_key(shifted))
    return [d for d in current if diagnostic_key(d) not in shifted_keys]


__all__ = [
    "ERROR_CONTENT_MODIFIED",
    "ERROR_METHOD_NOT_FOUND",
    "LSPProtocolError",
    "LSPRequestError",
    "LineShift",
    "build_line_shift",
    "diagnostic_key",
    "diff_introduced_diagnostics",
    "encode_message",
    "make_notification",
    "make_request",
    "make_response",
    "read_message",
]

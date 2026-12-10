"""ACP v1 protocol payload helpers, cwd-jailed file callbacks, and permission validation."""

from __future__ import annotations

import inspect
import logging
from pathlib import Path
import re
import threading
from typing import Any, Callable, Mapping, Sequence

__all__ = [
    "ACP_AUTH_REQUIRED_CODE",
    "PRE_EXECUTION_REFUSAL_RE",
    "ensure_path_within_cwd",
    "extract_chunk_text",
    "fs_read_text_file",
    "fs_write_text_file",
    "invoke_permission_cb",
    "model_selection_request",
    "validate_permission_outcome",
]

logger = logging.getLogger(__name__)

ACP_AUTH_REQUIRED_CODE = -32000

_PROTECTED_FILENAMES = frozenset({
    ".env",
    ".env.local",
    ".env.production",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "credentials.json",
    "secrets.json",
})
_PROTECTED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")

PRE_EXECUTION_REFUSAL_RE = re.compile(
    r"usage limit|rate.?limit|quota|429|402|out of funds|billing|overloaded|503|529|"
    r"authentication|unauthorized|sign in|login required|401|403|model.*not found|model_not_found",
    re.IGNORECASE,
)


def _is_protected_path(resolved: Path, root: Path) -> str | None:
    name = resolved.name.lower()
    if name in _PROTECTED_FILENAMES or name.endswith(_PROTECTED_SUFFIXES):
        return f"Access denied to protected credential file '{resolved.name}'."
    try:
        rel_parts = resolved.relative_to(root).parts
    except ValueError:
        return f"Path '{resolved}' is outside session cwd '{root}'."
    if rel_parts and rel_parts[0] == ".git":
        return "Access denied inside '.git' metadata directory."
    return None


def ensure_path_within_cwd(path_text: str, cwd: str, *, verb: str) -> Path:
    raw = str(path_text or "").strip()
    if not raw or "\x00" in raw:
        raise PermissionError(f"{verb} denied: invalid empty or null path.")
    if raw.startswith(("\\\\", "//?/", "\\\\?\\", "\\\\.\\")):
        raise PermissionError(f"{verb} denied: namespace/UNC paths are not permitted.")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise PermissionError(f"{verb} denied: ACP file-system paths must be absolute.")
    root = Path(cwd).expanduser().resolve()
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise PermissionError(f"{verb} denied: '{resolved}' is outside session cwd '{root}'.") from exc
    if blocked := _is_protected_path(resolved, root):
        raise PermissionError(f"{verb} denied: {blocked}")
    return resolved


def fs_read_text_file(params: Mapping[str, Any], cwd: str) -> dict[str, str]:
    path = ensure_path_within_cwd(str(params.get("path") or ""), cwd, verb="Read")
    try:
        content = path.read_text(encoding="utf-8-sig", errors="replace")
    except FileNotFoundError:
        content = ""
    line = params.get("line")
    limit = params.get("limit")
    if isinstance(line, int) and line > 1:
        end = (line - 1 + limit) if isinstance(limit, int) and limit > 0 else None
        content = "".join(content.splitlines(keepends=True)[line - 1 : end])
    elif isinstance(limit, int) and limit > 0:
        content = "".join(content.splitlines(keepends=True)[:limit])
    return {"content": content}


def fs_write_text_file(params: Mapping[str, Any], cwd: str) -> None:
    path = ensure_path_within_cwd(str(params.get("path") or ""), cwd, verb="Write")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(params.get("content") or ""), encoding="utf-8")
    return None


def extract_chunk_text(update: Mapping[str, Any]) -> str:
    content = update.get("content")
    if isinstance(content, Mapping):
        text = content.get("text")
        if isinstance(text, str):
            return text
    elif isinstance(content, list):
        parts = [
            str(item.get("text") or "")
            for item in content
            if isinstance(item, Mapping) and isinstance(item.get("text"), str)
        ]
        if parts:
            return "".join(parts)
    if isinstance(update.get("text"), str):
        return str(update["text"])
    return ""


def model_selection_request(session_result: Mapping[str, Any], requested_model: str) -> tuple[str, dict[str, str]] | None:
    session_id = str(session_result.get("sessionId") or session_result.get("session_id") or "").strip()
    target = str(requested_model or "").strip()
    if not session_id or not target:
        return None
    config_options = session_result.get("configOptions")
    if isinstance(config_options, list):
        for opt in config_options:
            if not isinstance(opt, Mapping):
                continue
            if "model" in (opt.get("category"), opt.get("id")):
                options = opt.get("options") if isinstance(opt.get("options"), list) else []
                allowed = {
                    str(entry.get("value") or "").strip()
                    for entry in options
                    if isinstance(entry, Mapping) and str(entry.get("value") or "").strip()
                }
                if allowed and target not in allowed:
                    return None
                return (
                    "session/set_config_option",
                    {"sessionId": session_id, "configId": str(opt.get("id") or "model"), "value": target},
                )
    models = session_result.get("models")
    if isinstance(models, Mapping):
        avail = models.get("availableModels") if isinstance(models.get("availableModels"), list) else []
        allowed_legacy = {
            str(entry.get("modelId") or "").strip()
            for entry in avail
            if isinstance(entry, Mapping) and str(entry.get("modelId") or "").strip()
        }
        if allowed_legacy and target not in allowed_legacy:
            return None
        return ("session/set_model", {"sessionId": session_id, "modelId": target})
    return None


def validate_permission_outcome(raw: Any, offered_options: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Normalize and validate an approval callback outcome to strict ACP v1 `RequestPermissionResponse` shape."""
    if not isinstance(raw, Mapping):
        return {"outcome": {"outcome": "cancelled"}}
    inner = raw.get("outcome") if isinstance(raw.get("outcome"), Mapping) else raw
    kind = str(inner.get("outcome") or "").strip().lower()
    if kind != "selected":
        return {"outcome": {"outcome": "cancelled"}}
    option_id = str(inner.get("optionId") or inner.get("option_id") or "").strip()
    if not option_id:
        return {"outcome": {"outcome": "cancelled"}}
    valid_ids = {
        str(opt.get("optionId") or opt.get("option_id") or "").strip()
        for opt in offered_options
        if isinstance(opt, Mapping)
    }
    valid_ids.discard("")
    if valid_ids and option_id not in valid_ids:
        logger.warning("ACP permission callback returned unknown optionId %r; failing closed.", option_id)
        return {"outcome": {"outcome": "cancelled"}}
    return {"outcome": {"outcome": "selected", "optionId": option_id}}


def invoke_permission_cb(
    callback: Callable[..., Any],
    params: Mapping[str, Any],
    cancel_event: threading.Event | None,
) -> Any:
    try:
        sig = inspect.signature(callback)
        positional = [
            p
            for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
        has_kw = "cancel_event" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if has_kw:
            return callback(dict(params), cancel_event=cancel_event)
        if has_varargs or len(positional) >= 2:
            return callback(dict(params), cancel_event)
        return callback(dict(params))
    except (TypeError, ValueError):
        return callback(dict(params))

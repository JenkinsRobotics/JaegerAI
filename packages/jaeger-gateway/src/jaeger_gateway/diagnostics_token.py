"""Scoped read-only diagnostics token (`diagnostics:read`) for external monitors (e.g. Hermes, Stream Deck).

Allows strictly allowlisted read-only GET diagnostic endpoints without exposing
sessions, transcripts, memory, secrets, or mutating operator actions.
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets
import tempfile
from pathlib import Path

from aiohttp import web

from .routes_helpers import SCOPES_KEY

logger = logging.getLogger(__name__)

DIAGNOSTICS_TOKEN_REL = Path("run/diagnostics-read.token")
DIAGNOSTICS_SCOPE = "diagnostics:read"
DIAGNOSTICS_ACTOR = "diagnostics:reader"

# Strictly read-only GET endpoints reachable with a valid `diagnostics:read` token.
DIAGNOSTICS_READ_PATHS: frozenset[str] = frozenset({
    "/health",
    "/v1/diagnostics/summary",
    "/v1/diagnostics",
    "/v1/system/health-audit",
    "/v1/system/provenance",
    "/v1/system/monitor",
    "/v1/system/estop",
    "/v1/system/subsystems",
})


def diagnostics_token_path(state_dir: Path) -> Path:
    return Path(state_dir) / DIAGNOSTICS_TOKEN_REL


def _write_token_atomic(path: Path, token: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as out:
        temp = Path(out.name)
        out.write(token + "\n")
    try:
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_diagnostics_token(state_dir: Path) -> str:
    path = diagnostics_token_path(state_dir)
    try:
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        logger.debug("Could not read diagnostics token at %s", path, exc_info=True)
        return ""


def ensure_diagnostics_token(state_dir: Path) -> str:
    existing = read_diagnostics_token(state_dir)
    if existing:
        return existing
    return rotate_diagnostics_token(state_dir)


def rotate_diagnostics_token(state_dir: Path) -> str:
    token = f"jgr_diag_{secrets.token_urlsafe(32)}"
    _write_token_atomic(diagnostics_token_path(state_dir), token)
    return token


def is_diagnostics_read_request(method: str, path: str) -> bool:
    return method.upper() == "GET" and path in DIAGNOSTICS_READ_PATHS


def verify_diagnostics_token(state_dir: Path, candidate: str) -> bool:
    cand = (candidate or "").strip()
    if not cand:
        return False
    expected = read_diagnostics_token(state_dir)
    if not expected:
        return False
    return hmac.compare_digest(cand.encode("utf-8"), expected.encode("utf-8"))


def has_diagnostics_read_scope(request: web.Request) -> bool:
    scopes = request.get(SCOPES_KEY, frozenset())
    return DIAGNOSTICS_SCOPE in scopes


__all__ = [
    "DIAGNOSTICS_ACTOR",
    "DIAGNOSTICS_READ_PATHS",
    "DIAGNOSTICS_SCOPE",
    "DIAGNOSTICS_TOKEN_REL",
    "diagnostics_token_path",
    "ensure_diagnostics_token",
    "has_diagnostics_read_scope",
    "is_diagnostics_read_request",
    "read_diagnostics_token",
    "rotate_diagnostics_token",
    "verify_diagnostics_token",
]

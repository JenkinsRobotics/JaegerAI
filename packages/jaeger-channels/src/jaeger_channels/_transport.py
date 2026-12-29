"""Shared HTTP helpers and validation regexes for jaeger-channels adapters and pollers."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Mapping

from .webhook import _NoRedirect

_TELEGRAM_TOKEN_RE = re.compile(r"^[0-9]{5,18}:[A-Za-z0-9_-]{16,120}$")
_DIGITS_RE = re.compile(r"^[0-9]{5,30}$")
_IMESSAGE_RECIPIENT_RE = re.compile(r"^(\+[0-9]{7,16}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})$")
_MATRIX_ROOM_ID_RE = re.compile(r"^![A-Za-z0-9._=-]+:[A-Za-z0-9.\[\]:-]+$")
_DEFAULT_TIMEOUT_S = 10.0


class ChannelConfigError(ValueError):
    """Raised when a channel adapter configuration is invalid (fail closed)."""


def _safe_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _post_json(
    opener: urllib.request.OpenerDirector,
    url: str,
    payload: Mapping[str, Any],
    *,
    headers: Mapping[str, str] | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "jaeger-channels/0.2",
        **(dict(headers or {})),
    }
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with opener.open(req, timeout=timeout_s) as resp:
        status = int(resp.status)
        raw = resp.read(65_536)
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        except json.JSONDecodeError:
            parsed = {}
        return status, parsed if isinstance(parsed, dict) else {}



def _put_json(
    opener: urllib.request.OpenerDirector,
    url: str,
    payload: Mapping[str, Any],
    *,
    headers: Mapping[str, str] | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "jaeger-channels/0.2",
        **(dict(headers or {})),
    }
    req = urllib.request.Request(url, data=data, headers=req_headers, method="PUT")
    with opener.open(req, timeout=timeout_s) as resp:
        status = int(resp.status)
        raw = resp.read(65_536)
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        except json.JSONDecodeError:
            parsed = {}
        return status, parsed if isinstance(parsed, dict) else {}


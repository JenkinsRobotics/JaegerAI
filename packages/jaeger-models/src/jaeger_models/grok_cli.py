"""Grok CLI (`grok`) dynamic model discovery and live plan-usage parser.

Uses the official `grok models` and `grok usage --json` subcommands (cached for
60s) so JaegerAI exposes every model available on the user's signed-in Grok CLI
plan along with accurate remaining weekly quota and reset timestamps.

Layering invariant: lives in `jaeger-models` and imports only stdlib.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

logger = logging.getLogger(__name__)

__all__ = [
    "discover_grok_subscription_models",
    "find_grok_binary",
    "grok_cli_authenticated",
    "parse_grok_models_output",
    "parse_grok_usage_json",
]

_MODEL_BULLET_RE = re.compile(r"^\s*[-*]\s+([A-Za-z0-9][A-Za-z0-9._-]{0,62})(?:\s+\(([^)]+)\))?\s*$")

_CACHE_LOCK = threading.Lock()
_CACHE_TS: float = 0.0
_CACHE_ENTRIES: list[dict[str, Any]] = []


def find_grok_binary() -> str | None:
    found = shutil.which("grok")
    if found:
        return found
    for raw_dir in ("~/.grok/bin", "~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin"):
        candidate = Path(raw_dir).expanduser() / "grok"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def grok_cli_authenticated() -> bool:
    for rel in ("~/.grok/auth.json", "~/.grok/credentials.json", "~/.config/grok/auth.json"):
        p = Path(rel).expanduser()
        try:
            if not p.is_file() or p.stat().st_size <= 2:
                continue
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.debug("Could not read Grok CLI auth file %s", p, exc_info=True)
            continue
        if isinstance(data, Mapping) and any(bool(v) for v in data.values()):
            return True
    return False


def parse_grok_models_output(stdout: str) -> list[tuple[str, str]]:
    """Parse `grok models` bullet list into `(slug, label)` pairs."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in (stdout or "").splitlines():
        m = _MODEL_BULLET_RE.match(line)
        if not m:
            continue
        slug = m.group(1).strip()
        note = (m.group(2) or "").strip()
        if not slug or slug in seen:
            continue
        seen.add(slug)
        if slug == "default":
            label = "Grok Default (Subscription CLI)"
        elif note:
            label = f"{slug} ({note}, Grok CLI)"
        else:
            label = f"{slug} (Grok CLI)"
        out.append((slug, label))
    return out


def parse_grok_usage_json(stdout: str) -> dict[str, Any] | None:
    """Parse `grok usage --json` into Jaeger's normalized `provider_usage` dict."""
    text = (stdout or "").strip()
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except ValueError:
        logger.debug("Could not parse `grok usage --json` payload", exc_info=True)
        return None
    if not isinstance(data, Mapping) or data.get("status") != "ok":
        return None
    used = data.get("usedPercent")
    if not isinstance(used, (int, float)):
        return None
    remaining = round(max(0.0, min(100.0, 100.0 - float(used))), 1)
    entry: dict[str, Any] = {
        "remaining_percent": remaining,
        "used_percent": round(float(used), 1),
        "plan": str(data.get("plan") or ""),
        "period": str(data.get("period") or "weekly"),
        "source": "grok_usage_live",
    }
    resets_raw = str(data.get("resetsAt") or "").strip()
    if resets_raw:
        entry["resets_at"] = resets_raw
        try:
            iso = resets_raw[:-1] + "+00:00" if resets_raw.endswith("Z") else resets_raw
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            entry["resets_at_epoch"] = dt.timestamp()
        except ValueError:
            logger.debug("Could not parse Grok resetsAt timestamp %r", resets_raw, exc_info=True)
    return entry


def _run_grok_subcommand(binary: str, args: list[str], timeout_s: float = 10.0) -> str:
    env = dict(os.environ)
    env.setdefault("NO_COLOR", "1")
    try:
        proc = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.debug("`grok %s` timed out or failed", " ".join(args), exc_info=True)
        return ""
    if proc.returncode != 0:
        logger.debug("`grok %s` exited with code %s", " ".join(args), proc.returncode)
        return ""
    return proc.stdout or ""


def discover_grok_subscription_models(
    *, cache_ttl_s: float = 60.0, force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """Discover all live models and weekly plan quota from the signed-in Grok CLI."""
    global _CACHE_TS, _CACHE_ENTRIES
    binary = find_grok_binary()
    if not binary or not grok_cli_authenticated():
        return []
    now = time.monotonic()
    with _CACHE_LOCK:
        if not force_refresh and _CACHE_ENTRIES and (now - _CACHE_TS) < cache_ttl_s:
            return [dict(item) for item in _CACHE_ENTRIES]

    models_out = _run_grok_subcommand(binary, ["models"])
    parsed_models = parse_grok_models_output(models_out)
    if not parsed_models:
        parsed_models = [("default", "Grok Default (Subscription CLI)"), ("grok-4.7", "grok-4.7 (Grok CLI)")]

    usage_out = _run_grok_subcommand(binary, ["usage", "--json"])
    usage_info = parse_grok_usage_json(usage_out)

    entries: list[dict[str, Any]] = []
    for slug, label in parsed_models:
        row: dict[str, Any] = {
            "id": f"grok:{slug}",
            "provider": "grok",
            "label": label,
            "available": True,
            "billing_mode": "included",
            "auth_method": "subscription_cli",
        }
        if usage_info:
            row["provider_usage"] = dict(usage_info)
        entries.append(row)

    with _CACHE_LOCK:
        _CACHE_TS = time.monotonic()
        _CACHE_ENTRIES = [dict(item) for item in entries]
    return entries

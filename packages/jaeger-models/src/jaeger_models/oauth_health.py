"""Proactive OAuth and provider credential health monitor for Jaeger.

Ported from Hermes Agent's auth_oauth_grants / provider health patterns:
Inspects local oMLX reachability, GitHub CLI auth, and configured cloud provider
credentials without ever exposing secret values.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _env_or_secrets(state_dir: Path) -> set[str]:
    present = {k for k, v in os.environ.items() if str(v).strip()}
    sec_path = state_dir / "secrets.env"
    if sec_path.is_file():
        try:
            for line in sec_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    if v.strip().strip('"').strip("'"):
                        present.add(k.strip())
        except OSError:
            logger.debug("Could not read secrets.env at %s", sec_path, exc_info=True)
    return present


def check_provider_auth_health(state_dir: Path, *, check_gh: bool = True) -> dict[str, Any]:
    keys = _env_or_secrets(state_dir)
    checks: list[dict[str, Any]] = [
        {
            "provider": "omlx",
            "status": "ok" if "OMLX_API_KEY" in keys else "missing_key",
            "detail": "OMLX_API_KEY configured" if "OMLX_API_KEY" in keys else "Set OMLX_API_KEY for oMLX admin residency probes",
        },
        {
            "provider": "openai",
            "status": "ok" if ("OPENAI_API_KEY" in keys or "OPENAI_BASE_URL" in keys) else "unconfigured",
            "detail": "OpenAI key/base URL present" if ("OPENAI_API_KEY" in keys or "OPENAI_BASE_URL" in keys) else "No OPENAI_API_KEY in Jaeger env",
        },
        {
            "provider": "gemini",
            "status": "ok" if ("GEMINI_API_KEY" in keys or "GOOGLE_API_KEY" in keys) else "unconfigured",
            "detail": "Gemini API key present" if ("GEMINI_API_KEY" in keys or "GOOGLE_API_KEY" in keys) else "No GEMINI_API_KEY in Jaeger env",
        },
    ]
    if check_gh:
        gh_bin = shutil.which("gh") or ""
        if not gh_bin:
            checks.append({"provider": "github_cli", "status": "missing_binary", "detail": "gh CLI not installed"})
        else:
            try:
                proc = subprocess.run([gh_bin, "auth", "status"], capture_output=True, text=True, timeout=5.0)
                checks.append({
                    "provider": "github_cli",
                    "status": "ok" if proc.returncode == 0 else "expired",
                    "detail": "Authenticated via gh CLI" if proc.returncode == 0 else "Run `gh auth login` to refresh",
                })
            except (OSError, subprocess.SubprocessError) as exc:
                checks.append({"provider": "github_cli", "status": "error", "detail": str(exc)})

    warnings = [c for c in checks if c["status"] in ("expired", "missing_key", "error")]
    return {
        "ok": len(warnings) == 0,
        "checked_at": time.time(),
        "checks": checks,
        "warnings": warnings,
    }

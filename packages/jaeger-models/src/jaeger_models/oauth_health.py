"""Proactive OAuth and provider credential health monitor for Jaeger.

Ported from Hermes Agent's auth_oauth_grants / provider health patterns:
Inspects local oMLX reachability, GitHub CLI auth, and configured cloud provider
credentials without ever exposing secret values.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_EXPIRING_SOON_S = 86_400.0


def _env_or_secrets(state_dir: Path) -> dict[str, str]:
    values = {k: str(v).strip() for k, v in os.environ.items() if str(v).strip()}
    sec_path = state_dir / "secrets.env"
    if sec_path.is_file():
        try:
            for line in sec_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    cleaned = v.strip().strip('"').strip("'")
                    if cleaned:
                        values.setdefault(k.strip(), cleaned)
        except OSError:
            logger.debug("Could not read secrets.env at %s", sec_path, exc_info=True)
    return values


def _jwt_expiry_ts(token: str) -> float | None:
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        return None
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        exp = payload.get("exp") if isinstance(payload, dict) else None
        return float(exp) if isinstance(exp, (int, float)) else None
    except (ValueError, OSError, UnicodeDecodeError):
        logger.debug("Token is not a decodable JWT; skipping exp check")
        return None


def _read_json_expiry(path: Path) -> tuple[bool, float | None]:
    if not path.is_file():
        return False, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        logger.debug("Could not parse OAuth JSON at %s", path, exc_info=True)
        return False, None
    if not isinstance(data, dict):
        return False, None
    for key in ("expires_at", "expiry", "exp", "token_expires_at"):
        val = data.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return True, float(val)
    for token_key in ("access_token", "token", "oauth_token", "id_token"):
        tok = str(data.get(token_key) or "").strip()
        if tok:
            return True, _jwt_expiry_ts(tok)
    return bool(data), None


def _status_from_secret_or_file(
    provider: str,
    *,
    env_values: dict[str, str],
    env_keys: tuple[str, ...],
    token_files: tuple[Path, ...] = (),
    now: float,
    missing_status: str = "unconfigured",
    ok_detail: str,
    missing_detail: str,
) -> dict[str, Any]:
    expiry_ts: float | None = None
    configured = False
    for key in env_keys:
        val = env_values.get(key)
        if val:
            configured = True
            jwt_exp = _jwt_expiry_ts(val)
            if jwt_exp is not None:
                expiry_ts = jwt_exp
                break
    for fpath in token_files:
        present, file_exp = _read_json_expiry(fpath)
        if present:
            configured = True
        if file_exp is not None:
            expiry_ts = file_exp if expiry_ts is None else min(expiry_ts, file_exp)
    if not configured:
        return {"provider": provider, "status": missing_status, "detail": missing_detail}
    if expiry_ts is not None:
        remaining = expiry_ts - now
        if remaining <= 0:
            return {
                "provider": provider,
                "status": "expired",
                "expires_at": expiry_ts,
                "detail": f"{provider} token expired; re-authenticate to refresh",
            }
        if remaining <= _EXPIRING_SOON_S:
            return {
                "provider": provider,
                "status": "expiring_soon",
                "expires_at": expiry_ts,
                "detail": f"{provider} token expires within {int(remaining // 3600) + 1}h",
            }
        return {"provider": provider, "status": "ok", "expires_at": expiry_ts, "detail": ok_detail}
    return {"provider": provider, "status": "ok", "detail": ok_detail}


def check_provider_auth_health(
    state_dir: Path, *, check_gh: bool = True, now: float | None = None
) -> dict[str, Any]:
    now_ts = time.time() if now is None else float(now)
    env_values = _env_or_secrets(state_dir)
    checks: list[dict[str, Any]] = [
        _status_from_secret_or_file(
            "omlx",
            env_values=env_values,
            env_keys=("OMLX_API_KEY",),
            now=now_ts,
            missing_status="missing_key",
            ok_detail="OMLX_API_KEY configured",
            missing_detail="Set OMLX_API_KEY for oMLX admin residency probes",
        ),
        _status_from_secret_or_file(
            "openai",
            env_values=env_values,
            env_keys=("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_OAUTH_TOKEN"),
            token_files=(state_dir / "plan_access.json", state_dir / "openai_oauth.json"),
            now=now_ts,
            ok_detail="OpenAI credentials present",
            missing_detail="No OPENAI_API_KEY in Jaeger env",
        ),
        _status_from_secret_or_file(
            "gemini",
            env_values=env_values,
            env_keys=("GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_OAUTH_TOKEN"),
            token_files=(state_dir / "gemini_oauth.json",),
            now=now_ts,
            ok_detail="Gemini credentials present",
            missing_detail="No GEMINI_API_KEY in Jaeger env",
        ),
        _status_from_secret_or_file(
            "xai",
            env_values=env_values,
            env_keys=("XAI_API_KEY", "GROK_API_KEY"),
            token_files=(state_dir / "xai_access.json",),
            now=now_ts,
            ok_detail="xAI credentials present",
            missing_detail="No XAI_API_KEY or xAI session configured",
        ),
        _status_from_secret_or_file(
            "youtube",
            env_values=env_values,
            env_keys=("YOUTUBE_API_KEY", "YOUTUBE_OAUTH_TOKEN"),
            token_files=(state_dir / "youtube_oauth.json", state_dir / "youtube_token.json"),
            now=now_ts,
            ok_detail="YouTube credentials present",
            missing_detail="No YouTube OAuth token or API key configured",
        ),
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

    warnings = [c for c in checks if c["status"] in ("expired", "expiring_soon", "missing_key", "error")]
    return {
        "ok": len(warnings) == 0,
        "checked_at": now_ts,
        "checks": checks,
        "warnings": warnings,
    }

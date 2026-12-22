"""Native xAI Grok OAuth 2.0 device-code manager backed by Jaeger's encrypted vault.

Attribution: xAI OAuth 2.0 device-code protocol & single-use refresh-token
rotation pattern adapted from Nous Research's `hermes-agent` (`hermes_cli/auth_xai.py`,
MIT License). Stores credentials strictly in JaegerAI's own vault (`intelligence_usage.sqlite3`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from jaeger_models.intelligence_manager import IntelligenceUsageManager
from jaeger_models.xai_oauth import (
    DEFAULT_XAI_OAUTH_BASE_URL,
    XAI_OAUTH_PREFIX,
    XaiOAuthError,
    XaiOAuthModel,
    discover_xai_oidc,
    list_xai_oauth_models,
    poll_xai_device_token,
    refresh_xai_tokens,
    request_xai_device_code,
    xai_token_is_expiring,
)

from .vault import default_vault_backend

logger = logging.getLogger(__name__)

PROVIDER = "grok"


class XaiAccess:
    """Manages xAI Grok OAuth device-code login, vault storage, refresh rotation, and model discovery."""

    def __init__(self, state_dir: Path, *, manager: IntelligenceUsageManager | None = None) -> None:
        self.manager = manager or IntelligenceUsageManager(state_dir / "intelligence_usage.sqlite3")
        self._db = self.manager.db_path
        self._key = "xai-oauth-" + hashlib.sha256(str(self._db.resolve()).encode()).hexdigest()[:24]
        self._lock = threading.RLock()
        self._poll_task: asyncio.Task[Any] | None = None
        self.status = "idle"
        self._pending: dict[str, Any] = {}
        self._last_error = ""
        self._models_cache_ts = 0.0
        self._models_cache: list[dict[str, Any]] = []

    def _load(self) -> dict[str, Any]:
        raw = default_vault_backend(self._db).get_secret(self._key)
        return dict(raw) if isinstance(raw, dict) else {}

    def _save(self, record: dict[str, Any]) -> None:
        default_vault_backend(self._db).set_secret(self._key, record)

    def connected(self) -> bool:
        saved = self._load()
        return bool(str(saved.get("access_token") or "").strip() and str(saved.get("refresh_token") or "").strip())

    def status_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": self.status,
            "connected": self.connected(),
        }
        if self._pending:
            out.update(
                {
                    "user_code": self._pending.get("user_code", ""),
                    "verification_uri": self._pending.get("verification_uri", ""),
                    "verification_uri_complete": self._pending.get("verification_uri_complete", ""),
                    "expires_at": self._pending.get("expires_at"),
                }
            )
        if self._last_error:
            out["error"] = self._last_error
        return out

    def token(self, *, force_refresh: bool = False) -> str:
        with self._lock:
            saved = self._load()
            access = str(saved.get("access_token") or "").strip()
            refresh = str(saved.get("refresh_token") or "").strip()
            if not access or not refresh:
                raise XaiOAuthError("Connect Grok (xAI OAuth) first.", code="xai_not_connected", relogin_required=True)
            if force_refresh or xai_token_is_expiring(access):
                endpoint = str(saved.get("token_endpoint") or "").strip()
                try:
                    rotated = refresh_xai_tokens(refresh, token_endpoint=endpoint)
                except XaiOAuthError as exc:
                    if exc.relogin_required:
                        self._forget()
                    raise
                saved.update(rotated)
                saved["last_refresh"] = time.time()
                self._save(saved)
                access = rotated["access_token"]
            return access

    def _forget(self) -> None:
        self._save({})
        self._models_cache = []
        self._models_cache_ts = 0.0
        self.manager.disconnect(PROVIDER)

    def disconnect(self) -> bool:
        with self._lock:
            self._pending = {}
            self._last_error = ""
            self.status = "idle"
            self._forget()
            return True

    def model(self, model_id: str, *, timeout_s: float = 120.0) -> XaiOAuthModel:
        return XaiOAuthModel(model_id.removeprefix(XAI_OAUTH_PREFIX), self.token, base_url=DEFAULT_XAI_OAUTH_BASE_URL, timeout_s=timeout_s)

    def list_models(self, *, cache_ttl_s: float = 60.0) -> list[dict[str, Any]]:
        if not self.connected():
            return []
        now = time.monotonic()
        with self._lock:
            if self._models_cache and (now - self._models_cache_ts) < cache_ttl_s:
                return [dict(m) for m in self._models_cache]
        try:
            access = self.token()
            entries = list_xai_oauth_models(access)
        except XaiOAuthError:
            logger.debug("xAI OAuth model list refresh failed", exc_info=True)
            return []
        with self._lock:
            self._models_cache = [dict(m) for m in entries]
            self._models_cache_ts = time.monotonic()
        return entries

    async def stop(self, _app: Any = None) -> None:
        task, self._poll_task = self._poll_task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                logger.debug("Stopped pending xAI OAuth device-code poller")
        if self.status == "waiting":
            self.status = "expired"
            self._pending = {}

    async def begin_device_login(self, on_complete: Callable[[str], Any] | None = None) -> dict[str, Any]:
        await self.stop()
        discovery = await asyncio.to_thread(discover_xai_oidc)
        device = await asyncio.to_thread(request_xai_device_code)
        expires_at = time.time() + int(device["expires_in"])
        self._pending = {
            "user_code": device["user_code"],
            "verification_uri": device["verification_uri"],
            "verification_uri_complete": device["verification_uri_complete"],
            "expires_at": expires_at,
        }
        self._last_error = ""
        self.status = "waiting"

        async def _poll() -> None:
            interval = max(2, int(device["interval"]))
            try:
                while time.time() < expires_at:
                    await asyncio.sleep(interval)
                    state, tokens = await asyncio.to_thread(
                        poll_xai_device_token,
                        discovery["token_endpoint"],
                        device["device_code"],
                    )
                    if state == "slow_down":
                        interval = min(interval + 2, 15)
                        continue
                    if state == "pending" or tokens is None:
                        continue
                    with self._lock:
                        self._save(
                            {
                                **tokens,
                                "token_endpoint": discovery["token_endpoint"],
                                "base_url": DEFAULT_XAI_OAUTH_BASE_URL,
                                "auth_mode": "oauth_device_code",
                                "last_refresh": time.time(),
                            }
                        )
                        self._models_cache = []
                        self._models_cache_ts = 0.0
                    models = await asyncio.to_thread(self.list_models, cache_ttl_s=0.0)
                    primary_mid = models[0]["id"] if models else f"{XAI_OAUTH_PREFIX}grok-4"
                    await asyncio.to_thread(
                        self.manager.upsert_connection,
                        PROVIDER,
                        status="connected",
                        qualified=True,
                        model_id=primary_mid,
                        account_label="xAI OAuth (SuperGrok)",
                        billing_kind="subscription",
                    )
                    if on_complete is not None:
                        try:
                            await asyncio.to_thread(on_complete, primary_mid)
                        except Exception:  # noqa: BLE001
                            logger.debug("xAI OAuth post-login callback failed", exc_info=True)
                    self.status = "verified"
                    self._pending = {}
                    return
                self.status = "expired"
                self._pending = {}
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("xAI OAuth device-code polling ended with error: %s", exc, exc_info=True)
                self._last_error = str(exc)
                self.status = "failed"
                self._pending = {}

        self._poll_task = asyncio.create_task(_poll())
        return {
            "url": device["verification_uri_complete"],
            "verification_uri": device["verification_uri"],
            "user_code": device["user_code"],
            "expires_in": device["expires_in"],
        }

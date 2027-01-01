"""Owner-initiated, one-time Google sign-in for one Gateway profile."""

from __future__ import annotations

import asyncio
import errno
import logging
import secrets
import sqlite3
from pathlib import Path

from aiohttp import web
from jaeger_models import ultra_oauth as google

from .settings_providers import _set_provider_disconnected
from .store import GatewayStore

PROVIDER = "google-ai-ultra"
# Allow time for a separate-device passkey prompt. Codes are exchanged immediately.
SIGN_IN_TIMEOUT_SECONDS = 30 * 60
ACTIONS = {"ultra_start", "ultra_status", "ultra_cancel", "ultra_logout", "ultra_balance"}


class UltraSignIn:
    def __init__(self, store: GatewayStore):
        self.store = store
        self.lock = asyncio.Lock()
        self.runner: web.AppRunner | None = None
        self.timer: asyncio.TimerHandle | None = None
        self._closing: set[asyncio.Task] = set()
        self.status = "idle"
        self.url = ""

    @property
    def root(self) -> Path:
        return self.store.db_path.parent

    async def cleanup(self, _app: web.Application) -> None:
        async with self.lock:
            await self._close()

    async def _close(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
        self.url = ""

    def _closed(self, task: asyncio.Task) -> None:
        self._closing.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logging.getLogger(__name__).warning("Ultra callback listener cleanup failed")

    async def _expire(self, runner):
        async with self.lock:
            if self.runner is runner:
                if self.status in {"pending", "checking"}:
                    self.status = "expired"
                await self._close()

    async def action(self, request: web.Request, action: str, data: dict) -> dict:
        if data != {"provider": PROVIDER} or action not in ACTIONS:
            raise ValueError("Invalid Gemini action")
        if request.remote not in {"127.0.0.1", "::1"} or request.headers.get("Forwarded") or request.headers.get("X-Forwarded-For"):
            raise ValueError("Open Jaeger on the Gateway computer to manage Google sign-in.")
        async with self.lock:
            result = {"ok": True, "action": action, "provider": PROVIDER}
            if action == "ultra_start":
                if self.status not in {"pending", "checking"}:
                    await self._close()
                    await self._start()
                if self.url and self.status == "pending":
                    result["sign_in_url"] = self.url
            elif action == "ultra_balance":
                try:
                    phase = await asyncio.to_thread(google.check_balance_phase, self.root)
                except (OSError, google.GoogleSubscriptionAuthError):
                    phase = "unknown"
                return {**result, "phase": phase}
            elif action != "ultra_status":
                self.status = "cancelled"
                await self._close()
                if action == "ultra_logout":
                    await asyncio.to_thread(google.logout, self.root)
                    await asyncio.to_thread(_set_provider_disconnected, self.store, PROVIDER, True)
                    self.status = "signed_out"
            return {**result, "phase": self.status}

    async def _start(self):
        client = google.registration(self.root)
        if not client:
            self.status = "needs_client"
            return

        fixed = bool(client.get("redirect_uri"))
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                   "Content-Security-Policy": "default-src 'none'"}

        def finish():
            task = asyncio.create_task(self._expire(runner))
            self._closing.add(task)
            task.add_done_callback(self._closed)

        async def result_page(request: web.Request):
            if request.host != host or self.runner is not runner or self.status in {"pending", "checking"}:
                return web.Response(status=400, headers=headers)
            asyncio.get_running_loop().call_soon(finish)
            message = "Google account connected. Check Ultra access in Settings." if self.status == "connected" else "Gemini sign-in did not complete."
            return web.Response(text=message + " Return to Jaeger AI Settings.", headers=headers)

        async def callback(request: web.Request):
            if (request.host != host or self.runner is not runner or self.status != "pending"
                    or len(request.query.getall("state", [])) != 1
                    or not secrets.compare_digest(request.query["state"].encode(), start.state.encode())):
                return web.Response(text="Invalid or expired sign-in.", status=400, headers=headers)
            self.status = "checking"
            if self.timer:
                self.timer.cancel()
            self.timer = asyncio.get_running_loop().call_later(60, finish)
            try:
                if "error" in request.query or len(request.query.getall("code", [])) != 1 or not request.query["code"]:
                    self.status = "denied"
                else:
                    record = await asyncio.to_thread(google.exchange, self.root, start, request.query["code"])
                    if self.runner is not runner or self.status != "checking":
                        return web.Response(text="Sign-in cancelled.", status=400, headers=headers)
                    _set_provider_disconnected(self.store, PROVIDER, False)
                    google.save(self.root, record)
                    self.status = "connected"
            except (google.InvalidClient, google.InvalidGrant) as error:
                if self.runner is runner and self.status == "checking":
                    self.status = "invalid_client" if isinstance(error, google.InvalidClient) else "invalid_grant"
            except (RuntimeError, ValueError, OSError, KeyError, TypeError, AttributeError, sqlite3.Error):
                if self.runner is runner and self.status == "checking":
                    self.status = "failed"
            if self.runner is runner and self.timer:
                self.timer.cancel()
                self.timer = asyncio.get_running_loop().call_later(10, finish)
            raise web.HTTPSeeOther(location="/result", headers=headers)

        app = web.Application()
        app.router.add_get("/" if fixed else "/oauth2callback", callback, allow_head=False)
        app.router.add_get("/result", result_page, allow_head=False)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
        self.runner = runner
        try:
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", google.WEB_PORT if fixed else 0).start()
            host = f"127.0.0.1:{runner.addresses[0][1]}"
            start = google.begin(self.root, runner.addresses[0][1])
            if (start.redirect_uri == google.web_callback()) != fixed:
                raise ValueError("Registration changed during sign-in.")
            self.url = start.authorize_url
            self.status = "pending"
            loop = asyncio.get_running_loop()
            self.timer = loop.call_later(SIGN_IN_TIMEOUT_SECONDS, finish)
        except (OSError, RuntimeError, ValueError) as error:
            await self._close()
            self.status = "port_busy" if isinstance(error, OSError) and error.errno == errno.EADDRINUSE else "failed"

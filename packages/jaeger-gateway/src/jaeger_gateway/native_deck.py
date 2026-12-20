"""One opt-in USB controller per serving Gateway, independent of HTTP client sessions."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from aiohttp import web
from jaeger_hardware import NativeStreamDeckController

IS_MACOS = sys.platform == "darwin"
log = logging.getLogger(__name__)


class NativeDeck:
    def __init__(
        self,
        state_dir: Path,
        enabled: Callable[[], bool],
        snapshot: Callable[[], dict[str, Any]],
        dispatch: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> None:
        self.path = state_dir / "native-stream-deck.json"
        self.enabled = enabled
        self.snapshot = snapshot
        self.dispatch = dispatch
        self.controller: NativeStreamDeckController | None = None
        self._monitor: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._running = False
        self._shutdown = asyncio.Event()
        self._error = ""

    def status(self) -> dict[str, Any]:
        if self.controller is None:
            return {"owner": "none", "error": self._error}
        status = self.controller.status()
        if not self._running or not status["hid"]["connected"]:
            status["owner"] = "none"
        if self._error:
            status["error"] = self._error
        return status

    def wallpaper_visible(self) -> bool:
        if self.controller is None:
            return False
        settings = self.controller.status()["settings"]
        if settings["wallpaper_mode"] == "off" or settings["standby_mode"] == "black":
            return False
        return bool(
            settings["wallpaper_loaded"]
            or (
                settings["standby_mode"] == "slideshow"
                and settings["wallpaper_gallery"]
            )
        )

    def _key(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        # Called on the controller's key worker, never on the IOKit callback thread.
        loop = self._loop
        if not self._running or loop is None or not self.enabled():
            return {"ok": False, "error": "stream_deck_disabled"}
        future = asyncio.run_coroutine_threadsafe(self.dispatch(action, args), loop)
        try:
            result = future.result(timeout=25)
        except Exception:
            future.cancel()
            log.exception("Stream Deck action failed: %s", action)
            return {"ok": False, "error": "deck_action_failed"}
        if not result.get("ok", False):
            log.warning(
                "Stream Deck action %s rejected: %s", action, result.get("error")
            )
        return result

    async def start(self) -> None:
        if self._monitor is not None or not IS_MACOS or not self.path.is_file():
            return
        self._shutdown.clear()
        self._loop = asyncio.get_running_loop()
        try:
            from PIL import Image  # noqa: F401 - check before claiming the device

            self.controller = NativeStreamDeckController(
                state_provider=self.snapshot,
                action_handler=self._key,
                settings_path=self.path,
            )
        except (ImportError, OSError, TypeError, ValueError) as exc:
            self._error = str(exc)
            log.exception("Cannot initialize native Stream Deck")
            return
        self._monitor = asyncio.create_task(
            self._watch(), name="jaeger-stream-deck-module"
        )

    async def _watch(self) -> None:
        assert self.controller is not None
        while self._loop is not None:
            try:
                enabled = self.enabled()
                if enabled and not self._running:
                    await asyncio.to_thread(self.controller.start)
                    self._running = True
                    self._error = ""
                elif not enabled and self._running:
                    self._running = False
                    await asyncio.to_thread(self.controller.stop)
            except Exception as exc:
                self._error = str(exc)
                log.exception("Stream Deck module transition failed")
            try:
                await asyncio.wait_for(self._shutdown.wait(), timeout=1)
            except TimeoutError:
                log.debug("native deck shutdown wait timed out; polling again")
                continue

    async def stop(self) -> None:
        self._loop = None
        self._shutdown.set()
        if self._monitor is not None:
            # Let any in-flight USB open finish before closing the same handle.
            await self._monitor
            self._monitor = None
        if self.controller is not None and self._running:
            self._running = False
            await asyncio.to_thread(self.controller.stop)


NATIVE_DECK = web.AppKey("jaeger.native_deck", NativeDeck)

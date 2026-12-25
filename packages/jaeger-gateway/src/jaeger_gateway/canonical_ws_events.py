"""Canonical session events shared by replay and live WebSocket subscriptions."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from typing import Any

from aiohttp import web

from .canonical_ws_helpers import CallerContext, translate_hub_event
from .contracts import validate_event_payload
from .stream import SessionEventHub

logger = logging.getLogger(__name__)


def session_event(
    record: Mapping[str, Any], *, session_id: str, authority_epoch: int, caller: CallerContext
) -> dict[str, Any] | None:
    """Apply identical visibility, generation and payload rules to replay and live delivery."""
    if not caller.approvals.visible(record):
        return None
    mapped = translate_hub_event(record)
    if mapped is None:
        return None
    name, payload, generation = mapped
    validated = validate_event_payload(name, payload).model_dump(mode="json", exclude_none=False)
    return {
        "seq": max(1, int(record["seq"])),
        "event": name,
        "session_id": session_id,
        "authority_epoch": authority_epoch,
        "execution_generation": max(0, generation),
        "timestamp_ms": int(time.time() * 1000),
        "payload": validated,
    }


class SocketSubscriptions:
    """Serialize replies and events on one socket, with one live cursor per session."""

    def __init__(
        self, ws: web.WebSocketResponse, hub: SessionEventHub, *, caller: CallerContext, authority_epoch: int
    ) -> None:
        self._ws = ws
        self._hub = hub
        self._caller = caller
        self._epoch = authority_epoch
        self._send_lock = asyncio.Lock()
        self._tasks: dict[str, asyncio.Task[None]] = {}

    async def send(self, frame: Mapping[str, Any]) -> None:
        async with self._send_lock:
            if not self._ws.closed:
                await self._ws.send_json(dict(frame))

    def subscribe(self, session_id: str, start_cursor: int) -> None:
        task = self._tasks.get(session_id)
        if task is not None and not task.done():
            return
        self._tasks[session_id] = asyncio.create_task(
            self._pump(session_id, max(0, int(start_cursor))), name=f"jaeger-ws-pump-{session_id[:12]}"
        )

    async def _pump(self, session_id: str, cursor: int) -> None:
        try:
            while not self._ws.closed:
                events = await self._hub.wait_for_events_async(session_id, cursor, timeout=10.0)
                for record in events:
                    # Advance even for hidden or unmapped events so one bad record cannot kill the live pump.
                    cursor = max(cursor, int(record["seq"]))
                    try:
                        event = session_event(
                            record, session_id=session_id, authority_epoch=self._epoch, caller=self._caller
                        )
                    except Exception:
                        logger.warning(
                            "Skipping invalid/unmapped WS event seq=%s type=%r for session=%s",
                            record.get("seq"),
                            record.get("event"),
                            session_id,
                            exc_info=True,
                        )
                        continue
                    if event is not None:
                        await self.send({"jsonrpc": "2.0", "method": "event", "params": event})
        except (asyncio.CancelledError, ConnectionResetError):
            logger.debug("Canonical WS pump closed for session=%s", session_id)
        except Exception:
            logger.exception("Canonical WS event pump failed for session=%s", session_id)

    async def close(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
            self._tasks.clear()

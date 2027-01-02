"""In-process Global Real-Time Event Spine for instant multi-device & Office/Droid/MC sync.

Zero external message brokers (no Redis/RabbitMQ): uses a bounded ring buffer and
thread-safe asyncio queue fan-out so every connected Mac/iPad tab, Virtual Office,
Mind Panel, and Droid view updates the millisecond state changes anywhere in Jaeger.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Any, Callable, Mapping
import logging

logger = logging.getLogger(__name__)
STUDIO_CHANGED = "studio.changed"


class GlobalEventBus:
    """Thread-safe monotonic pub/sub event bus with Codync-style `rev` sync & unread/waiting dots."""

    def __init__(self, *, max_history: int = 120) -> None:
        self._lock = threading.RLock()
        self._seq = 0
        self._history: deque[dict[str, Any]] = deque(maxlen=max(20, int(max_history)))
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = []
        self._listeners: list[tuple[str, Callable[[dict[str, Any]], None]]] = []
        self._chat_latest_rev: dict[str, int] = {}
        self._chat_read_rev: dict[str, int] = {}
        self._chat_waiting_cards: dict[str, int] = {}

    def publish(self, event: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Publish an event from any thread and wake all connected SSE clients immediately."""
        pl = dict(payload or {})
        with self._lock:
            self._seq += 1
            rev = self._seq
            rec = {
                "seq": rev,
                "rev": rev,
                "event": str(event or "system.update"),
                "payload": pl,
                "timestamp": time.time(),
            }
            self._history.append(rec)
            chat_id = str(pl.get("bot_id") or pl.get("session_id") or "").strip()
            if chat_id:
                if event in ("bot.dm", "scheduled.result"):
                    self._chat_latest_rev[chat_id] = rev
                elif event == "approval.requested":
                    self._chat_latest_rev[chat_id] = rev
                    self._chat_waiting_cards[chat_id] = self._chat_waiting_cards.get(chat_id, 0) + 1
                elif event == "approval.resolved":
                    self._chat_waiting_cards[chat_id] = max(0, self._chat_waiting_cards.get(chat_id, 0) - 1)
            subs = list(self._subscribers)
            listeners = [fn for ev_name, fn in self._listeners if ev_name in ("*", event)]

        for fn in listeners:
            try:
                fn(rec)
            except Exception:  # noqa: BLE001
                logger.debug("GlobalEventBus listener error on %s", event, exc_info=True)
        for loop, queue in subs:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(self._safe_put, queue, rec)
            except RuntimeError:
                logger.debug("Suppressed exception", exc_info=True)
        return rec

    def mark_read(self, chat_id: str, *, rev: int | None = None) -> dict[str, Any]:
        cid = str(chat_id or "").strip()
        with self._lock:
            target = self._seq if rev is None else max(0, min(int(rev), self._seq))
            self._chat_read_rev[cid] = max(self._chat_read_rev.get(cid, 0), target)
            return self.chat_badge(cid)

    def chat_badge(self, chat_id: str) -> dict[str, Any]:
        cid = str(chat_id or "").strip()
        with self._lock:
            latest = self._chat_latest_rev.get(cid, 0)
            read = self._chat_read_rev.get(cid, 0)
            waiting = self._chat_waiting_cards.get(cid, 0)
            unread = 1 if latest > read else 0
            dot = "amber" if waiting > 0 else ("white" if unread > 0 else "none")
            return {
                "chat_id": cid,
                "latest_rev": latest,
                "read_rev": read,
                "waiting": waiting,
                "unread": unread + waiting,
                "dot": dot,
            }

    def all_badges(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            ids = set(self._chat_latest_rev) | set(self._chat_read_rev) | set(self._chat_waiting_cards)
            return {cid: self.chat_badge(cid) for cid in sorted(ids)}

    @staticmethod
    def _safe_put(queue: asyncio.Queue[dict[str, Any]], rec: dict[str, Any]) -> None:
        try:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    logger.debug("Suppressed exception", exc_info=True)
            queue.put_nowait(rec)
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    def recent(self, *, after_seq: int = 0, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            items = [e for e in self._history if int(e["seq"]) > int(after_seq)]
            return items[-max(1, int(limit)):]

    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    def on_event(self, event: str, handler: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Register an in-process callback for ``event`` (or ``'*'``); returns an unsubscribe callable."""
        entry = (str(event or "*"), handler)
        with self._lock:
            self._listeners.append(entry)

        def _remove() -> None:
            with self._lock:
                self._listeners = [it for it in self._listeners if it != entry]

        return _remove

    def subscribe(self) -> tuple[asyncio.Queue[dict[str, Any]], int]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        with self._lock:
            self._subscribers.append((loop, q))
            return q, self._seq

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers = [(lp, q) for (lp, q) in self._subscribers if q is not queue]


__all__ = ["GlobalEventBus"]

"""Event-driven Synthetic Intelligence (SI) Nervous System for JaegerAI.

Bridges Jaeger's existing GlobalEventBus, InitiativeEngine, and inbound HTTP webhooks
through a deterministic Attention Gate (deduplication, self-loop suppression, salience
scoring, and owner proactivity dial) to drive proactive, non-turn-based SI presence.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import time
from collections import deque
from typing import Any, Mapping

from aiohttp import web

from .routes_helpers import optional_json_body

logger = logging.getLogger(__name__)

SI_NERVOUS_KEY: web.AppKey[SINervousSystem] = web.AppKey("si_nervous_system", object)  # type: ignore[arg-type]

_SOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_VALID_PROACTIVITY = ("quiet", "balanced", "proactive")
_SALIENCE_RANK = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
_DEDUPE_WINDOW_S = 300.0


def _should_speak(proactivity: str, salience: str) -> bool:
    rank = _SALIENCE_RANK.get(salience, 1)
    if proactivity == "quiet":
        return False
    if proactivity == "proactive":
        return rank >= _SALIENCE_RANK["normal"]
    return rank >= _SALIENCE_RANK["high"]


def _translate_core_event(ev: str, pl: Mapping[str, Any]) -> dict[str, Any] | None:
    if ev == "approval.requested":
        title = str(pl.get("title") or pl.get("summary") or pl.get("tool") or "a pending action").strip()
        return {
            "source": "jaeger.approvals", "event": ev, "salience": "urgent",
            "summary": f"Approval needed: {title}",
            "spoken_text": f"Hey, I need your approval on {title}.", "target_tab": "work",
        }
    if ev == "work.run.finished":
        if not (pl.get("is_background") or str(pl.get("kind") or "") == "subagent"):
            return None
        agent = str(pl.get("agent") or "Ares").strip()
        task = str(pl.get("task") or pl.get("summary") or "a background task").strip()
        ok = str(pl.get("status") or "completed").lower() not in ("failed", "error")
        verb = "finished" if ok else "ran into an issue on"
        return {
            "source": "jaeger.work", "event": ev, "salience": "high",
            "summary": f"{agent} {verb} {task}",
            "spoken_text": f"{agent} just {verb} {task}.", "target_tab": "work",
        }
    if ev == "reminder.fired":
        text = str(pl.get("message") or pl.get("title") or pl.get("summary") or "Reminder").strip()
        return {
            "source": "jaeger.reminders", "event": ev, "salience": "high",
            "summary": f"Reminder: {text}", "spoken_text": f"Reminder: {text}.", "target_tab": "home",
        }
    if ev == "scheduled.result":
        summary = str(pl.get("summary") or pl.get("title") or "Scheduled routine completed").strip()
        return {
            "source": "jaeger.routines", "event": ev, "salience": "normal",
            "summary": summary, "spoken_text": f"Quick update: {summary}.", "target_tab": "work",
        }
    if ev == "initiative.action":
        summary = str(pl.get("summary") or pl.get("reason") or "Autonomous check-in").strip()
        return {
            "source": "jaeger.initiative", "event": ev, "salience": "normal",
            "summary": summary, "spoken_text": summary, "target_tab": "home",
        }
    if ev == "channel.inbound":
        sender = str(pl.get("sender") or "Someone").strip()
        chan = str(pl.get("channel") or "message").strip()
        preview = str(pl.get("preview") or "").strip()[:120]
        sal = "high" if pl.get("vip") or chan in ("imessage", "sms", "dm") else "normal"
        return {
            "source": f"jaeger.channel.{chan}", "event": ev, "salience": sal,
            "summary": f"{sender} ({chan}): {preview or 'new message'}",
            "spoken_text": f"New {chan} message from {sender}.", "target_tab": "chat",
        }
    return None


def _translate_system_event(ev: str, pl: Mapping[str, Any]) -> dict[str, Any] | None:
    if ev in ("self_repair.completed", "self_repair.rolled_back"):
        rolled = ev == "self_repair.rolled_back"
        summary = str(pl.get("summary") or ("Self-repair rolled back" if rolled else "Self-repair completed")).strip()
        return {
            "source": "jaeger.self_repair", "event": ev, "salience": "urgent" if rolled else "high",
            "summary": summary, "spoken_text": f"Heads up: {summary}.", "target_tab": "work",
        }
    if ev == "system.pressure":
        level = str(pl.get("level") or pl.get("pressure_level") or "").lower()
        if level not in ("high", "critical"):
            return None
        return {
            "source": "jaeger.sysmon", "event": ev, "salience": "urgent" if level == "critical" else "high",
            "summary": f"Mac memory pressure is {level}",
            "spoken_text": f"Heads up, your Mac memory pressure is {level}.", "target_tab": "machine",
        }
    if ev == "mail.triage.proposed":
        count = int(pl.get("count") or pl.get("proposed") or 0)
        urgent = int(pl.get("urgent") or pl.get("vip") or 0)
        if count <= 0 and urgent <= 0:
            return None
        summary = f"Mail triage ready ({count} item{'s' if count != 1 else ''})"
        return {
            "source": "jaeger.mail", "event": ev, "salience": "high" if urgent > 0 else "normal",
            "summary": summary, "spoken_text": f"{summary}.", "target_tab": "work",
        }
    if ev in ("hardware.power_tier", "hardware.estop"):
        is_estop = ev == "hardware.estop"
        tier = str(pl.get("tier") or "").lower()
        sal = "urgent" if (is_estop or "critical" in tier) else "high"
        summary = "Hardware E-Stop engaged" if is_estop else f"Hardware power mode: {tier or 'low power'}"
        return {
            "source": "jaeger.hardware", "event": ev, "salience": sal,
            "summary": summary, "spoken_text": f"Alert: {summary}.", "target_tab": "machine",
        }
    if ev == "peer.health" and pl.get("reachable") is False:
        peer = str(pl.get("name") or pl.get("peer_id") or "peer device").strip()
        return {
            "source": "jaeger.peers", "event": ev, "salience": "high",
            "summary": f"{peer} went offline", "spoken_text": f"{peer} went offline.", "target_tab": "settings",
        }
    if ev == "system.backup_verified" and pl.get("ok") is False:
        return {
            "source": "jaeger.backup", "event": ev, "salience": "high",
            "summary": "Backup verification failed",
            "spoken_text": "Heads up, the latest backup verification failed.", "target_tab": "settings",
        }
    if ev == "autodream.proposals_ready":
        count = int(pl.get("count") or 1)
        return {
            "source": "jaeger.autodream", "event": ev, "salience": "normal",
            "summary": f"{count} new skill proposal{'s' if count != 1 else ''} ready",
            "spoken_text": f"I prepared {count} new skill improvement{'s' if count != 1 else ''}.", "target_tab": "work",
        }
    if ev == "workout.audio_cue":
        cue = str(pl.get("cue") or pl.get("text") or "").strip()
        if not cue:
            return None
        return {
            "source": "jaeger.workout", "event": ev, "salience": "high",
            "summary": cue, "spoken_text": cue, "target_tab": "home",
        }
    if ev == "vision.sentry_alert":
        summary = str(pl.get("summary") or "Sentry motion alert").strip()
        return {
            "source": "jaeger.sentry", "event": ev, "salience": "high",
            "summary": summary, "spoken_text": f"Alert: {summary}.", "target_tab": "home",
        }
    return None


def _translate_bus_event(rec: Mapping[str, Any]) -> dict[str, Any] | None:
    ev = str(rec.get("event") or "").strip()
    pl = rec.get("payload") if isinstance(rec.get("payload"), Mapping) else {}
    if pl.get("self_triggered") or str(pl.get("actor") or "").lower() == "ai_agent":
        return None
    return _translate_core_event(ev, pl) or _translate_system_event(ev, pl)


class SINervousSystem:
    """Attention-gated event spine feeding proactive SI impulses to Home."""

    def __init__(
        self,
        *,
        global_bus: Any = None,
        initiative_engine: Any = None,
        proactivity: str = "balanced",
    ) -> None:
        self._lock = threading.RLock()
        self._global_bus = global_bus
        self._initiative = initiative_engine
        self._proactivity = proactivity if proactivity in _VALID_PROACTIVITY else "balanced"
        self._seq = 0
        self._history: deque[dict[str, Any]] = deque(maxlen=128)
        self._dedupe: dict[str, float] = {}
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any] | None]]] = []

        if global_bus is not None and hasattr(global_bus, "on_event"):
            try:
                global_bus.on_event("*", self._on_bus_event)
            except Exception:  # noqa: BLE001
                logger.debug("Unable to subscribe SI Nervous System to GlobalEventBus", exc_info=True)

    @property
    def proactivity(self) -> str:
        with self._lock:
            return self._proactivity

    def set_proactivity(self, mode: str) -> str:
        clean = (mode or "").strip().lower()
        if clean not in _VALID_PROACTIVITY:
            raise ValueError(f"proactivity must be one of {', '.join(_VALID_PROACTIVITY)}")
        with self._lock:
            self._proactivity = clean
            return self._proactivity

    def config_snapshot(self) -> dict[str, Any]:
        drives: dict[str, Any] | None = None
        if self._initiative is not None and hasattr(self._initiative, "status"):
            try:
                st = self._initiative.status()
                if isinstance(st, Mapping):
                    drives = dict(st.get("drives") or {})
            except Exception:  # noqa: BLE001
                logger.debug("Unable to read InitiativeEngine drives", exc_info=True)
        with self._lock:
            return {
                "ok": True,
                "proactivity": self._proactivity,
                "drives": drives,
                "recent_count": len(self._history),
            }

    def _on_bus_event(self, rec: Mapping[str, Any]) -> None:
        translated = _translate_bus_event(rec)
        if translated is None:
            return
        idem = f"bus:{rec.get('seq', '')}:{translated['event']}:{translated['summary']}"
        self._emit_impulse(**translated, idempotency_key=idem)

    def ingest_webhook(
        self,
        *,
        source: str,
        event: str = "webhook",
        summary: str = "",
        spoken_text: str = "",
        salience: str = "high",
        idempotency_key: str = "",
        payload: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Validate, deduplicate, and route an inbound webhook into the SI nervous system."""
        clean_src = (source or "").strip().lower()
        if not _SOURCE_RE.match(clean_src):
            raise ValueError("invalid webhook source")
        pl = dict(payload or {})
        if pl.get("self_triggered") or str(pl.get("actor") or "").lower() == "ai_agent":
            return {"accepted": False, "reason": "self_triggered_suppressed"}, False

        clean_salience = (salience or "high").strip().lower()
        if clean_salience not in _SALIENCE_RANK:
            clean_salience = "normal"
        clean_event = (event or "webhook").strip()[:64] or "webhook"
        clean_summary = (summary or str(pl.get("title") or pl.get("message") or f"{clean_src}: {clean_event}")).strip()[:240]
        clean_spoken = (spoken_text or clean_summary).strip()[:280]

        key = idempotency_key.strip()
        if not key:
            digest = hashlib.sha256(f"{clean_src}:{clean_event}:{clean_summary}".encode("utf-8")).hexdigest()[:24]
            key = f"wh:{digest}"

        impulse, emitted = self._emit_impulse(
            source=f"webhook.{clean_src}",
            event=clean_event,
            salience=clean_salience,
            summary=clean_summary,
            spoken_text=clean_spoken,
            target_tab="home",
            idempotency_key=key,
        )
        if emitted and self._global_bus is not None and hasattr(self._global_bus, "publish"):
            try:
                self._global_bus.publish("webhook.received", {
                    "source": clean_src,
                    "event": clean_event,
                    "summary": clean_summary,
                    "salience": clean_salience,
                    "seq": impulse["seq"],
                })
            except Exception:  # noqa: BLE001
                logger.debug("GlobalEventBus publish failed for webhook %s", clean_src, exc_info=True)
        return impulse, emitted

    def _emit_impulse(
        self,
        *,
        source: str,
        event: str,
        salience: str,
        summary: str,
        spoken_text: str,
        target_tab: str,
        idempotency_key: str,
    ) -> tuple[dict[str, Any], bool]:
        now = time.time()
        with self._lock:
            expired = [k for k, ts in self._dedupe.items() if now - ts > _DEDUPE_WINDOW_S]
            for k in expired:
                del self._dedupe[k]
            if idempotency_key and idempotency_key in self._dedupe:
                return {"duplicate": True, "idempotency_key": idempotency_key}, False
            if idempotency_key:
                self._dedupe[idempotency_key] = now
            self._seq += 1
            rec = {
                "seq": self._seq,
                "source": source,
                "event": event,
                "salience": salience,
                "summary": summary,
                "spoken_text": spoken_text,
                "should_speak": _should_speak(self._proactivity, salience),
                "target_tab": target_tab,
                "timestamp": now,
            }
            self._history.append(rec)
            subs = list(self._subscribers)

        for ev_loop, q in subs:
            if not ev_loop.is_closed():
                ev_loop.call_soon_threadsafe(q.put_nowait, rec)
        return rec, True

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history)[-max(1, min(int(limit), 100)):]

    def subscribe(self, ev_loop: asyncio.AbstractEventLoop) -> asyncio.Queue[dict[str, Any] | None]:
        q: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        with self._lock:
            self._subscribers.append((ev_loop, q))
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any] | None]) -> None:
        with self._lock:
            self._subscribers = [(lp, sq) for lp, sq in self._subscribers if sq is not q]


def ensure_si_nervous_system(
    app: web.Application,
    *,
    global_bus: Any = None,
    initiative_engine: Any = None,
) -> SINervousSystem:
    existing = app.get(SI_NERVOUS_KEY)
    if existing is not None:
        return existing
    ns = SINervousSystem(global_bus=global_bus, initiative_engine=initiative_engine)
    app[SI_NERVOUS_KEY] = ns
    return ns


def _format_si_sse(payload: Mapping[str, Any]) -> bytes:
    body = json.dumps(payload, separators=(",", ":"))
    return f"event: si.impulse\ndata: {body}\n\n".encode("utf-8")


def register_si_nervous_routes(
    app: web.Application,
    *,
    auth_fn: Any,
    global_bus: Any = None,
    initiative_engine: Any = None,
) -> SINervousSystem:
    """Register /v1/si/{config, webhooks/{source}, events} routes."""
    ns = ensure_si_nervous_system(app, global_bus=global_bus, initiative_engine=initiative_engine)

    async def get_config(request: web.Request) -> web.Response:
        if (err := await auth_fn(request)) is not None:
            return err
        return web.json_response(ns.config_snapshot())

    async def put_config(request: web.Request) -> web.Response:
        if (err := await auth_fn(request)) is not None:
            return err
        body = await optional_json_body(request)
        try:
            mode = ns.set_proactivity(str(body.get("proactivity") or ""))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "proactivity": mode})

    async def post_webhook(request: web.Request) -> web.Response:
        if (err := await auth_fn(request)) is not None:
            return err
        source = request.match_info["source"]
        body = await optional_json_body(request)
        idem = str(body.get("idempotency_key") or request.headers.get("X-Idempotency-Key") or "").strip()
        try:
            result, emitted = ns.ingest_webhook(
                source=source,
                event=str(body.get("event") or "webhook"),
                summary=str(body.get("summary") or body.get("message") or ""),
                spoken_text=str(body.get("spoken_text") or ""),
                salience=str(body.get("salience") or "high"),
                idempotency_key=idem,
                payload=body,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "emitted": emitted, "impulse": result})

    async def stream_si_events(request: web.Request) -> web.StreamResponse:
        if (err := await auth_fn(request)) is not None:
            return err
        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        await resp.prepare(request)
        ev_loop = asyncio.get_running_loop()
        q = ns.subscribe(ev_loop)
        try:
            for item in ns.recent(limit=10):
                await resp.write(_format_si_sse(item))
            if request.query.get("once") in ("1", "true"):
                return resp
            while True:
                item = await q.get()
                if item is None:
                    break
                await resp.write(_format_si_sse(item))
        except (ConnectionResetError, asyncio.CancelledError):
            logger.debug("SI nervous system SSE client disconnected")
        finally:
            ns.unsubscribe(q)
            try:
                await resp.write_eof()
            except (ConnectionResetError, RuntimeError):
                logger.debug("SI nervous system SSE stream already closed")
        return resp

    app.router.add_get("/v1/si/config", get_config)
    app.router.add_put("/v1/si/config", put_config)
    app.router.add_post("/v1/si/webhooks/{source}", post_webhook)
    app.router.add_get("/v1/si/events", stream_si_events)
    return ns


__all__ = [
    "SI_NERVOUS_KEY",
    "SINervousSystem",
    "ensure_si_nervous_system",
    "register_si_nervous_routes",
]

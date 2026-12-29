"""In-process async channel pollers and ingress supervisor for jaeger-channels."""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Awaitable, Callable, Mapping

from ._transport import (
    _DEFAULT_TIMEOUT_S,
    _DIGITS_RE,
    _MATRIX_ROOM_ID_RE,
    _TELEGRAM_TOKEN_RE,
    ChannelConfigError,
    _post_json,
    _safe_opener,
)
from .discord_guard import AmbientRoomBuffer, BotLoopGuard, is_mentioned
from .webhook import _validate_token, _validate_webhook_url

logger = logging.getLogger(__name__)

import sys


def _call_safe_opener() -> urllib.request.OpenerDirector:
    mod = sys.modules.get("jaeger_channels.adapters")
    fn = getattr(mod, "_safe_opener", _safe_opener) if mod is not None else _safe_opener
    return fn()


def _call_get_json(*args: Any, **kwargs: Any) -> tuple[int, Any]:
    mod = sys.modules.get("jaeger_channels.adapters")
    fn = getattr(mod, "_get_json", _get_json) if mod is not None else _get_json
    return fn(*args, **kwargs)


def _call_post_json(*args: Any, **kwargs: Any) -> tuple[int, Any]:
    mod = sys.modules.get("jaeger_channels.adapters")
    fn = getattr(mod, "_post_json", _post_json) if mod is not None else _post_json
    return fn(*args, **kwargs)


InboundCallback = Callable[[str, str, str, str, str, bool], Awaitable[None] | None]


class TelegramPoller:
    """In-process asyncio long-poller for Telegram Bot API `getUpdates`."""

    def __init__(
        self,
        bot_token: str,
        *,
        on_message: InboundCallback,
        allowed_chat_ids: set[str] | None = None,
        auto_reply_owner: bool = False,
        api_base: str = "https://api.telegram.org",
        poll_interval_s: float = 2.0,
    ) -> None:
        token = (bot_token or "").strip()
        if not _TELEGRAM_TOKEN_RE.match(token):
            raise ChannelConfigError("invalid Telegram bot token format")
        self._endpoint = f"{_validate_webhook_url(api_base.rstrip('/'))}/bot{token}/getUpdates"
        self._on_message = on_message
        self._allowed = {str(c).strip() for c in (allowed_chat_ids or set()) if str(c).strip()}
        self._auto_reply = bool(auto_reply_owner)
        self._poll_interval_s = max(0.2, float(poll_interval_s))
        self._opener = _call_safe_opener()
        self._offset = 0

    def fetch_updates_sync(self, *, timeout_s: int = 10) -> list[dict[str, Any]]:
        status, parsed = _call_post_json(
            self._opener,
            self._endpoint,
            {"offset": self._offset, "timeout": max(0, min(int(timeout_s), 25)), "allowed_updates": ["message"]},
            timeout_s=max(5.0, float(timeout_s) + 5.0),
        )
        if not (200 <= status < 300 and parsed.get("ok") is True):
            return []
        raw_list = parsed.get("result")
        return [u for u in raw_list if isinstance(u, dict)] if isinstance(raw_list, list) else []

    async def poll_once(self, *, timeout_s: int = 0) -> int:
        updates = await asyncio.to_thread(self.fetch_updates_sync, timeout_s=timeout_s)
        processed = 0
        for upd in updates:
            uid = upd.get("update_id")
            if isinstance(uid, int):
                self._offset = max(self._offset, uid + 1)
            msg = upd.get("message")
            if not isinstance(msg, dict):
                continue
            text = str(msg.get("text") or "").strip()
            if not text:
                continue
            chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
            chat_id = str(chat.get("id") or "").strip()
            if not chat_id:
                continue
            if self._allowed and chat_id not in self._allowed:
                continue
            sender_obj = msg.get("from") if isinstance(msg.get("from"), dict) else {}
            sender = str(sender_obj.get("username") or sender_obj.get("id") or chat_id)
            msg_id = str(msg.get("message_id") or uid or "")
            if not msg_id:
                continue
            res = self._on_message("telegram", chat_id, msg_id, sender, text, self._auto_reply)
            if asyncio.iscoroutine(res):
                await res
            processed += 1
        return processed

    async def run_forever(self) -> None:
        while True:
            try:
                await self.poll_once(timeout_s=15)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
            await asyncio.sleep(self._poll_interval_s)


def _get_json(
    opener: urllib.request.OpenerDirector,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> tuple[int, Any]:
    req_headers = {
        "Accept": "application/json",
        "User-Agent": "jaeger-channels/0.2",
        **(dict(headers or {})),
    }
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with opener.open(req, timeout=timeout_s) as resp:
        status = int(resp.status)
        raw = resp.read(200_000)
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace")) if raw else None
        except json.JSONDecodeError:
            parsed = None
        return status, parsed


class DiscordChannelPoller:
    """In-process asyncio poller for allowlisted Discord Bot API text channels."""

    def __init__(
        self,
        bot_token: str,
        channel_ids: list[str],
        *,
        on_message: InboundCallback,
        allowed_user_ids: set[str] | None = None,
        auto_reply_owner: bool = False,
        api_base: str = "https://discord.com/api/v10",
        poll_interval_s: float = 4.0,
        mention_tokens: list[str] | None = None,
        ambient_buffer: AmbientRoomBuffer | None = None,
        loop_guard: BotLoopGuard | None = None,
        skip_initial_backlog: bool = False,
    ) -> None:
        self._token = _validate_token((bot_token or "").strip())
        self._base = _validate_webhook_url(api_base.rstrip("/"))
        valid_cids = [str(c).strip() for c in channel_ids if _DIGITS_RE.match(str(c).strip())]
        if not valid_cids:
            raise ChannelConfigError("DiscordChannelPoller requires at least one numeric channel_id")
        self._channels = valid_cids
        self._on_message = on_message
        self._allowed_users = {str(u).strip() for u in (allowed_user_ids or set()) if str(u).strip()}
        self._auto_reply = bool(auto_reply_owner)
        self._poll_interval_s = max(0.5, float(poll_interval_s))
        self._mention_tokens = [t.strip() for t in (mention_tokens or []) if t and t.strip()]
        self._ambient = ambient_buffer or AmbientRoomBuffer()
        self._loop_guard = loop_guard or BotLoopGuard()
        self._opener = _call_safe_opener()
        self._skip_initial_backlog = bool(skip_initial_backlog)
        self._seeded_channels: set[str] = set()
        self._last_id: dict[str, str] = {}

    @property
    def ambient_buffer(self) -> AmbientRoomBuffer:
        return self._ambient

    def _fetch_channel_sync(self, channel_id: str) -> list[dict[str, Any]]:
        qs = f"?limit=10&after={self._last_id[channel_id]}" if channel_id in self._last_id else "?limit=10"
        url = f"{self._base}/channels/{channel_id}/messages{qs}"
        status, parsed = _call_get_json(self._opener, url, headers={"Authorization": f"Bot {self._token}"}, timeout_s=10.0)
        if not (200 <= status < 300 and isinstance(parsed, list)):
            return []
        return [m for m in reversed(parsed) if isinstance(m, dict)]

    async def poll_once(self) -> int:
        processed = 0
        for cid in self._channels:
            msgs = await asyncio.to_thread(self._fetch_channel_sync, cid)
            if self._skip_initial_backlog and cid not in self._seeded_channels:
                self._seeded_channels.add(cid)
                for msg in msgs:
                    mid = str(msg.get("id") or "").strip()
                    if mid:
                        self._last_id[cid] = mid
                continue
            for msg in msgs:
                mid = str(msg.get("id") or "").strip()
                if not mid:
                    continue
                self._last_id[cid] = mid
                author = msg.get("author") if isinstance(msg.get("author"), dict) else {}
                is_bot = bool(author.get("bot"))
                if is_bot:
                    self._loop_guard.allow_inbound(cid, is_bot_author=True)
                    continue
                uid = str(author.get("id") or "").strip()
                if self._allowed_users and uid not in self._allowed_users:
                    continue
                text = str(msg.get("content") or "").strip()
                if not text:
                    continue
                sender = str(author.get("username") or uid or "discord_user")
                if self._mention_tokens and not is_mentioned(text, self._mention_tokens):
                    self._ambient.record(cid, sender, text)
                    continue
                allowed, _reason = self._loop_guard.allow_inbound(cid, is_bot_author=False)
                if not allowed:
                    self._ambient.record(cid, sender, text)
                    continue
                context_prefix = self._ambient.format_context(cid, limit=8)
                delivered_text = f"{context_prefix}\n\n{text}" if context_prefix else text
                res = self._on_message("discord", cid, mid, sender, delivered_text, self._auto_reply)
                if asyncio.iscoroutine(res):
                    await res
                self._loop_guard.record_reply(cid)
                processed += 1
        return processed

    async def run_forever(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
            await asyncio.sleep(self._poll_interval_s)


class SlackChannelPoller:
    """In-process asyncio poller for allowlisted Slack Bot API channels (`conversations.history`)."""

    def __init__(
        self,
        bot_token: str,
        channel_ids: list[str],
        *,
        on_message: InboundCallback,
        allowed_user_ids: set[str] | None = None,
        auto_reply_owner: bool = False,
        api_base: str = "https://slack.com/api",
        poll_interval_s: float = 4.0,
        skip_initial_backlog: bool = False,
    ) -> None:
        self._token = _validate_token((bot_token or "").strip())
        self._base = _validate_webhook_url(api_base.rstrip("/"))
        valid_cids = [str(c).strip() for c in channel_ids if str(c).strip() and len(str(c).strip()) <= 64]
        if not valid_cids:
            raise ChannelConfigError("SlackChannelPoller requires at least one channel_id")
        self._channels = valid_cids
        self._on_message = on_message
        self._allowed_users = {str(u).strip() for u in (allowed_user_ids or set()) if str(u).strip()}
        self._auto_reply = bool(auto_reply_owner)
        self._poll_interval_s = max(0.5, float(poll_interval_s))
        self._opener = _call_safe_opener()
        self._skip_initial_backlog = bool(skip_initial_backlog)
        self._seeded_channels: set[str] = set()
        self._oldest_ts: dict[str, str] = {}

    def _fetch_channel_sync(self, channel_id: str) -> list[dict[str, Any]]:
        import urllib.parse

        params: dict[str, Any] = {"channel": channel_id, "limit": 10}
        if channel_id in self._oldest_ts:
            params["oldest"] = self._oldest_ts[channel_id]
        url = f"{self._base}/conversations.history?{urllib.parse.urlencode(params)}"
        status, parsed = _call_get_json(self._opener, url, headers={"Authorization": f"Bearer {self._token}"}, timeout_s=10.0)
        if not (200 <= status < 300 and isinstance(parsed, dict) and parsed.get("ok") is True):
            return []
        raw = parsed.get("messages")
        if not isinstance(raw, list):
            return []
        valid = [m for m in raw if isinstance(m, dict)]
        valid.sort(key=lambda m: str(m.get("ts") or ""))
        return valid

    async def poll_once(self) -> int:
        processed = 0
        for cid in self._channels:
            msgs = await asyncio.to_thread(self._fetch_channel_sync, cid)
            if self._skip_initial_backlog and cid not in self._seeded_channels:
                self._seeded_channels.add(cid)
                for msg in msgs:
                    ts = str(msg.get("ts") or "").strip()
                    if ts:
                        self._oldest_ts[cid] = ts
                continue
            for msg in msgs:
                ts = str(msg.get("ts") or "").strip()
                if not ts:
                    continue
                if cid in self._oldest_ts and ts <= self._oldest_ts[cid]:
                    continue
                self._oldest_ts[cid] = ts
                if msg.get("bot_id") or msg.get("subtype") == "bot_message":
                    continue
                uid = str(msg.get("user") or "").strip()
                if self._allowed_users and uid not in self._allowed_users:
                    continue
                text = str(msg.get("text") or "").strip()
                if not text:
                    continue
                res = self._on_message("slack", cid, ts, uid or "slack_user", text, self._auto_reply)
                if asyncio.iscoroutine(res):
                    await res
                processed += 1
        return processed

    async def run_forever(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
            await asyncio.sleep(self._poll_interval_s)


class MatrixChannelPoller:
    """In-process asyncio poller for Matrix Client-Server API v3 /sync."""

    def __init__(
        self,
        homeserver_url: str,
        access_token: str,
        *,
        on_message: InboundCallback,
        room_ids: list[str] | None = None,
        allowed_senders: set[str] | None = None,
        bot_user_id: str | None = None,
        auto_reply_owner: bool = False,
        poll_interval_s: float = 4.0,
        skip_initial_backlog: bool = False,
    ) -> None:
        self._base = _validate_webhook_url((homeserver_url or "").strip().rstrip("/"))
        self._token = _validate_token((access_token or "").strip())
        valid_rooms: set[str] = set()
        for rid in room_ids or ():
            s = str(rid).strip()
            if s:
                if len(s) > 255 or not _MATRIX_ROOM_ID_RE.match(s):
                    raise ChannelConfigError(f"invalid Matrix room_id: {s!r}")
                valid_rooms.add(s)
        self._room_ids = valid_rooms
        self._allowed_senders = {str(u).strip() for u in (allowed_senders or set()) if str(u).strip()}
        self._bot_user_id = (bot_user_id or "").strip() or None
        self._on_message = on_message
        self._auto_reply = bool(auto_reply_owner)
        self._poll_interval_s = max(0.5, float(poll_interval_s))
        self._opener = _call_safe_opener()
        self._skip_initial_backlog = bool(skip_initial_backlog)
        self._seeded_sync = False
        self._next_batch: str | None = None
        self._seen_events: set[str] = set()

    def _sync_once_sync(self) -> dict[str, Any]:
        params: dict[str, Any] = {"timeout": 0}
        if self._next_batch:
            params["since"] = self._next_batch
        url = f"{self._base}/_matrix/client/v3/sync?{urllib.parse.urlencode(params)}"
        status, parsed = _call_get_json(
            self._opener,
            url,
            headers={"Authorization": f"Bearer {self._token}"},
            timeout_s=15.0,
        )
        if not (200 <= status < 300 and isinstance(parsed, dict)):
            return {}
        return parsed

    async def poll_once(self) -> int:
        payload = await asyncio.to_thread(self._sync_once_sync)
        if not payload:
            return 0
        next_batch = str(payload.get("next_batch") or "").strip()
        if next_batch:
            self._next_batch = next_batch
        if self._skip_initial_backlog and not self._seeded_sync:
            self._seeded_sync = True
            return 0
        rooms = payload.get("rooms")
        joined = rooms.get("join") if isinstance(rooms, dict) else None
        if not isinstance(joined, dict):
            return 0
        processed = 0
        for room_id, room_data in joined.items():
            rid = str(room_id or "").strip()
            if not rid or (self._room_ids and rid not in self._room_ids):
                continue
            timeline = room_data.get("timeline") if isinstance(room_data, dict) else None
            events = timeline.get("events") if isinstance(timeline, dict) else None
            if not isinstance(events, list):
                continue
            for ev in events:
                if not isinstance(ev, dict) or ev.get("type") != "m.room.message":
                    continue
                event_id = str(ev.get("event_id") or "").strip()
                if not event_id or event_id in self._seen_events:
                    continue
                sender = str(ev.get("sender") or "").strip()
                if self._bot_user_id and sender == self._bot_user_id:
                    continue
                if self._allowed_senders and sender not in self._allowed_senders:
                    continue
                content = ev.get("content")
                if not isinstance(content, dict) or content.get("msgtype") != "m.text":
                    continue
                text = str(content.get("body") or "").strip()
                if not text:
                    continue
                self._seen_events.add(event_id)
                if len(self._seen_events) > 2000:
                    self._seen_events = set(list(self._seen_events)[-1000:])
                res = self._on_message("matrix", rid, event_id, sender or "matrix_user", text, self._auto_reply)
                if asyncio.iscoroutine(res):
                    await res
                processed += 1
        return processed

    async def run_forever(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
            await asyncio.sleep(self._poll_interval_s)


class ChannelIngressSupervisor:
    """Supervises zero-daemon in-process async channel pollers inside Gateway."""

    def __init__(self) -> None:
        self._pollers: dict[str, Any] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def register_poller(self, name: str, poller: Any) -> None:
        self._pollers[name] = poller

    def start(self) -> list[str]:
        started: list[str] = []
        for name, poller in self._pollers.items():
            existing = self._tasks.get(name)
            if existing is not None and not existing.done():
                continue
            self._tasks[name] = asyncio.create_task(poller.run_forever(), name=f"jaeger-channel-{name}")
            started.append(name)
        return started

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except asyncio.CancelledError:  # health: allow JH001 -- best-effort channel poller fallback; skip unavailable or malformed Matrix event
                pass

    def status(self) -> dict[str, Any]:
        return {
            "pollers": {
                name: {"running": bool(self._tasks.get(name) and not self._tasks[name].done())}
                for name in sorted(self._pollers.keys())
            }
        }

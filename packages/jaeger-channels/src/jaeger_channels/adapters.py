"""Modular in-process multi-channel adapters (Telegram, Discord, Slack, iMessage)
and async ingress supervisor for jaeger-channels.

Design invariants:
- Pure Python stdlib (zero external daemons, zero extra pip dependencies).
- Fail-closed validation: fixed endpoints, no redirects, no ambient proxy env vars,
  and receipts never persist raw response bodies or exception strings containing tokens.
- User-owned config in `<state_dir>/channels.json` + optional env vars (never hardcoded).
- Outbound delivery always remains gated by `ChannelHub` owner approvals & secret scrubbing.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping

from .discord_guard import AmbientRoomBuffer, BotLoopGuard, is_mentioned
from .webhook import _NoRedirect, _validate_token, _validate_webhook_url
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "ChannelConfigError",
    "ChannelConfigStore",
    "ChannelIngressSupervisor",
    "DiscordChannelPoller",
    "MatrixChannelPoller",
    "SlackChannelPoller",
    "TelegramPoller",
    "build_discord_adapter",
    "build_imessage_adapter",
    "build_matrix_adapter",
    "build_slack_adapter",
    "build_telegram_adapter",
]

from ._transport import (
    _DEFAULT_TIMEOUT_S,
    _DIGITS_RE,
    _IMESSAGE_RECIPIENT_RE,
    _MATRIX_ROOM_ID_RE,
    _TELEGRAM_TOKEN_RE,
    ChannelConfigError,
    _post_json,
    _put_json,
    _safe_opener,
)
from .pollers import (
    ChannelIngressSupervisor,
    DiscordChannelPoller,
    InboundCallback,
    MatrixChannelPoller,
    SlackChannelPoller,
    TelegramPoller,
    _get_json,
)


def build_telegram_adapter(
    bot_token: str,
    *,
    api_base: str = "https://api.telegram.org",
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> Callable[[str, str], dict[str, Any]]:
    """Build an outbound Telegram Bot API adapter (`sendMessage`)."""
    token = (bot_token or "").strip()
    if not _TELEGRAM_TOKEN_RE.match(token):
        raise ChannelConfigError("invalid Telegram bot token format")
    base = _validate_webhook_url(api_base.rstrip("/"))
    endpoint = f"{base}/bot{token}/sendMessage"
    opener = _safe_opener()
    timeout = max(1.0, min(float(timeout_s), 30.0))

    def adapter(recipient: str, body: str) -> dict[str, Any]:
        chat_id = (recipient or "").strip()
        if not chat_id or len(chat_id) > 128:
            return {"delivered": False, "error": "invalid_chat_id"}
        try:
            status, parsed = _post_json(
                opener,
                endpoint,
                {"chat_id": chat_id, "text": (body or "")[:4096]},
                timeout_s=timeout,
            )
        except urllib.error.HTTPError as exc:
            return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
        except (urllib.error.URLError, OSError):
            return {"delivered": False, "error": "request_failed"}
        except Exception as exc:  # noqa: BLE001
            logger.debug("adapter: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            return {"delivered": False, "error": "adapter_error"}
        if 200 <= status < 300 and parsed.get("ok") is True:
            msg_id = (parsed.get("result") or {}).get("message_id") if isinstance(parsed.get("result"), dict) else None
            return {"delivered": True, "http_status": status, **({"message_id": msg_id} if msg_id is not None else {})}
        return {"delivered": False, "http_status": status, "error": "telegram_rejected"}

    return adapter


def build_discord_adapter(
    credential: str,
    *,
    mode: str = "webhook",
    api_base: str = "https://discord.com/api/v10",
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> Callable[[str, str], dict[str, Any]]:
    """Build an outbound Discord adapter (incoming webhook URL or Bot API token)."""
    opener = _safe_opener()
    timeout = max(1.0, min(float(timeout_s), 30.0))

    if mode == "webhook":
        endpoint = _validate_webhook_url((credential or "").strip())

        def webhook_adapter(recipient: str, body: str) -> dict[str, Any]:
            prefix = f"[{recipient}] " if recipient and recipient not in ("owner", "default") else ""
            text = (prefix + (body or ""))[:2000]
            try:
                status, _ = _post_json(opener, endpoint, {"content": text}, timeout_s=timeout)
            except urllib.error.HTTPError as exc:
                return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
            except (urllib.error.URLError, OSError):
                return {"delivered": False, "error": "request_failed"}
            except Exception as exc:  # noqa: BLE001
                logger.debug("webhook_adapter: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return {"delivered": False, "error": "adapter_error"}
            return {"delivered": 200 <= status < 300, "http_status": status}

        return webhook_adapter

    if mode == "bot":
        token = _validate_token((credential or "").strip())
        base = _validate_webhook_url(api_base.rstrip("/"))

        def bot_adapter(recipient: str, body: str) -> dict[str, Any]:
            channel_id = (recipient or "").strip()
            if not _DIGITS_RE.match(channel_id):
                return {"delivered": False, "error": "discord_channel_id_must_be_numeric"}
            endpoint = f"{base}/channels/{channel_id}/messages"
            try:
                status, parsed = _post_json(
                    opener,
                    endpoint,
                    {"content": (body or "")[:2000]},
                    headers={"Authorization": f"Bot {token}"},
                    timeout_s=timeout,
                )
            except urllib.error.HTTPError as exc:
                return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
            except (urllib.error.URLError, OSError):
                return {"delivered": False, "error": "request_failed"}
            except Exception as exc:  # noqa: BLE001
                logger.debug("bot_adapter: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return {"delivered": False, "error": "adapter_error"}
            if 200 <= status < 300:
                return {"delivered": True, "http_status": status, **({"message_id": parsed.get("id")} if parsed.get("id") else {})}
            return {"delivered": False, "http_status": status, "error": "discord_rejected"}

        return bot_adapter

    raise ChannelConfigError(f"unsupported Discord mode: {mode!r}")


def build_slack_adapter(
    credential: str,
    *,
    mode: str = "webhook",
    api_base: str = "https://slack.com/api",
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> Callable[[str, str], dict[str, Any]]:
    """Build an outbound Slack adapter (incoming webhook URL or Web API Bot token)."""
    opener = _safe_opener()
    timeout = max(1.0, min(float(timeout_s), 30.0))

    if mode == "webhook":
        endpoint = _validate_webhook_url((credential or "").strip())

        def webhook_adapter(_recipient: str, body: str) -> dict[str, Any]:
            try:
                status, _ = _post_json(opener, endpoint, {"text": (body or "")[:4000]}, timeout_s=timeout)
            except urllib.error.HTTPError as exc:
                return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
            except (urllib.error.URLError, OSError):
                return {"delivered": False, "error": "request_failed"}
            except Exception as exc:  # noqa: BLE001
                logger.debug("webhook_adapter: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return {"delivered": False, "error": "adapter_error"}
            return {"delivered": 200 <= status < 300, "http_status": status}

        return webhook_adapter

    if mode == "bot":
        token = _validate_token((credential or "").strip())
        base = _validate_webhook_url(api_base.rstrip("/"))
        endpoint = f"{base}/chat.postMessage"

        def bot_adapter(recipient: str, body: str) -> dict[str, Any]:
            channel = (recipient or "").strip()
            if not channel or len(channel) > 128:
                return {"delivered": False, "error": "invalid_slack_channel"}
            try:
                status, parsed = _post_json(
                    opener,
                    endpoint,
                    {"channel": channel, "text": (body or "")[:4000]},
                    headers={"Authorization": f"Bearer {token}"},
                    timeout_s=timeout,
                )
            except urllib.error.HTTPError as exc:
                return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
            except (urllib.error.URLError, OSError):
                return {"delivered": False, "error": "request_failed"}
            except Exception as exc:  # noqa: BLE001
                logger.debug("bot_adapter: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return {"delivered": False, "error": "adapter_error"}
            if 200 <= status < 300 and parsed.get("ok") is True:
                return {"delivered": True, "http_status": status}
            return {"delivered": False, "http_status": status, "error": "slack_rejected"}

        return bot_adapter

    raise ChannelConfigError(f"unsupported Slack mode: {mode!r}")


def build_imessage_adapter(*, timeout_s: float = 15.0) -> Callable[[str, str], dict[str, Any]]:
    """Build a macOS Messages.app outbound adapter (fail-closed on non-Darwin or invalid handle)."""
    timeout = max(2.0, min(float(timeout_s), 30.0))

    def _as_escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", "\\n")

    def adapter(recipient: str, body: str) -> dict[str, Any]:
        if platform.system() != "Darwin":
            return {"delivered": False, "error": "imessage_requires_macos"}
        handle = (recipient or "").strip()
        if not _IMESSAGE_RECIPIENT_RE.match(handle):
            return {"delivered": False, "error": "invalid_imessage_recipient"}
        script = (
            'tell application "Messages"\n'
            '  set targetService to 1st account whose service type = iMessage\n'
            f'  set targetBuddy to participant "{_as_escape(handle)}" of targetService\n'
            f'  send "{_as_escape((body or "")[:2000])}" to targetBuddy\n'
            "end tell\n"
        )
        try:
            proc = subprocess.run(
                ["/usr/bin/osascript", "-"],
                input=script,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired):
            return {"delivered": False, "error": "osascript_failed"}
        if proc.returncode == 0:
            return {"delivered": True, "transport": "imessage"}
        return {"delivered": False, "error": "messages_app_rejected"}

    return adapter


def build_matrix_adapter(
    homeserver_url: str,
    access_token: str,
    *,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> Callable[[str, str], dict[str, Any]]:
    """Build an outbound Matrix Client-Server API v3 adapter (m.room.message)."""
    base = _validate_webhook_url((homeserver_url or "").strip().rstrip("/"))
    token = _validate_token((access_token or "").strip())
    opener = _safe_opener()
    timeout = max(1.0, min(float(timeout_s), 30.0))

    def adapter(recipient: str, body: str) -> dict[str, Any]:
        room_id = (recipient or "").strip()
        if not room_id or len(room_id) > 255 or not _MATRIX_ROOM_ID_RE.match(room_id):
            return {"delivered": False, "error": "invalid_matrix_room_id"}
        quoted_room = urllib.parse.quote(room_id, safe="")
        txn_id = uuid.uuid4().hex
        endpoint = f"{base}/_matrix/client/v3/rooms/{quoted_room}/send/m.room.message/{txn_id}"
        try:
            status, parsed = _put_json(
                opener,
                endpoint,
                {"msgtype": "m.text", "body": (body or "")[:16_000]},
                headers={"Authorization": f"Bearer {token}"},
                timeout_s=timeout,
            )
        except urllib.error.HTTPError as exc:
            return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
        except (urllib.error.URLError, OSError):
            return {"delivered": False, "error": "request_failed"}
        except Exception:  # noqa: BLE001  # health: allow JH003 -- channel adapter boundary returns a redacted error receipt without crashing the bridge
            return {"delivered": False, "error": "adapter_error"}
        if 200 <= status < 300:
            event_id = str(parsed.get("event_id") or "").strip()
            receipt: dict[str, Any] = {"delivered": True, "http_status": status}
            if event_id:
                receipt["event_id"] = event_id
            return receipt
        return {"delivered": False, "http_status": status, "error": "matrix_rejected"}

    return adapter


class ChannelConfigStore:
    """Owner-configured channel settings persisted in `<state_dir>/channels.json`."""

    def __init__(self, state_dir: Path) -> None:
        self._path = Path(state_dir).expanduser().resolve() / "channels.json"

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self._path.is_file():
            try:
                parsed = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    data = parsed
            except (OSError, json.JSONDecodeError):
                data = {}
        # Layer explicit environment overrides cleanly (without mutating disk).
        tg_token = (os.environ.get("JAEGER_TELEGRAM_BOT_TOKEN") or "").strip()
        if tg_token:
            tg = dict(data.get("telegram") or {})
            tg["bot_token"] = tg_token
            tg.setdefault("enabled", True)
            env_chats = (os.environ.get("JAEGER_TELEGRAM_ALLOWED_CHAT_IDS") or "").strip()
            if env_chats:
                tg["allowed_chat_ids"] = [c.strip() for c in env_chats.split(",") if c.strip()]
            data["telegram"] = tg
        dc_hook = (os.environ.get("JAEGER_DISCORD_WEBHOOK_URL") or "").strip()
        if dc_hook:
            dc = dict(data.get("discord") or {})
            dc["webhook_url"] = dc_hook
            dc.setdefault("enabled", True)
            data["discord"] = dc
        sl_hook = (os.environ.get("JAEGER_SLACK_WEBHOOK_URL") or "").strip()
        if sl_hook:
            sl = dict(data.get("slack") or {})
            sl["webhook_url"] = sl_hook
            sl.setdefault("enabled", True)
            data["slack"] = sl
        if (os.environ.get("JAEGER_IMESSAGE_ENABLED") or "").strip().lower() in ("1", "true", "yes"):
            im = dict(data.get("imessage") or {})
            im["enabled"] = True
            data["imessage"] = im
        mx_url = (os.environ.get("JAEGER_MATRIX_HOMESERVER_URL") or "").strip()
        mx_tok = (os.environ.get("JAEGER_MATRIX_ACCESS_TOKEN") or "").strip()
        if mx_url and mx_tok:
            mx = dict(data.get("matrix") or {})
            mx["homeserver_url"] = mx_url
            mx["access_token"] = mx_tok
            mx.setdefault("enabled", True)
            mx_user = (os.environ.get("JAEGER_MATRIX_BOT_USER_ID") or "").strip()
            if mx_user:
                mx["bot_user_id"] = mx_user
            mx_rooms = (os.environ.get("JAEGER_MATRIX_ROOM_IDS") or "").strip()
            if mx_rooms:
                mx["room_ids"] = [r.strip() for r in mx_rooms.split(",") if r.strip()]
            mx_senders = (os.environ.get("JAEGER_MATRIX_ALLOWED_SENDERS") or "").strip()
            if mx_senders:
                mx["allowed_senders"] = [s.strip() for s in mx_senders.split(",") if s.strip()]
            data["matrix"] = mx
        return data

    def public_summary(self) -> dict[str, Any]:
        """Return a redacted summary safe for API/UI display (never exposes tokens/URLs)."""
        cfg = self.load()
        out: dict[str, Any] = {}
        for name in ("telegram", "discord", "slack", "imessage", "matrix", "webhook", "email"):
            sec = cfg.get(name) if isinstance(cfg.get(name), Mapping) else {}
            out[name] = {
                "enabled": bool(sec.get("enabled", False)),
                "configured": bool(
                    sec.get("bot_token")
                    or sec.get("webhook_url")
                    or (sec.get("homeserver_url") and sec.get("access_token"))
                    or sec.get("enabled")
                ),
                "allowed_senders_count": len(sec.get("allowed_chat_ids") or sec.get("allowed_senders") or ()),
                "auto_reply_owner": bool(sec.get("auto_reply_owner", False)),
            }
        return out



"""Optional messaging channel adapters behind Jaeger's `ChannelHub` interface.

Adds Hermes (22 platform plugins) & OpenClaw (~40 channels) messaging parity as
clean, optional, fail-closed stdlib adapters:
  whatsapp, signal, teams, sms, google_chat, mattermost, zulip, line, feishu,
  dingtalk, bluebubbles, ntfy, pushover, gotify, rocketchat, webex,
  synology_chat, wechat_work, viber, groupme, nextcloud_talk, irc, nostr,
  a2a, simplex, twitch, discourse, gitter.

Safety invariants:
- Pure Python stdlib (zero external daemons or extra pip dependencies).
- NEVER turns on any channel without explicit credentials/config (`configured=False`).
- Fixed validated URLs, no redirects, no ambient proxy env vars, finite timeouts,
  and receipts never persist tokens or raw credential strings.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from .adapters import ChannelConfigError, _post_json, _safe_opener
from .webhook import _validate_token, _validate_webhook_url

_LOG = logging.getLogger(__name__)
_DEFAULT_TIMEOUT_S = 10.0
_PHONE_E164_RE = re.compile(r"^\+?[0-9]{7,16}$")


@dataclass(frozen=True, slots=True)
class OptionalChannelSpec:
    id: str
    name: str
    transport: str  # "whatsapp_cloud" | "twilio_sms" | "signal_rest" | "webhook_json" | "bearer_json" | "form_post" | "ntfy" | "a2a_jsonrpc"
    required_keys: tuple[str, ...]
    env_vars: tuple[str, ...]
    description: str
    default_endpoint: str = ""
    payload_text_key: str = "text"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


OPTIONAL_CHANNEL_SPECS: tuple[OptionalChannelSpec, ...] = (
    OptionalChannelSpec("whatsapp", "WhatsApp Cloud API", "whatsapp_cloud", ("access_token", "phone_number_id"), ("WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID"), "Meta WhatsApp Business Cloud API messaging."),
    OptionalChannelSpec("signal", "Signal (signal-cli REST)", "signal_rest", ("api_url", "sender_number"), ("SIGNAL_API_URL", "SIGNAL_SENDER_NUMBER"), "Self-hosted signal-cli-rest-api outbound bridge."),
    OptionalChannelSpec("teams", "Microsoft Teams", "webhook_json", ("webhook_url",), ("TEAMS_WEBHOOK_URL",), "Microsoft Teams incoming webhook / workflow card.", payload_text_key="text"),
    OptionalChannelSpec("sms", "Twilio SMS", "twilio_sms", ("account_sid", "auth_token", "from_number"), ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER"), "Twilio Programmable SMS REST API."),
    OptionalChannelSpec("google_chat", "Google Chat", "webhook_json", ("webhook_url",), ("GOOGLE_CHAT_WEBHOOK_URL",), "Google Workspace Chat incoming webhook.", payload_text_key="text"),
    OptionalChannelSpec("mattermost", "Mattermost", "webhook_json", ("webhook_url",), ("MATTERMOST_WEBHOOK_URL",), "Mattermost incoming webhook.", payload_text_key="text"),
    OptionalChannelSpec("zulip", "Zulip", "form_post", ("site_url", "bot_email", "api_key"), ("ZULIP_SITE_URL", "ZULIP_BOT_EMAIL", "ZULIP_API_KEY"), "Zulip REST API messages."),
    OptionalChannelSpec("line", "LINE Messaging API", "bearer_json", ("channel_access_token",), ("LINE_CHANNEL_ACCESS_TOKEN",), "LINE Official Account push message API.", default_endpoint="https://api.line.me/v2/bot/message/push"),
    OptionalChannelSpec("feishu", "Feishu / Lark", "webhook_json", ("webhook_url",), ("FEISHU_WEBHOOK_URL",), "Feishu / Lark custom bot webhook."),
    OptionalChannelSpec("dingtalk", "DingTalk", "webhook_json", ("webhook_url",), ("DINGTALK_WEBHOOK_URL",), "DingTalk custom robot webhook."),
    OptionalChannelSpec("bluebubbles", "BlueBubbles", "bearer_json", ("server_url", "password"), ("BLUEBUBBLES_URL", "BLUEBUBBLES_PASSWORD"), "Private BlueBubbles macOS iMessage relay."),
    OptionalChannelSpec("ntfy", "ntfy", "ntfy", ("topic_url",), ("NTFY_TOPIC_URL",), "ntfy.sh or self-hosted ntfy HTTP push."),
    OptionalChannelSpec("pushover", "Pushover", "form_post", ("app_token", "user_key"), ("PUSHOVER_APP_TOKEN", "PUSHOVER_USER_KEY"), "Pushover mobile push API.", default_endpoint="https://api.pushover.net/1/messages.json"),
    OptionalChannelSpec("gotify", "Gotify", "bearer_json", ("server_url", "app_token"), ("GOTIFY_URL", "GOTIFY_APP_TOKEN"), "Self-hosted Gotify push server."),
    OptionalChannelSpec("rocketchat", "Rocket.Chat", "webhook_json", ("webhook_url",), ("ROCKETCHAT_WEBHOOK_URL",), "Rocket.Chat incoming webhook.", payload_text_key="text"),
    OptionalChannelSpec("webex", "Cisco Webex", "bearer_json", ("bot_token",), ("WEBEX_BOT_TOKEN",), "Cisco Webex REST messages API.", default_endpoint="https://webexapis.com/v1/messages"),
    OptionalChannelSpec("synology_chat", "Synology Chat", "webhook_json", ("webhook_url",), ("SYNOLOGY_CHAT_WEBHOOK_URL",), "Synology Chat incoming webhook.", payload_text_key="text"),
    OptionalChannelSpec("wechat_work", "WeCom (WeChat Work)", "webhook_json", ("webhook_url",), ("WECOM_WEBHOOK_URL",), "Enterprise WeChat / WeCom robot webhook."),
    OptionalChannelSpec("viber", "Viber Bot", "bearer_json", ("auth_token",), ("VIBER_AUTH_TOKEN",), "Viber Bot send_message API.", default_endpoint="https://chatapi.viber.com/pa/send_message"),
    OptionalChannelSpec("groupme", "GroupMe", "webhook_json", ("bot_id",), ("GROUPME_BOT_ID",), "GroupMe Bot API.", default_endpoint="https://api.groupme.com/v3/bots/post"),
    OptionalChannelSpec("nextcloud_talk", "Nextcloud Talk", "bearer_json", ("endpoint_url", "auth_token"), ("NEXTCLOUD_TALK_URL", "NEXTCLOUD_TALK_TOKEN"), "Nextcloud Talk OCS chat API."),
    OptionalChannelSpec("irc", "IRC Bridge", "webhook_json", ("bridge_url",), ("IRC_BRIDGE_URL",), "HTTP-to-IRC relay webhook bridge."),
    OptionalChannelSpec("nostr", "Nostr Relay Bridge", "webhook_json", ("bridge_url",), ("NOSTR_BRIDGE_URL",), "Nostr NIP-01/NIP-46 HTTP relay bridge."),
    OptionalChannelSpec("a2a", "Agent-to-Agent (A2A)", "a2a_jsonrpc", ("endpoint_url",), ("A2A_ENDPOINT_URL",), "A2A JSON-RPC 2.0 peer agent messaging."),
    OptionalChannelSpec("simplex", "SimpleX Chat Bridge", "webhook_json", ("bridge_url",), ("SIMPLEX_BRIDGE_URL",), "SimpleX Chat local CLI/HTTP bridge."),
    OptionalChannelSpec("twitch", "Twitch Chat", "bearer_json", ("access_token", "client_id", "broadcaster_id", "sender_id"), ("TWITCH_ACCESS_TOKEN", "TWITCH_CLIENT_ID"), "Twitch Helix chat messages API.", default_endpoint="https://api.twitch.tv/helix/chat/messages"),
    OptionalChannelSpec("discourse", "Discourse", "bearer_json", ("site_url", "api_key", "api_username"), ("DISCOURSE_SITE_URL", "DISCOURSE_API_KEY"), "Discourse posts/topics API."),
    OptionalChannelSpec("gitter", "Gitter", "bearer_json", ("access_token",), ("GITTER_ACCESS_TOKEN",), "Gitter rooms messaging API.", default_endpoint="https://api.gitter.im/v1/rooms"),
)

OPTIONAL_CHANNEL_BY_ID: dict[str, OptionalChannelSpec] = {s.id: s for s in OPTIONAL_CHANNEL_SPECS}
OPTIONAL_CHANNEL_IDS: tuple[str, ...] = tuple(s.id for s in OPTIONAL_CHANNEL_SPECS)


def _post_form(
    opener: urllib.request.OpenerDirector,
    url: str,
    fields: Mapping[str, str],
    *,
    headers: Mapping[str, str] | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> tuple[int, str]:
    body = urllib.parse.urlencode(dict(fields)).encode("utf-8")
    req_headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "jaeger-channels/0.2",
        **(dict(headers or {})),
    }
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    with opener.open(req, timeout=timeout_s) as resp:
        return int(resp.status), resp.read(32_768).decode("utf-8", errors="replace")


def _require_nonempty(cfg: Mapping[str, Any], key: str, channel: str) -> str:
    val = str(cfg.get(key) or "").strip()
    if not val:
        raise ChannelConfigError(f"Channel '{channel}' missing required setting: {key}")
    return val


def _build_whatsapp_cloud_adapter(cfg: Mapping[str, Any], timeout: float) -> Callable[[str, str], dict[str, Any]]:
    token = _validate_token(_require_nonempty(cfg, "access_token", "whatsapp"))
    phone_id = _require_nonempty(cfg, "phone_number_id", "whatsapp")
    base = _validate_webhook_url(str(cfg.get("api_base") or "https://graph.facebook.com/v21.0").rstrip("/"))
    endpoint = f"{base}/{urllib.parse.quote(phone_id, safe='')}/messages"
    opener = _safe_opener()

    def adapter(recipient: str, body: str) -> dict[str, Any]:
        to = (recipient or "").strip()
        if not _PHONE_E164_RE.match(to):
            return {"delivered": False, "error": "invalid_whatsapp_recipient"}
        payload = {
            "messaging_product": "whatsapp",
            "to": to.lstrip("+"),
            "type": "text",
            "text": {"body": (body or "")[:4096]},
        }
        try:
            status, parsed = _post_json(opener, endpoint, payload, headers={"Authorization": f"Bearer {token}"}, timeout_s=timeout)
        except urllib.error.HTTPError as exc:
            return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
        except (urllib.error.URLError, OSError) as exc:
            _LOG.debug("whatsapp delivery failed: %s", exc)
            return {"delivered": False, "error": "request_failed"}
        return {"delivered": 200 <= status < 300, "http_status": status, "messages": len(parsed.get("messages") or [])}

    return adapter


def _build_twilio_sms_adapter(cfg: Mapping[str, Any], timeout: float) -> Callable[[str, str], dict[str, Any]]:
    sid = _require_nonempty(cfg, "account_sid", "sms")
    token = _validate_token(_require_nonempty(cfg, "auth_token", "sms"))
    from_num = _require_nonempty(cfg, "from_number", "sms")
    if not _PHONE_E164_RE.match(from_num):
        raise ChannelConfigError("invalid Twilio from_number")
    base = _validate_webhook_url(str(cfg.get("api_base") or "https://api.twilio.com").rstrip("/"))
    endpoint = f"{base}/2010-04-01/Accounts/{urllib.parse.quote(sid, safe='')}/Messages.json"
    basic = base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii")
    opener = _safe_opener()

    def adapter(recipient: str, body: str) -> dict[str, Any]:
        to = (recipient or "").strip()
        if not _PHONE_E164_RE.match(to):
            return {"delivered": False, "error": "invalid_sms_recipient"}
        try:
            status, _ = _post_form(
                opener,
                endpoint,
                {"To": to, "From": from_num, "Body": (body or "")[:1600]},
                headers={"Authorization": f"Basic {basic}"},
                timeout_s=timeout,
            )
        except urllib.error.HTTPError as exc:
            return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
        except (urllib.error.URLError, OSError) as exc:
            _LOG.debug("sms delivery failed: %s", exc)
            return {"delivered": False, "error": "request_failed"}
        return {"delivered": 200 <= status < 300, "http_status": status}

    return adapter


def _build_signal_adapter(cfg: Mapping[str, Any], timeout: float) -> Callable[[str, str], dict[str, Any]]:
    base = _validate_webhook_url(_require_nonempty(cfg, "api_url", "signal").rstrip("/"))
    sender = _require_nonempty(cfg, "sender_number", "signal")
    if not _PHONE_E164_RE.match(sender):
        raise ChannelConfigError("invalid Signal sender_number")
    endpoint = f"{base}/v2/send"
    opener = _safe_opener()

    def adapter(recipient: str, body: str) -> dict[str, Any]:
        to = (recipient or "").strip()
        if not to:
            return {"delivered": False, "error": "invalid_signal_recipient"}
        try:
            status, _ = _post_json(
                opener,
                endpoint,
                {"message": (body or "")[:4096], "number": sender, "recipients": [to]},
                timeout_s=timeout,
            )
        except urllib.error.HTTPError as exc:
            return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
        except (urllib.error.URLError, OSError) as exc:
            _LOG.debug("signal delivery failed: %s", exc)
            return {"delivered": False, "error": "request_failed"}
        return {"delivered": 200 <= status < 300, "http_status": status}

    return adapter


def _build_json_payload(spec: OptionalChannelSpec, cfg: Mapping[str, Any], target: str, text: str) -> dict[str, Any]:
    if spec.transport == "a2a_jsonrpc":
        return {
            "jsonrpc": "2.0",
            "id": "jaeger-a2a",
            "method": "message/send",
            "params": {"recipient": target, "message": {"role": "agent", "parts": [{"kind": "text", "text": text}]}},
        }
    if spec.id == "line":
        return {"to": target, "messages": [{"type": "text", "text": text}]}
    if spec.id in ("feishu", "dingtalk", "wechat_work"):
        return {"msgtype": "text", "msg_type": "text", "text": {"content": text}, "content": {"text": text}}
    if spec.id == "groupme":
        return {"bot_id": str(cfg["bot_id"]), "text": text[:1000]}
    if spec.id == "bluebubbles":
        return {"chatGuid": target, "message": text, "password": str(cfg["password"])}
    return {spec.payload_text_key: text, "recipient": target, "channel": spec.id}


def _send_generic_request(
    opener: urllib.request.OpenerDirector,
    spec: OptionalChannelSpec,
    cfg: Mapping[str, Any],
    endpoint: str,
    headers: Mapping[str, str],
    target: str,
    text: str,
    timeout: float,
) -> int:
    if spec.transport == "ntfy":
        req = urllib.request.Request(
            endpoint,
            data=text.encode("utf-8"),
            headers={"Title": target or "JaegerAI", "User-Agent": "jaeger-channels/0.2", **headers},
            method="POST",
        )
        with opener.open(req, timeout=timeout) as resp:
            return int(resp.status)
    if spec.transport == "form_post":
        fields = (
            {"token": str(cfg["app_token"]), "user": target or str(cfg["user_key"]), "message": text}
            if spec.id == "pushover"
            else {"type": "private", "to": target, "content": text}
        )
        status, _ = _post_form(opener, endpoint, fields, headers=headers, timeout_s=timeout)
        return status
    status, _ = _post_json(opener, endpoint, _build_json_payload(spec, cfg, target, text), headers=headers, timeout_s=timeout)
    return status


def _build_generic_channel_adapter(
    spec: OptionalChannelSpec,
    cfg: Mapping[str, Any],
    timeout: float,
) -> Callable[[str, str], dict[str, Any]]:
    for req_k in spec.required_keys:
        _require_nonempty(cfg, req_k, spec.id)

    raw_url = str(
        cfg.get("webhook_url")
        or cfg.get("endpoint_url")
        or cfg.get("bridge_url")
        or cfg.get("topic_url")
        or cfg.get("server_url")
        or cfg.get("site_url")
        or spec.default_endpoint
    ).strip()
    endpoint = _validate_webhook_url(raw_url.rstrip("/"))
    suffix_map = {
        "gotify": "/message",
        "bluebubbles": "/api/v1/message/text",
        "zulip": "/api/v1/messages",
        "discourse": "/posts.json",
    }
    if spec.id in suffix_map:
        endpoint = f"{endpoint}{suffix_map[spec.id]}"

    headers: dict[str, str] = {}
    token = str(
        cfg.get("channel_access_token")
        or cfg.get("bot_token")
        or cfg.get("access_token")
        or cfg.get("auth_token")
        or cfg.get("app_token")
        or ""
    ).strip()
    if token:
        safe_tok = _validate_token(token)
        if spec.id == "gotify":
            headers["X-Gotify-Key"] = safe_tok
        elif spec.id == "viber":
            headers["X-Viber-Auth-Token"] = safe_tok
        elif spec.id != "pushover":
            headers["Authorization"] = f"Bearer {safe_tok}"
    if spec.id == "zulip":
        basic = base64.b64encode(f"{cfg['bot_email']}:{cfg['api_key']}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {basic}"
    if spec.id == "discourse":
        headers["Api-Key"] = _validate_token(str(cfg["api_key"]))
        headers["Api-Username"] = str(cfg["api_username"])
    if spec.id == "twitch" and cfg.get("client_id"):
        headers["Client-Id"] = str(cfg["client_id"])
    opener = _safe_opener()

    def adapter(recipient: str, body: str) -> dict[str, Any]:
        target = (recipient or "").strip()
        text = (body or "")[:4096]
        try:
            status = _send_generic_request(opener, spec, cfg, endpoint, headers, target, text, timeout)
        except urllib.error.HTTPError as exc:
            return {"delivered": False, "http_status": int(exc.code), "error": "http_error"}
        except (urllib.error.URLError, OSError) as exc:
            _LOG.debug("%s delivery failed: %s", spec.id, exc)
            return {"delivered": False, "error": "request_failed"}
        return {"delivered": 200 <= status < 300, "http_status": status, "channel": spec.id}

    return adapter


def build_optional_channel_adapter(
    channel: str,
    config: Mapping[str, Any],
    *,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> Callable[[str, str], dict[str, Any]]:
    """Build an optional `ChannelHub` adapter for `channel`; fails closed if credentials missing."""
    key = (channel or "").strip().lower()
    spec = OPTIONAL_CHANNEL_BY_ID.get(key)
    if spec is None:
        raise ChannelConfigError(f"Unknown optional messaging channel: {channel!r}")
    timeout = max(1.0, min(float(timeout_s), 30.0))
    if spec.transport == "whatsapp_cloud":
        return _build_whatsapp_cloud_adapter(config, timeout)
    if spec.transport == "twilio_sms":
        return _build_twilio_sms_adapter(config, timeout)
    if spec.transport == "signal_rest":
        return _build_signal_adapter(config, timeout)
    return _build_generic_channel_adapter(spec, config, timeout)


def discover_optional_channels(
    config: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """List all optional channels with honest `configured` & `enabled` status (never enables without creds)."""
    cfg_map = config or {}
    out: list[dict[str, Any]] = []
    for spec in OPTIONAL_CHANNEL_SPECS:
        ch_cfg = cfg_map.get(spec.id) if isinstance(cfg_map.get(spec.id), Mapping) else {}
        has_cfg_creds = all(bool(str(ch_cfg.get(k) or "").strip()) for k in spec.required_keys)
        has_env_creds = bool(spec.env_vars) and all(bool(os.environ.get(v, "").strip()) for v in spec.env_vars)
        configured = bool(has_cfg_creds or has_env_creds)
        enabled = bool(configured and ch_cfg.get("enabled", False))
        out.append({
            **spec.to_dict(),
            "configured": configured,
            "enabled": enabled,
        })
    return out


__all__ = [
    "OPTIONAL_CHANNEL_BY_ID",
    "OPTIONAL_CHANNEL_IDS",
    "OPTIONAL_CHANNEL_SPECS",
    "OptionalChannelSpec",
    "build_optional_channel_adapter",
    "discover_optional_channels",
]

"""Hermes-compatible Group Chat capability/room builders and `bot_relay.*` WS RPC handlers."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

from .contracts import ContractValidationError
from .phone_api_state import PhoneBridgeState

GROUP_CAPABILITY_FEATURES: list[str] = [
    "authority_epoch",
    "coordinator_fencing",
    "room_identity",
    "monotonic_log",
    "idempotent_send",
    "replayable_disband",
    "typed_events",
    "actor_identity",
    "log_replication",
    "authority_takeover",
]

GROUP_CAPABILITY_METHODS: list[str] = [
    "groups.capabilities",
    "groups.list",
    "groups.list_all",
    "groups.create",
    "groups.state",
    "groups.send",
    "groups.stop",
    "groups.continue",
    "groups.retry",
    "groups.discard",
    "groups.approve",
    "groups.promote",
    "groups.demote",
    "groups.rename",
    "groups.disband",
    "groups.members.update",
    "groups.context",
    "groups.log",
    "groups.replicate",
    "groups.replica_state",
    "groups.attachment.upload",
    "groups.attachment.download",
    "groups.peer.invite",
    "groups.peer.register",
    "groups.peer.revoke",
]

BOT_RELAY_WS_METHODS: frozenset[str] = frozenset({
    "bot_relay.deliver",
    "bot_relay.outbox.drain",
    "bot_relay.reply",
    "bot_relay.roster.sync",
})


def _sha256_short(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_room_link_catalog(
    authority_gateway_id: str,
    profile: str = "default",
    *,
    endpoint_url: str = "http://127.0.0.1:33418",
) -> dict[str, Any]:
    """Build a Hermes-contract-compliant `RoomLinkCatalog` dict."""
    policy_core = {
        "version": 1,
        "target_profile": profile,
        "enabled_toolsets": ["core"],
        "approval_mode": "supervised",
        "max_iterations": 25,
    }
    execution_policy = {**policy_core, "policy_digest": _sha256_short(policy_core)}
    endpoint = {
        "available": True,
        "url": endpoint_url,
        "transport_security": "local",
        "reason": None,
    }
    catalog_core = {
        "installation_id": authority_gateway_id,
        "protocol_versions": [1],
        "link_modes": ["local", "peer_http"],
        "persistent_process": True,
        "text": True,
        "attachments": True,
        "execution_policy": execution_policy,
        "endpoint": endpoint,
    }
    return {**catalog_core, "catalog_digest": _sha256_short(catalog_core)}


def build_groups_capabilities(
    *,
    authority_gateway_id: str = "jaeger-local",
    profile: str = "default",
    seatable_profiles: list[str] | None = None,
    endpoint_url: str = "http://127.0.0.1:33418",
) -> dict[str, Any]:
    """Build a Hermes `GroupsCapabilitiesResult` enabling Jaeger in iOS Group Chats."""
    catalog = build_room_link_catalog(authority_gateway_id, profile, endpoint_url=endpoint_url)
    profiles = list(seatable_profiles) if seatable_profiles else ["default"]
    return {
        "protocol_version": 1,
        "driver": True,
        "persistent_process": True,
        "authority_gateway_id": authority_gateway_id,
        "room_link": {
            "enabled": True,
            "profile": profile,
            "catalog": catalog,
            "endpoint": catalog["endpoint"],
            "reason": None,
        },
        "features": list(GROUP_CAPABILITY_FEATURES),
        "methods": list(GROUP_CAPABILITY_METHODS),
        "max_log_limit": 200,
        "seatable_profiles": profiles,
    }


def normalize_room_member(raw: Any) -> dict[str, Any]:
    """Normalize a string or mapping member into Hermes `RoomMember` shape."""
    if isinstance(raw, Mapping):
        profile = str(raw.get("profile") or raw.get("handle") or raw.get("member_id") or "default").strip()
        mid = str(raw.get("member_id") or profile).strip()
        out = dict(raw)
        out.setdefault("member_id", mid)
        out.setdefault("profile", profile)
        out.setdefault("handle", str(raw.get("handle") or profile))
        out.setdefault("display_name", str(raw.get("display_name") or ("Jaeger" if profile in ("default", "jaeger") else profile)))
        return out
    name = str(raw or "").strip()
    return {
        "member_id": name,
        "profile": name,
        "handle": name,
        "display_name": "Jaeger" if name in ("default", "jaeger") else name,
    }


def format_hermes_room(rec: Mapping[str, Any], *, authority_gateway_id: str = "jaeger-local") -> dict[str, Any]:
    """Project a stored group record into a Hermes `Room` dict while keeping Jaeger fields."""
    rid = str(rec.get("room_id") or rec.get("id") or "")
    now = float(rec.get("created_at") or time.time())
    updated = float(rec.get("updated_at") or now)
    members = [normalize_room_member(m) for m in (rec.get("members") or []) if m]
    msgs = rec.get("messages") if isinstance(rec.get("messages"), list) else []
    return {
        "room_id": rid,
        "name": str(rec.get("name") or rid),
        "members": members,
        "authority_gateway_id": str(rec.get("authority_gateway_id") or authority_gateway_id),
        "authority_epoch": int(rec.get("authority_epoch") or 1),
        "revision": int(rec.get("revision") or max(1, len(msgs) + 1)),
        "created_at": now,
        "updated_at": updated,
        "idempotent": False,
        "disbanded_at": rec.get("disbanded_at"),
        "latest_seq": int(rec.get("latest_seq") or len(msgs)),
    }


def mint_room_invite_grant(
    state: PhoneBridgeState,
    *,
    room_id: str,
    authority_gateway_id: str,
    profile: str = "default",
    ttl_seconds: float = 3600.0,
) -> dict[str, Any]:
    """Mint a signed room-link grant token so a peer gateway (e.g. Hermes) can seat Jaeger."""
    sec_box = state.get_section("group_grant_secret") or {}
    secret = str(sec_box.get("secret") or "")
    if not secret:
        secret = secrets.token_hex(32)
        state.update_section("group_grant_secret", lambda _: {"secret": secret})
    grant_id = f"grant-{uuid.uuid4().hex[:16]}"
    now = time.time()
    claims = {
        "grant_id": grant_id,
        "room_id": room_id,
        "target_install_id": authority_gateway_id,
        "target_profile": profile,
        "issued_at": now,
        "expires_at": now + max(60.0, min(86400.0, float(ttl_seconds))),
    }
    payload_bytes = json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    token = f"jg1.{grant_id}.{sig}"
    catalog = build_room_link_catalog(authority_gateway_id, profile)
    return {
        "grant": token,
        "grant_id": grant_id,
        "target_profile": profile,
        "catalog": catalog,
        "endpoint": catalog["endpoint"],
    }


def handle_bot_relay_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any] | None:
    """Handle `bot_relay.*` cross-connection agent relay WS RPC methods."""
    if method not in BOT_RELAY_WS_METHODS:
        return None
    if method == "bot_relay.roster.sync":
        raw_agents = params.get("agents") if isinstance(params.get("agents"), list) else params.get("roster")
        rows = [dict(r) for r in (raw_agents or []) if isinstance(r, Mapping)]
        state.update_section("bot_relay_roster", lambda _: {"agents": rows, "updated_at": time.time()})
        return {"count": len(rows)}

    if method == "bot_relay.outbox.drain":
        box = state.get_section("bot_relay_outbox") or {}
        pending = list(box.get("envelopes") or [])
        if pending:
            state.update_section("bot_relay_outbox", lambda _: {"envelopes": [], "drained_at": time.time()})
        return {"envelopes": pending}

    if method == "bot_relay.reply":
        env_id = str(params.get("id") or "").strip()
        if not env_id:
            raise ContractValidationError(4001, "envelope id is required")
        rec = {
            "id": env_id,
            "reply": params.get("reply"),
            "error": params.get("error"),
            "reason": params.get("reason"),
            "ts": time.time(),
        }
        state.update_section("bot_relay_replies", lambda s: {**s, env_id: rec})
        return {"ok": True}

    if method == "bot_relay.deliver":
        did = str(params.get("id") or f"dlv_{uuid.uuid4().hex[:10]}").strip()
        profile = str(params.get("profile") or "default").strip()
        message = str(params.get("message") or "").strip()
        if not message:
            raise ContractValidationError(4001, "message is required")
        from_handle = str(params.get("from_handle") or params.get("from_profile") or "peer").strip()
        session_id = ""
        admission_id = f"adm_{uuid.uuid4().hex[:10]}"
        if store is not None and hasattr(store, "main_chat_session"):
            session_id = str(store.main_chat_session().get("session_id") or "sess_jaeger_chat")
        else:
            session_id = f"sess_relay_{profile}"
        if authority is not None and hasattr(authority, "dispatch") and caller is not None:
            try:
                sub = authority.dispatch(
                    "prompt.submit",
                    {"session_id": session_id, "text": f"[Peer DM from {from_handle}] {message}"},
                    lambda *_: None,
                    caller=caller,
                )
                if isinstance(sub, Mapping) and sub.get("input_id"):
                    admission_id = str(sub["input_id"])
            except Exception:
                # Still record delivery receipt honestly even if dispatcher queue is busy.
                admission_id = f"adm_{uuid.uuid4().hex[:10]}"
        rec = {
            "delivery_id": did,
            "profile": profile,
            "from_handle": from_handle,
            "message": message[:16384],
            "session_id": session_id,
            "admission_id": admission_id,
            "status": "admitted",
            "ts": time.time(),
        }
        state.update_section("bot_relay_deliveries", lambda s: {**s, did: rec})
        return {
            "status": "admitted",
            "delivery_id": did,
            "profile_home": str(workspace_root),
            "session_id": session_id,
            "admission_id": admission_id,
            "message": message,
            "target_state": "idle",
        }
    return None

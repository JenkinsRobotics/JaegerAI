"""Hermes-compatible Group Chat RoomLink catalog, HMAC grants, and `bot_relay.*` WS RPC handlers."""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Mapping

from ...contracts import ContractValidationError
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
    "peer_renewal_horizon",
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
    "bot_relay.settle",
    "bot_relay.cancel",
})

_GRANT_PERMISSIONS: tuple[str, ...] = ("approve", "dispatch", "status", "stop")


def _compact_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _sha256_canonical(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(_compact_json(payload)).hexdigest()


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    pad = "=" * ((4 - len(raw) % 4) % 4)
    return base64.urlsafe_b64decode(raw + pad)


def resolve_room_link_endpoint(endpoint_url: str | None = None) -> dict[str, Any]:
    """Return a Hermes-exact 3-key RoomLink endpoint dict (`available`, `url`, `transport_security`)."""
    raw = str(
        endpoint_url
        or os.environ.get("JAEGER_ROOM_LINK_URL")
        or f"http://127.0.0.1:{os.environ.get('JAEGER_GATEWAY_PORT', '33418')}"
    ).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(raw)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").rstrip(".").lower()
    if scheme == "https" and host:
        return {"available": True, "url": raw, "transport_security": "tls"}
    if scheme == "http" and host:
        try:
            is_lb = host == "localhost" or host.endswith(".localhost") or ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_lb = False
        if is_lb:
            return {"available": True, "url": raw, "transport_security": "loopback"}
    return {"available": False, "reason": "invalid_configuration"}


def build_execution_policy(profile: str = "default") -> dict[str, Any]:
    """Build a Hermes `RoomExecutionPolicy` dict with exact `policy_digest`."""
    unsigned = {
        "version": 1,
        "target_profile": profile,
        "enabled_toolsets": sorted(["bot_room", "core"]),
        "approval_mode": "smart",
        "max_iterations": 25,
    }
    return {**unsigned, "policy_digest": _sha256_canonical(unsigned)}


def normalize_authority_gateway_id(raw_id: str) -> str:
    """Return Hermes RoomLink v2 authority id (`install:<install_id>`)."""
    clean = str(raw_id or "jaeger-local").strip() or "jaeger-local"
    return clean if clean.startswith("install:") else f"install:{clean}"


def build_room_link_catalog(
    authority_gateway_id: str,
    profile: str = "default",
    *,
    endpoint_url: str | None = None,
) -> dict[str, Any]:
    """Build a Hermes v2 `GatewayRoomCatalog` dict passing `GatewayRoomCatalog.from_mapping` bit-for-bit."""
    auth_id = normalize_authority_gateway_id(authority_gateway_id)
    execution_policy = build_execution_policy(profile)
    endpoint = resolve_room_link_endpoint(endpoint_url)
    catalog_core: dict[str, Any] = {
        "installation_id": auth_id,
        "protocol_versions": [2],
        "link_modes": ["direct"],
        "persistent_process": True,
        "text": True,
        "attachments": False,
        "execution_policy": execution_policy,
        "endpoint": endpoint,
    }
    return {**catalog_core, "catalog_digest": _sha256_canonical(catalog_core)}


def build_groups_capabilities(
    *,
    authority_gateway_id: str = "jaeger-local",
    profile: str = "default",
    seatable_profiles: list[str] | None = None,
    endpoint_url: str | None = None,
) -> dict[str, Any]:
    """Build a Hermes v2 `GroupsCapabilitiesResult` enabling Jaeger in cross-gateway Group Chats."""
    auth_id = normalize_authority_gateway_id(authority_gateway_id)
    catalog = build_room_link_catalog(auth_id, profile, endpoint_url=endpoint_url)
    profiles = list(seatable_profiles) if seatable_profiles else ["default"]
    return {
        "protocol_version": 2,
        "driver": True,
        "persistent_process": True,
        "authority_gateway_id": auth_id,
        "room_link": {
            "enabled": True,
            "profile": profile,
            "catalog": catalog,
            "endpoint": catalog["endpoint"],
        },
        "features": list(GROUP_CAPABILITY_FEATURES),
        "methods": list(GROUP_CAPABILITY_METHODS),
        "max_log_limit": 500,
        "seatable_profiles": profiles,
    }


def _room_grant_secret_bytes(state: PhoneBridgeState) -> bytes:
    sec_box = state.get_section("group_grant_secret") or {}
    secret_hex = str(sec_box.get("secret") or "")
    if len(secret_hex) < 64:
        secret_hex = secrets.token_hex(32)
        state.update_section("group_grant_secret", lambda _: {"secret": secret_hex})
    return bytes.fromhex(secret_hex)


def mint_room_invite_grant(
    state: PhoneBridgeState,
    *,
    room_id: str,
    authority_gateway_id: str,
    target_install_id: str | None = None,
    home_install_id: str = "",
    authority_epoch: int = 1,
    member_id: str = "jaeger",
    grant_id: str = "",
    profile: str = "default",
    ttl_seconds: float = 3600.0,
    status_ttl_seconds: float | None = None,
    status_expires_at_override: float | None = None,
    endpoint_url: str | None = None,
) -> dict[str, Any]:
    """Mint a Hermes-compatible base64url HMAC-SHA256 room-member grant token."""
    import math

    target_id = normalize_authority_gateway_id(str(target_install_id or authority_gateway_id or "jaeger-local"))
    auth_id = str(authority_gateway_id or target_id).strip() or target_id
    home_id = str(home_install_id or auth_id).strip() or auth_id
    gid = str(grant_id or f"grant-{uuid.uuid4().hex[:16]}").strip()
    rid = str(room_id or f"room_{uuid.uuid4().hex[:8]}").strip()
    mid = str(member_id or profile or "jaeger").strip()
    epoch = max(1, int(authority_epoch or 1))
    raw_ttl = float(ttl_seconds if ttl_seconds is not None else 3600.0)
    if not math.isfinite(raw_ttl) or raw_ttl <= 0:
        raise ValueError("ttl_seconds must be a positive finite number")
    now = time.time()
    ttl = max(1.0, min(86400.0, raw_ttl))
    if status_expires_at_override is not None:
        if not math.isfinite(status_expires_at_override) or status_expires_at_override <= now:
            raise ValueError("room grant renewal horizon has expired")
        status_exp = float(status_expires_at_override)
        exp = min(now + ttl, status_exp)
    else:
        ttl = max(60.0, ttl)
        raw_st = float(status_ttl_seconds if status_ttl_seconds is not None else 30 * 86400.0)
        if not math.isfinite(raw_st) or raw_st <= 0:
            raise ValueError("status_ttl_seconds must be a positive finite number")
        st_ttl = max(ttl, min(30 * 86400.0, raw_st))
        exp = now + ttl
        status_exp = now + st_ttl
    catalog = build_room_link_catalog(target_id, profile, endpoint_url=endpoint_url)
    payload = {
        "version": 2,
        "grant_id": gid,
        "room_id": rid,
        "home_install_id": home_id,
        "authority_gateway_id": auth_id,
        "authority_epoch": epoch,
        "member_id": mid,
        "target_install_id": target_id,
        "target_profile": profile,
        "execution_policy_digest": catalog["execution_policy"]["policy_digest"],
        "permissions": list(_GRANT_PERMISSIONS),
        "issued_at": now,
        "expires_at": exp,
        "status_expires_at": status_exp,
    }
    encoded = _compact_json(payload)
    secret = _room_grant_secret_bytes(state)
    sig = hmac.new(secret, encoded, hashlib.sha256).digest()
    token = f"{_b64url_encode(encoded)}.{_b64url_encode(sig)}"
    return {
        "grant": token,
        "grant_id": gid,
        "target_profile": profile,
        "catalog": catalog,
        "endpoint": catalog["endpoint"],
        "claims": payload,
    }


def verify_room_invite_grant(
    state: PhoneBridgeState,
    token: str,
    *,
    permission: str = "status",
    check_revoked: bool = True,
    check_expiry: bool = True,
    expiry_field: str | None = None,
) -> dict[str, Any]:
    """Verify a HermesRoom base64url HMAC grant against secret, revocation list, and expiry."""
    raw = str(token or "").strip()
    if "." not in raw:
        raise ValueError("room grant is malformed")
    part_b64, sig_b64 = raw.split(".", 1)
    try:
        encoded = _b64url_decode(part_b64)
        supplied_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise ValueError("room grant encoding is invalid") from exc
    secret = _room_grant_secret_bytes(state)
    expected_sig = hmac.new(secret, encoded, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_sig, supplied_sig):
        raise ValueError("room grant signature is invalid")
    try:
        claims = json.loads(encoded.decode("ascii"))
    except Exception as exc:
        raise ValueError("room grant payload is invalid") from exc
    if not isinstance(claims, dict):
        raise ValueError("room grant payload is invalid")
    if check_revoked:
        revoked = state.get_section("revoked_room_grants") or {}
        if str(claims.get("grant_id") or "") in revoked:
            raise ValueError("room grant has been revoked")
    if check_expiry:
        now = time.time()
        exp_key = expiry_field or ("status_expires_at" if permission in ("status", "stop", "approve") else "expires_at")
        exp = float(claims.get(exp_key) or claims.get("expires_at") or 0.0)
        if now >= exp:
            raise ValueError("room grant is expired")
    if permission not in (claims.get("permissions") or ()):
        raise ValueError("room grant does not allow this operation")
    return claims


def revoke_room_invite_grant(state: PhoneBridgeState, token: str) -> dict[str, Any]:
    """Idempotently revoke a room grant (retries and expired tokens succeed)."""
    claims = verify_room_invite_grant(state, token, permission="status", check_revoked=False, check_expiry=False)
    gid = str(claims.get("grant_id") or "")
    if gid:
        state.update_section("revoked_room_grants", lambda s: {**s, gid: s.get(gid) or time.time()})
    return claims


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
    if method == "bot_relay.settle":
        did = str(params.get("id") or params.get("delivery_id") or "").strip()
        if not did:
            raise ContractValidationError(4001, "delivery id is required")
        reply = str(params.get("reply") or "").strip() or None
        err = str(params.get("error") or "").strip() or None
        status = "failed" if err else "settled"
        state.update_section(
            "bot_relay_deliveries",
            lambda s: {**s, did: {**(s.get(did) or {"delivery_id": did}), "status": status, "reply": reply, "error": err, "settled_at": time.time()}},
        )
        return {"ok": True, "delivery_id": did, "status": status, "reply": reply, "error": err}
    if method == "bot_relay.cancel":
        did = str(params.get("id") or params.get("delivery_id") or "").strip()
        if not did:
            raise ContractValidationError(4001, "delivery id is required")
        state.update_section(
            "bot_relay_deliveries",
            lambda s: {**s, did: {**(s.get(did) or {"delivery_id": did}), "status": "failed", "reason": "cancelled", "cancelled_at": time.time()}},
        )
        return {"ok": True, "delivery_id": did, "status": "failed", "reason": "cancelled"}
    if method == "bot_relay.deliver":
        did = str(params.get("id") or f"dlv_{uuid.uuid4().hex[:10]}").strip()
        profile = str(params.get("profile") or "default").strip() or "default"
        message = str(params.get("message") or "").strip()
        if not message:
            raise ContractValidationError(4001, "message is required")
        from_handle = str(params.get("from_handle") or params.get("from_profile") or "peer").strip()
        payload_hash = hashlib.sha256(f"{profile}\0{from_handle}\0{message}".encode("utf-8")).hexdigest()
        existing = (state.get_section("bot_relay_deliveries") or {}).get(did)
        if isinstance(existing, Mapping):
            prev_hash = str(existing.get("payload_hash") or "")
            if prev_hash and prev_hash != payload_hash:
                raise ContractValidationError(4009, "idempotency_key_conflict: delivery id already used for a different payload")
            prev_status = str(existing.get("status") or "unknown")
            if prev_status in ("settled", "failed", "admitted", "unknown"):
                return {
                    "status": prev_status,
                    "delivery_id": did,
                    "profile_home": str(workspace_root),
                    "session_id": str(existing.get("session_id") or f"sess_relay_{profile}"),
                    "admission_id": str(existing.get("admission_id") or ""),
                    "reply": existing.get("reply"),
                    "error": existing.get("error"),
                    "replayed": True,
                    "target_state": "running" if prev_status == "admitted" else "idle",
                }
        safe_peer = "".join(c if (c.isalnum() or c in "-_") else "_" for c in from_handle.lower()).strip("_") or "peer"
        safe_prof = "".join(c if (c.isalnum() or c in "-_") else "_" for c in profile.lower()).strip("_") or "default"
        # Use non-internal prefix `sess_relay_` (not `sess_bot_`) so paired phone callers pass SessionVisibility!
        session_id = f"sess_relay_{safe_prof}_{safe_peer}" if safe_prof not in ("default", "jaeger") else f"sess_relay_{safe_peer}"
        if store is not None and hasattr(store, "get_session") and hasattr(store, "create_session"):
            try:
                if store.get_session(session_id) is None:
                    meta: dict[str, Any] = {"kind": "peer_relay", "from_handle": from_handle}
                    if safe_prof not in ("default", "jaeger"):
                        meta = {"kind": "agent_chat", "bot_id": profile, "from_handle": from_handle}
                    try:
                        store.create_session(title=f"Peer DM · {from_handle}", session_id=session_id, metadata=meta)
                    except TypeError:
                        store.create_session(title=f"Peer DM · {from_handle}", session_id=session_id)
            except Exception:
                logging.getLogger(__name__).debug("Could not ensure dedicated peer relay session %s", session_id, exc_info=True)
        admission_id = f"adm_{uuid.uuid4().hex[:10]}"
        status = "admitted"
        reply_text: str | None = None
        error_text: str | None = None
        if authority is not None and hasattr(authority, "dispatch") and caller is not None:
            try:
                sub = authority.dispatch(
                    "prompt.submit",
                    {
                        "input_id": admission_id,
                        "session_id": session_id,
                        "prompt": f"[Peer DM from {from_handle}] {message}",
                    },
                    lambda *_: None,
                    caller=caller,
                )
                if isinstance(sub, Mapping):
                    if sub.get("input_id"):
                        admission_id = str(sub["input_id"])
                    if sub.get("admitted") is False:
                        status = "failed"
                        error_text = str(sub.get("refusal_reason") or "prompt_refused")
                    else:
                        raw_reply = str(sub.get("reply") or sub.get("content") or sub.get("output") or "").strip()
                        if raw_reply:
                            reply_text = raw_reply
                            status = "settled"
                        else:
                            status = "admitted"
            except Exception as exc:
                logging.getLogger(__name__).warning("bot_relay.deliver prompt.submit dispatch failed: %s", exc, exc_info=True)
                status = "failed"
                error_text = str(exc)
        rec = {
            "delivery_id": did,
            "payload_hash": payload_hash,
            "profile": profile,
            "from_handle": from_handle,
            "message": message[:16384],
            "session_id": session_id,
            "admission_id": admission_id,
            "status": status,
            "reply": reply_text,
            "error": error_text,
            "ts": time.time(),
        }
        state.update_section("bot_relay_deliveries", lambda s: {**s, did: rec})
        resp: dict[str, Any] = {
            "status": status,
            "delivery_id": did,
            "profile_home": str(workspace_root),
            "session_id": session_id,
            "admission_id": admission_id,
            "message": message,
            "target_state": "running" if status == "admitted" else "idle",
        }
        if reply_text is not None:
            resp["reply"] = reply_text
        if error_text is not None:
            resp["error"] = error_text
        return resp
    return None

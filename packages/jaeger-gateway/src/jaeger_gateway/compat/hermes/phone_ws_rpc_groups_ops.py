"""Jaeger-backed WS JSON-RPC handlers for groups, config, skills, tools, cron, plugins, completions, commands, and prompts."""
from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from ...contracts import ContractValidationError
from .phone_api_state import PhoneBridgeState
from .phone_ws_rpc_groups_relay import (
    build_groups_capabilities,
    format_hermes_room,
    mint_room_invite_grant,
    normalize_authority_gateway_id,
    normalize_room_member,
    revoke_room_invite_grant,
)
from .phone_ws_rpc_parity import (
    core_group_to_record,
    format_group_room,
    merge_store_approvals,
    resolve_approval_exec_mode,
    resolve_core_groups,
)

_LOG = logging.getLogger(__name__)


def _room_event(
    room_id: str,
    seq: int,
    kind: str,
    payload: dict[str, Any],
    *,
    actor_id: str = "user",
    actor: dict[str, Any] | None = None,
    event_id: str | None = None,
    authority_epoch: int = 1,
    idempotent: bool = False,
) -> dict[str, Any]:
    resolved_actor = (
        dict(actor)
        if isinstance(actor, Mapping)
        else {"kind": "user" if actor_id == "user" else "gateway", "id": actor_id}
    )
    return {
        "room_id": room_id,
        "seq": seq,
        "event_id": str(event_id or f"ev_{uuid.uuid4().hex[:10]}"),
        "kind": kind,
        "actor": resolved_actor,
        "authority_epoch": int(authority_epoch or 1),
        "payload": payload,
        "created_at": time.time(),
        "idempotent": bool(idempotent),
    }


def _seatable_profiles(store: Any) -> list[str]:
    """Return local Jaeger profiles seatable in a Group Chat (default + registered specialists)."""
    profiles: list[str] = ["default"]
    if store is None:
        return profiles
    try:
        from ...agent_registry import AgentRegistry

        reg = AgentRegistry(store)
        for row in reg.list_agents():
            aid = str(row.get("agent_id") or "").strip()
            if aid and aid not in ("jaeger", "default") and aid not in profiles:
                profiles.append(aid)
    except Exception:
        _LOG.debug("Could not enumerate seatable profiles from AgentRegistry", exc_info=True)
    return profiles


def _group_context_dict(grp: Mapping[str, Any]) -> dict[str, Any]:
    raw = grp.get("context")
    if isinstance(raw, Mapping):
        routing = str(raw.get("routing") or "everyone").strip().lower()
        if routing not in ("everyone", "lead", "auto"):
            routing = "everyone"
        return {
            "purpose": str(raw.get("purpose") or ""),
            "notes": str(raw.get("notes") or ""),
            "routing": routing,
            "lead_member_id": str(raw.get("lead_member_id") or ""),
        }
    return {"purpose": str(raw or ""), "notes": "", "routing": "everyone", "lead_member_id": ""}


def _group_driver_status(grp: Mapping[str, Any], state: PhoneBridgeState) -> dict[str, Any]:
    gid = str(grp.get("room_id") or grp.get("id") or "")
    working = str(grp.get("status") or "idle").strip().lower() == "active"
    peers_sec = state.get_section("group_peers") or {}
    peer_routes = []
    for rec in peers_sec.values():
        if isinstance(rec, Mapping) and str(rec.get("room_id") or rec.get("group_id") or "") == gid and not rec.get("revoked"):
            peer_routes.append({
                "room_id": gid,
                "member_id": str(rec.get("member_id") or rec.get("peer_name") or "peer"),
                "status": str(rec.get("status") or "ready"),
            })
    return {
        "running": True,
        "working": working,
        "blocked": False,
        "counts": {"queued": 0, "running": 1 if working else 0, "blocked": 0},
        "pending_actions": [],
        "member_activity": [],
        "last_error": None,
        "max_rounds": 8,
        "max_continues": 3,
        "routing_modes": ["everyone", "lead", "auto"],
        "peer_routes": peer_routes,
    }

_SECRET_FRAGMENTS = ("key", "secret", "token", "password", "passwd", "oauth", "credential", "cookie")
from ...runtime_modules.slash_commands import SLASH_COMMAND_SPECS

_SLASH_COMMANDS = [
    {"name": spec["name"], "usage": spec["usage"], "description": spec["description"], "category": spec["category"]}
    for spec in SLASH_COMMAND_SPECS
]


def _check_safe_key(k: str) -> None:
    lk = k.lower()
    if any(frag in lk for frag in _SECRET_FRAGMENTS):
        raise ContractValidationError(4003, f"Modifying secret key '{k}' is not permitted via phone WS.")


def _safe_group_dir(workspace_root: Path) -> Path:
    d = (workspace_root.resolve() / ".jaeger-uploads" / "groups").resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _handle_group_peer_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    gid: str,
    state: PhoneBridgeState,
    authority_gateway_id: str,
) -> dict[str, Any] | None:
    if method == "groups.peer.invite":
        profile = str(params.get("profile") or "default").strip() or "default"
        try:
            ttl = float(params.get("ttl_seconds") or 3600.0)
            epoch = int(params.get("authority_epoch") or 1)
            grant_info = mint_room_invite_grant(
                state,
                room_id=gid or str(params.get("room_id") or ""),
                authority_gateway_id=str(params.get("authority_gateway_id") or authority_gateway_id),
                target_install_id=authority_gateway_id,
                home_install_id=str(params.get("home_install_id") or ""),
                authority_epoch=epoch,
                member_id=str(params.get("member_id") or profile),
                grant_id=str(params.get("grant_id") or ""),
                profile=profile,
                ttl_seconds=ttl,
            )
        except (TypeError, ValueError) as exc:
            raise ContractValidationError(4001, str(exc)) from exc
        invite_id = grant_info["grant_id"]
        rec = {
            "invite_id": invite_id,
            "group_id": gid,
            "room_id": gid,
            "created_at": time.time(),
            "revoked": False,
        }
        state.update_section("group_peers", lambda s: {**s, invite_id: rec})
        return {
            "ok": True,
            "invite": rec,
            "grant": grant_info["grant"],
            "target_profile": grant_info["target_profile"],
            "catalog": grant_info["catalog"],
            "endpoint": grant_info["endpoint"],
        }

    if method == "groups.peer.register":
        invite_id = str(params.get("invite_id") or "").strip()
        peer_name = str(params.get("peer_name") or params.get("name") or params.get("member_id") or "peer").strip()
        peers = state.get_section("group_peers") or {}
        if invite_id and invite_id in peers:
            inv = peers[invite_id]
            if not isinstance(inv, dict) or inv.get("revoked"):
                raise ContractValidationError(4004, "Invite not found or revoked")
            updated = state.update_section("group_peers", lambda s: {**s, invite_id: {**s[invite_id], "peer_name": peer_name, "registered_at": time.time()}})
            return {"ok": True, "peer": updated[invite_id]}
        # Hermes cross-gateway registration with grant + catalog + target_url
        if params.get("grant") and params.get("target_url"):
            if not gid:
                raise ContractValidationError(4001, "room_id is required")
            from ...peer_links import validate_peer_base_url

            try:
                safe_target_url = validate_peer_base_url(str(params.get("target_url") or ""))
            except ValueError as exc:
                raise ContractValidationError(4001, f"Invalid target_url: {exc}") from exc
            catalog = params.get("catalog") if isinstance(params.get("catalog"), Mapping) else {}
            target_install_id = str(catalog.get("installation_id") or params.get("target_install_id") or "")
            raw_grant = str(params.get("grant") or "").strip()
            rec = {
                "room_id": gid,
                "member_id": str(params.get("member_id") or peer_name),
                "target_profile": str(params.get("target_profile") or "default"),
                "target_url": safe_target_url,
                "target_install_id": target_install_id,
                "catalog": dict(catalog),
                "has_grant": bool(raw_grant),
                "status": "ready",
                "registered_at": time.time(),
            }
            key = f"{gid}:{rec['member_id']}"
            state.update_section("group_peers", lambda s: {**s, key: rec})
            state.update_section("group_peer_grants", lambda s: {**s, key: {"grant": raw_grant, "updated_at": time.time()}})
            return {
                "ok": True,
                "registered": True,
                "room_id": gid,
                "member_id": rec["member_id"],
                "target_install_id": target_install_id,
                "target_profile": rec["target_profile"],
                "peer": rec,
                "status": "ready",
            }
        raise ContractValidationError(4004, "Invite not found or revoked")

    if method == "groups.peer.revoke":
        raw_grant = str(params.get("grant") or "").strip()
        if raw_grant:
            try:
                revoke_room_invite_grant(state, raw_grant)
                return {"ok": True, "revoked": True}
            except ValueError as exc:
                raise ContractValidationError(4122, str(exc)) from exc
        invite_id = str(params.get("invite_id") or params.get("peer_id") or "").strip()
        peers = state.get_section("group_peers") or {}
        if invite_id not in peers:
            raise ContractValidationError(4004, f"Peer/invite '{invite_id}' not found")
        updated = state.update_section("group_peers", lambda s: {**s, invite_id: {**s[invite_id], "revoked": True, "revoked_at": time.time()}})
        state.update_section("revoked_room_grants", lambda s: {**s, invite_id: s.get(invite_id) or time.time()})
        state.update_section("group_peer_grants", lambda s: {k: v for k, v in s.items() if k != invite_id})
        return {"ok": True, "revoked": True, "peer": updated[invite_id]}

    return None


def _handle_group_attachment_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    gid: str,
    grp: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any]:
    import base64 as _b64
    import hashlib as _hl

    if method == "groups.attachment.upload":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        fname = Path(str(params.get("filename") or f"att_{uuid.uuid4().hex[:6]}.bin")).name
        b64_payload = params.get("data_base64")
        if isinstance(b64_payload, str) and b64_payload.strip():
            try:
                raw_bytes = _b64.b64decode(b64_payload.strip(), validate=True)
            except ValueError as exc:
                raise ContractValidationError(4001, f"Invalid base64 attachment payload: {exc}") from exc
        else:
            raw_bytes = str(params.get("content") or "").encode("utf-8")
        if len(raw_bytes) > 262144:
            raise ContractValidationError(4001, "Attachment exceeds 256KB WS limit")
        att_id = f"gatt_{uuid.uuid4().hex[:8]}"
        dest = _safe_group_dir(workspace_root) / f"{att_id}_{fname}"
        dest.write_bytes(raw_bytes)
        now = time.time()
        meta = {
            "id": att_id, "attachment_id": att_id, "kind": "file", "name": fname, "filename": fname,
            "path": str(dest), "size": len(raw_bytes), "mime": str(params.get("mime") or "application/octet-stream"),
            "sha256": _hl.sha256(raw_bytes).hexdigest(), "state": "ready", "created_at": now, "idempotent": False,
        }
        state.update_section("group_attachments", lambda s: {**s, att_id: meta})
        return {"ok": True, **meta, "attachment": meta}

    att_id = str(params.get("attachment_id") or params.get("id") or "").strip()
    meta = (state.get_section("group_attachments") or {}).get(att_id)
    if not isinstance(meta, dict):
        raise ContractValidationError(4004, f"Attachment '{att_id}' not found")
    p = Path(str(meta["path"])).resolve()
    p.relative_to(_safe_group_dir(workspace_root))
    raw_b = p.read_bytes()
    return {
        "ok": True, **meta, "attachment": meta,
        "content": raw_b.decode("utf-8", errors="replace"),
        "data_base64": _b64.b64encode(raw_b).decode("ascii"),
    }


def handle_groups_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    state: PhoneBridgeState,
    workspace_root: Path,
    authority_gateway_id: str = "jaeger-local",
    store: Any = None,
    core_groups: Any = None,
) -> dict[str, Any] | None:
    """Handle groups.* WS RPC methods backed by CoreGroupStore + PhoneBridgeState."""
    if method == "groups.capabilities":
        profile = str(params.get("profile") or "default").strip() or "default"
        return build_groups_capabilities(
            authority_gateway_id=authority_gateway_id,
            profile=profile,
            seatable_profiles=_seatable_profiles(store),
        )

    cg_store = resolve_core_groups(core_groups, store) if method.startswith("groups.") else None

    if method in ("groups.list", "groups.list_all", "groups.create"):
        from .phone_ws_rpc_tools_cron import handle_groups_list_and_create

        return handle_groups_list_and_create(
            method,
            params,
            state=state,
            authority_gateway_id=authority_gateway_id,
            cg_store=cg_store,
            core_group_to_record=core_group_to_record,
            format_group_room=format_group_room,
            normalize_room_member=normalize_room_member,
        )

    if not method.startswith("groups."):
        return None

    gid = str(params.get("room_id") or params.get("group_id") or params.get("id") or "").strip()
    groups = state.get_section("groups") or {}
    grp = groups.get(gid)
    if not isinstance(grp, dict) and cg_store is not None and gid and callable(getattr(cg_store, "get_group", None)):
        try:
            cg_row = cg_store.get_group(gid)
            if isinstance(cg_row, Mapping):
                grp = core_group_to_record(cg_row, authority_gateway_id=authority_gateway_id)
        except Exception:
            _LOG.debug("Failed to fetch group %s from CoreGroupStore", gid, exc_info=True)

    if method in ("groups.state", "groups.get"):
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        return {
            "room": format_group_room(grp, authority_gateway_id=authority_gateway_id),
            "driver_status": _group_driver_status(grp, state),
            "context": _group_context_dict(grp),
            "change_events": True,
            "group": grp,
        }

    if method == "groups.disband":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        existing_disband = grp.get("disbanded_at")
        if existing_disband:
            return {"ok": True, "disbanded": gid, "room_id": gid, "tombstone": {"room_id": gid, "disbanded_at": float(existing_disband), "idempotent": True}}
        now = time.time()
        state.update_section(
            "groups",
            lambda s: {**s, gid: {**(s.get(gid) or grp), "status": "disbanded", "disbanded_at": now, "revision": int((s.get(gid) or grp).get("revision") or 1) + 1, "updated_at": now}},
        )
        if cg_store is not None and callable(getattr(cg_store, "update_group", None)):
            try:
                cg_store.update_group(gid, {"status": "archived"})
            except Exception:
                _LOG.debug("Failed to mirror groups.disband %s into CoreGroupStore", gid, exc_info=True)
        return {"ok": True, "disbanded": gid, "room_id": gid, "tombstone": {"room_id": gid, "disbanded_at": now, "idempotent": False}}

    if method == "groups.members.update":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        members = [normalize_room_member(m) for m in (params.get("members") or []) if m]
        updated = state.update_section(
            "groups",
            lambda s: {**s, gid: {**(s.get(gid) or grp), "members": members, "revision": int((s.get(gid) or grp).get("revision") or 1) + 1, "updated_at": time.time()}},
        )
        if cg_store is not None and callable(getattr(cg_store, "upsert_member", None)):
            try:
                for m in members:
                    mid = str(m.get("id") or m.get("agent_id") or m.get("name") or "").strip()
                    raw_role = str(m.get("role") or "member").strip().lower()
                    role = raw_role if raw_role in ("owner", "member", "observer") else "member"
                    if mid:
                        cg_store.upsert_member(gid, {"member_id": mid, "role": role})
            except Exception:
                _LOG.debug("Failed to mirror groups.members.update %s into CoreGroupStore", gid, exc_info=True)
        return {"ok": True, "room": format_hermes_room(updated[gid], authority_gateway_id=authority_gateway_id), "group": updated[gid]}

    if method == "groups.send":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        raw_payload = params.get("payload") if isinstance(params.get("payload"), Mapping) else {}
        text = str(
            raw_payload.get("text")
            or raw_payload.get("content")
            or raw_payload.get("message")
            or params.get("text")
            or params.get("content")
            or params.get("message")
            or ""
        ).strip()
        if not text:
            raise ContractValidationError(4001, "Message text is required")
        client_event_id = str(params.get("event_id") or "").strip() or None
        idem_key = str(params.get("idempotency_key") or client_event_id or "").strip()
        if idem_key:
            for existing_msg in grp.get("messages") or []:
                if isinstance(existing_msg, Mapping) and str(existing_msg.get("idempotency_key") or "") == idem_key:
                    existing_ev = next(
                        (
                            dict(e, idempotent=True)
                            for e in (grp.get("log") or [])
                            if isinstance(e, Mapping)
                            and (
                                str(e.get("event_id") or "") == idem_key
                                or str((e.get("payload") or {}).get("message_id") or "") == str(existing_msg.get("id") or "")
                            )
                        ),
                        _room_event(
                            gid,
                            int(existing_msg.get("seq") or 0),
                            "message.user",
                            {"text": str(existing_msg.get("text") or ""), "message_id": str(existing_msg.get("id") or "")},
                            actor_id=str(existing_msg.get("sender") or "user"),
                            event_id=idem_key,
                            authority_epoch=int(grp.get("authority_epoch") or 1),
                            idempotent=True,
                        ),
                    )
                    return {
                        "ok": True,
                        "replayed": True,
                        "accepted": True,
                        "driver_started": False,
                        "client_event_id": client_event_id,
                        "event": existing_ev,
                        "room_id": gid,
                        "group_id": gid,
                        "seq": int(existing_msg.get("seq") or 0),
                        "message": dict(existing_msg),
                        "message_count": len(grp.get("messages") or []),
                        "room": format_hermes_room(grp, authority_gateway_id=authority_gateway_id),
                    }
        now = time.time()
        next_seq = int(grp.get("latest_seq") or len(grp.get("messages") or [])) + 1
        msg: dict[str, Any] = {"id": f"gmsg_{uuid.uuid4().hex[:8]}", "seq": next_seq, "sender": str(params.get("sender") or "user"), "text": text[:16384], "ts": now}
        if idem_key:
            msg["idempotency_key"] = idem_key
        ev_payload: dict[str, Any] = {"text": msg["text"], "message_id": msg["id"]}
        if isinstance(raw_payload.get("attachments"), list):
            ev_payload["attachments"] = list(raw_payload["attachments"])
        if isinstance(raw_payload.get("mentions"), list):
            ev_payload["mentions"] = list(raw_payload["mentions"])
        ev = _room_event(
            gid,
            next_seq,
            "message.user",
            ev_payload,
            actor_id=msg["sender"],
            event_id=client_event_id,
            authority_epoch=int(grp.get("authority_epoch") or 1),
        )
        updated = state.update_section(
            "groups",
            lambda s: {
                **s,
                gid: {
                    **(s.get(gid) or grp),
                    "messages": [*((s.get(gid) or grp).get("messages") or [])[-199:], msg],
                    "log": [*((s.get(gid) or grp).get("log") or [])[-499:], ev],
                    "latest_seq": next_seq,
                    "revision": int((s.get(gid) or grp).get("revision") or 1) + 1,
                    "status": "active",
                    "updated_at": now,
                },
            },
        )
        if cg_store is not None and callable(getattr(cg_store, "append_message", None)):
            try:
                cg_store.append_message(
                    gid,
                    sender_id=msg["sender"],
                    content=msg["text"],
                    sender_kind="human" if msg["sender"] in ("user", "owner", "human") else "agent",
                    idempotency_key=idem_key or msg["id"],
                    metadata={"source": "groups.send", "message_id": msg["id"]},
                )
            except Exception:
                _LOG.debug("Failed to mirror groups.send %s into CoreGroupStore", gid, exc_info=True)
        return {
            "ok": True,
            "accepted": True,
            "driver_started": True,
            "client_event_id": client_event_id,
            "room_id": gid,
            "group_id": gid,
            "seq": next_seq,
            "event": ev,
            "message": msg,
            "message_count": len(updated[gid]["messages"]),
            "room": format_hermes_room(updated[gid], authority_gateway_id=authority_gateway_id),
        }

    if method in ("groups.stop", "groups.continue", "groups.retry", "groups.discard", "groups.approve", "groups.promote"):
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        action = method.split(".", 1)[1]
        new_status = {"stop": "stopped", "continue": "active", "retry": "active", "discard": "discarded", "approve": "approved", "promote": "promoted"}[action]
        auth_gw = normalize_authority_gateway_id(authority_gateway_id)
        prev_epoch = int(grp.get("authority_epoch") or 1)
        next_epoch = prev_epoch + 1 if method == "groups.promote" else prev_epoch
        next_seq = int(grp.get("latest_seq") or 0) + 1
        updated = state.update_section(
            "groups",
            lambda s: {
                **s,
                gid: {
                    **(s.get(gid) or grp),
                    "status": new_status,
                    "last_action": action,
                    "latest_seq": next_seq,
                    "authority_epoch": next_epoch,
                    "authority_gateway_id": auth_gw if method == "groups.promote" else (s.get(gid) or grp).get("authority_gateway_id", auth_gw),
                    "updated_at": time.time(),
                },
            },
        )
        if method == "groups.stop":
            return {"ok": True, "group_id": gid, "status": new_status, "cancelled": 0}
        if method == "groups.approve":
            return {"ok": True, "group_id": gid, "status": new_status, "result": {"status": "approved", "room_id": gid}}
        if method == "groups.continue":
            return {"ok": True, "group_id": gid, "status": new_status, "event": _room_event(gid, next_seq, "room.continued", {"room_id": gid}, actor_id="gateway")}
        if method in ("groups.retry", "groups.discard"):
            task_obj = {"room_id": gid, "task_id": str(params.get("task_id") or f"task_{gid}"), "thread_id": str(params.get("thread_id") or "main"), "turn_id": f"turn_{next_seq}", "status": new_status, "execution_generation": next_seq, "cancel_generation": 0}
            return {"ok": True, "group_id": gid, "status": new_status, "task": task_obj}
        return {
            "ok": True,
            "room_id": gid,
            "group_id": gid,
            "status": new_status,
            "authority_gateway_id": auth_gw,
            "authority_epoch": prev_epoch + 1,
            "previous_gateway_id": str(grp.get("authority_gateway_id") or auth_gw),
            "previous_epoch": prev_epoch,
            "claim_seq": next_seq,
            "latest_seq": next_seq,
        }

    if method in ("groups.attachment.upload", "groups.attachment.download"):
        return _handle_group_attachment_rpc(method, params, gid=gid, grp=grp, state=state, workspace_root=workspace_root)

    if method.startswith("groups.peer."):
        return _handle_group_peer_ws_rpc(
            method,
            params,
            gid=gid,
            state=state,
            authority_gateway_id=authority_gateway_id,
        )

    return None


def _handle_interaction_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
    tools_provider: Callable[[], dict[str, Any]] | None = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    runtime: Any = None,
    subscribe: Callable[[str, int], None] | None = None,
) -> dict[str, Any] | None:
    if method == "complete.path":
        prefix = str(params.get("prefix") or params.get("path") or "").strip()
        root = workspace_root.resolve()
        base = (root / prefix).resolve() if prefix else root
        target_dir = base if base.is_dir() else base.parent
        try:
            target_dir.relative_to(root)
        except ValueError as exc:
            raise ContractValidationError(4003, "Path completion must remain inside workspace.") from exc
        stem = "" if base.is_dir() else base.name.lower()
        matches = []
        if target_dir.exists():
            for child in sorted(target_dir.iterdir()):
                if child.name.startswith("."):
                    continue
                if not stem or child.name.lower().startswith(stem):
                    rel = str(child.relative_to(root))
                    matches.append({"path": rel + ("/" if child.is_dir() else ""), "is_dir": child.is_dir()})
                if len(matches) >= 50:
                    break
        return {"matches": matches}

    if method == "complete.slash":
        raw_prefix = str(params.get("text") or params.get("prefix") or "/").strip().lower()
        prefix = raw_prefix if raw_prefix.startswith("/") else f"/{raw_prefix}"
        matches = [c for c in _SLASH_COMMANDS if c["name"].startswith(prefix)]
        items = [
            {
                "text": c["name"],
                "display": c["name"],
                "kind": "command",
                "meta": c.get("description") or "",
            }
            for c in matches
        ]
        seen_names = {c["name"] for c in matches}
        for sdir in (workspace_root / ".agents" / "skills", workspace_root / "skills", Path.home() / ".jaeger" / "skills"):
            if not sdir.is_dir():
                continue
            for entry in sorted(sdir.iterdir()):
                if entry.name.startswith("."):
                    continue
                sname = entry.stem if entry.is_file() else entry.name
                slash_name = f"/{sname.lower()}"
                if slash_name not in seen_names and slash_name.startswith(prefix):
                    seen_names.add(slash_name)
                    items.append({
                        "text": f"/{sname}",
                        "display": f"/{sname}",
                        "kind": "skill",
                        "meta": f"Skill ({sname})",
                    })
                    if len(items) >= 40:
                        break
        return {"items": items, "replace_from": 0, "matches": matches}

    if method in ("command.resolve", "command.dispatch"):
        base_cmd = str(params.get("command") or params.get("input") or params.get("name") or "").strip()
        extra_args = str(params.get("arg") or params.get("args") or params.get("arguments") or "").strip()
        raw_cmd = f"{base_cmd} {extra_args}".strip() if (base_cmd and extra_args and " " not in base_cmd) else base_cmd
        parts = raw_cmd.split(maxsplit=1)
        if not parts:
            raise ContractValidationError(4001, "command is required")
        cmd = parts[0].lower()
        if not cmd.startswith("/"):
            cmd = "/" + cmd
            raw_cmd = "/" + raw_cmd
        arg = parts[1].strip() if len(parts) > 1 else ""
        match = next((c for c in _SLASH_COMMANDS if c["name"] == cmd), None)
        if match is None:
            raise ContractValidationError(4004, f"Unknown command '{cmd}'")
        if method == "command.resolve":
            return {
                "resolved": True,
                "canonical": match["name"],
                "description": match["description"],
                "category": match.get("category") or "system",
                "command": match,
            }
        sid = (
            str(params.get("session_id") or params.get("session_key") or "").strip()
            or str(getattr(store, "dispatch_id", "sess_jaeger_chat") or "sess_jaeger_chat")
        )
        is_workflow_turn = (
            cmd in ("/teamwork", "/swarm", "/boost", "/grill-me", "/review", "/schedule", "/learn", "/fix", "/ship", "/audit", "/debug", "/qa")
            or (cmd == "/plan" and bool(arg))
            or (cmd == "/goal" and bool(arg) and arg.lower() != "status")
        )
        if is_workflow_turn:
            # Hermes Desktop/iOS parses `type: "send"` via Se()/Wa() and submits `message`
            # through its own `prompt.submit` pipeline so the user turn and streaming reply
            # render natively in the active conversation.
            return {
                "ok": True,
                "type": "send",
                "message": raw_cmd,
                "display": raw_cmd,
                "command": cmd,
                "session_id": sid,
                "output": f"Running `{raw_cmd}`…",
                "text": f"Running `{raw_cmd}`…",
                "handled": True,
            }

        from ...runtime_modules.slash_commands import execute_phone_slash_command

        executed = execute_phone_slash_command(
            raw_cmd,
            store=store,
            state=state,
            tools_provider=tools_provider,
            models_provider=models_provider,
            rt=runtime,
            session_id=sid,
        )
        out_text = str(executed.get("output") or "")
        resp: dict[str, Any] = {
            **executed,
            "ok": bool(executed.get("ok", True)),
            "type": "exec",
            "command": cmd,
            "output": out_text,
            "text": out_text,
            "message": out_text,
            "handled": True,
        }
        if cmd == "/help":
            resp["commands"] = _SLASH_COMMANDS
        elif cmd == "/status":
            resp["status"] = "ok"
            resp["backend"] = "jaeger"
        elif cmd == "/sessions":
            rows = store.list_sessions(limit=20) if store is not None else []
            resp["count"] = len(rows or [])
        return resp

    if method == "approval.pending":
        items = merge_store_approvals(store, state)
        return {"approvals": items, "pending": items, "count": len(items)}

    if method == "approval.received":
        aid = str(params.get("approval_id") or params.get("id") or "").strip()
        if not aid:
            raise ContractValidationError(4001, "approval_id is required")
        state.update_section("pending_approvals", lambda s: {**s, aid: {**(s.get(aid) or {"id": aid}), "received": True, "received_at": time.time()}})
        return {"ok": True, "acknowledged": True, "approval_id": aid, "received": True}

    if method in ("prompt.background", "prompt.btw"):
        sid = str(params.get("session_id") or "").strip()
        text = str(params.get("text") or params.get("prompt") or params.get("content") or "").strip()
        if not sid or not text:
            raise ContractValidationError(4001, "session_id and text are required")
        input_id = str(params.get("input_id") or f"{method.replace('.', '_')}_{uuid.uuid4().hex[:10]}")
        res = authority.dispatch(
            "prompt.submit",
            {"session_id": sid, "prompt": text, "input_id": input_id},
            lambda _s, _c: None,
            caller=caller,
        )
        return {"ok": True, "mode": method.split(".", 1)[1], "result": res}

    if method in ("message.react", "request.answer"):
        from .phone_ws_rpc_tools_cron import handle_react_and_request_answer

        return handle_react_and_request_answer(method, params, state=state, authority=authority, caller=caller)

    return None


def handle_ops_and_interaction_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
    tools_provider: Callable[[], dict[str, Any]] | None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    execution_mode_setter: Callable[..., Any] | None = None,
    runtime: Any = None,
    subscribe: Callable[[str, int], None] | None = None,
) -> dict[str, Any] | None:
    """Handle config, skills, tools, cron, plugins, mcp, completions, commands, approvals, prompts, and message reactions."""
    from .phone_ws_rpc_tools_cron import handle_ops_config_skills_ws_rpc, handle_tools_cron_plugin_ws_rpc

    handled = handle_ops_config_skills_ws_rpc(
        method,
        params,
        state=state,
        workspace_root=workspace_root,
        execution_mode_setter=execution_mode_setter,
        runtime=runtime,
        check_safe_key=_check_safe_key,
        resolve_approval_exec_mode=resolve_approval_exec_mode,
    )
    if handled is not None:
        return handled

    handled = handle_tools_cron_plugin_ws_rpc(
        method,
        params,
        store=store,
        state=state,
        workspace_root=workspace_root,
        tools_provider=tools_provider,
        check_safe_key=_check_safe_key,
    )
    if handled is not None:
        return handled

    return _handle_interaction_ws_rpc(
        method,
        params,
        store=store,
        authority=authority,
        caller=caller,
        state=state,
        workspace_root=workspace_root,
        tools_provider=tools_provider,
        models_provider=models_provider,
        runtime=runtime,
        subscribe=subscribe,
    )

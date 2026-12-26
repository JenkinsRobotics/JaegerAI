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


def _room_event(room_id: str, seq: int, kind: str, payload: dict[str, Any], *, actor_id: str = "user") -> dict[str, Any]:
    return {
        "room_id": room_id,
        "seq": seq,
        "event_id": f"ev_{uuid.uuid4().hex[:10]}",
        "kind": kind,
        "actor": {"kind": "user" if actor_id == "user" else "gateway", "id": actor_id},
        "payload": payload,
        "created_at": time.time(),
    }

_SECRET_FRAGMENTS = ("key", "secret", "token", "password", "passwd", "oauth", "credential", "cookie")
_SLASH_COMMANDS = [
    {"name": "/status", "description": "Show Jaeger gateway status"},
    {"name": "/help", "description": "List available slash commands"},
    {"name": "/models", "description": "Show available local models"},
    {"name": "/sessions", "description": "List recent sessions"},
    {"name": "/skills", "description": "List installed skills"},
    {"name": "/tools", "description": "List available tools"},
    {"name": "/clear", "description": "Clear local view marker"},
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
            seatable_profiles=["default"],
        )

    cg_store = resolve_core_groups(core_groups, store) if method.startswith("groups.") else None

    if method in ("groups.list", "groups.list_all"):
        include_disbanded = method == "groups.list_all" or bool(params.get("include_disbanded", False))
        merged: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (state.get_section("groups") or {}).items() if isinstance(v, dict)
        }
        if cg_store is not None and callable(getattr(cg_store, "list_groups", None)):
            try:
                for row in cg_store.list_groups(include_archived=include_disbanded) or []:
                    if isinstance(row, Mapping):
                        rec = core_group_to_record(row, authority_gateway_id=authority_gateway_id)
                        prev = merged.get(rec["id"])
                        if isinstance(prev, dict) and prev.get("messages"):
                            rec["messages"] = prev["messages"]
                        merged[rec["id"]] = rec
            except Exception:
                _LOG.debug("Failed to list groups from CoreGroupStore", exc_info=True)
        items = [v for v in merged.values() if include_disbanded or not v.get("disbanded_at")]
        rooms = [format_group_room(v, authority_gateway_id=authority_gateway_id) for v in items]
        rooms.sort(key=lambda r: float(r.get("updated_at") or 0.0), reverse=True)
        if method == "groups.list_all":
            return {"groups": items, "rooms": rooms, "count": len(items)}
        return {"rooms": rooms, "next_offset": None}

    if method == "groups.create":
        name = str(params.get("name") or params.get("title") or "").strip()
        if not name:
            raise ContractValidationError(4001, "Group name is required")
        gid = str(params.get("room_id") or params.get("group_id") or f"grp_{uuid.uuid4().hex[:8]}").strip()
        members = [normalize_room_member(m) for m in (params.get("members") or []) if m]
        now = time.time()
        rec = {
            "id": gid, "group_id": gid, "room_id": gid, "name": name[:120], "title": name[:120],
            "members": members, "authority_gateway_id": authority_gateway_id, "authority_epoch": 1,
            "revision": 1, "latest_seq": 0, "status": "idle", "messages": [],
            "created_at": now, "updated_at": now,
        }
        if cg_store is not None and callable(getattr(cg_store, "create_group", None)):
            try:
                cg_members = [
                    {"member_id": m["member_id"], "display_name": m.get("display_name") or m["member_id"], "kind": "agent", "role": "member"}
                    for m in members if m.get("member_id")
                ]
                created = cg_store.create_group(name=name[:120], group_id=gid, members=cg_members)
                if isinstance(created, Mapping):
                    rec = core_group_to_record(created, authority_gateway_id=authority_gateway_id)
            except Exception:
                _LOG.debug("Failed to persist group %s to CoreGroupStore", gid, exc_info=True)
        state.update_section("groups", lambda s: {**s, rec["id"]: rec})
        return {"ok": True, "room": format_group_room(rec, authority_gateway_id=authority_gateway_id), "group": rec}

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
        return {"room": format_group_room(grp, authority_gateway_id=authority_gateway_id), "group": grp}

    if method == "groups.disband":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        existing_disband = grp.get("disbanded_at")
        if existing_disband:
            return {"ok": True, "disbanded": gid, "room_id": gid, "tombstone": {"room_id": gid, "disbanded_at": float(existing_disband), "idempotent": True}}
        now = time.time()
        state.update_section(
            "groups",
            lambda s: {**s, gid: {**s[gid], "status": "disbanded", "disbanded_at": now, "revision": int(s[gid].get("revision") or 1) + 1, "updated_at": now}},
        )
        return {"ok": True, "disbanded": gid, "room_id": gid, "tombstone": {"room_id": gid, "disbanded_at": now, "idempotent": False}}

    if method == "groups.members.update":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        members = [normalize_room_member(m) for m in (params.get("members") or []) if m]
        updated = state.update_section(
            "groups",
            lambda s: {**s, gid: {**s[gid], "members": members, "revision": int(s[gid].get("revision") or 1) + 1, "updated_at": time.time()}},
        )
        return {"ok": True, "room": format_hermes_room(updated[gid], authority_gateway_id=authority_gateway_id), "group": updated[gid]}

    if method == "groups.send":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        text = str(params.get("text") or params.get("content") or params.get("message") or "").strip()
        if not text:
            raise ContractValidationError(4001, "Message text is required")
        idem_key = str(params.get("idempotency_key") or "").strip()
        if idem_key:
            for existing_msg in grp.get("messages") or []:
                if isinstance(existing_msg, Mapping) and str(existing_msg.get("idempotency_key") or "") == idem_key:
                    return {
                        "ok": True,
                        "replayed": True,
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
        ev = _room_event(gid, next_seq, "message.user", {"text": msg["text"], "message_id": msg["id"]}, actor_id=msg["sender"])
        updated = state.update_section(
            "groups",
            lambda s: {
                **s,
                gid: {
                    **s[gid],
                    "messages": [*(s[gid].get("messages") or [])[-199:], msg],
                    "log": [*(s[gid].get("log") or [])[-199:], ev],
                    "latest_seq": next_seq,
                    "revision": int(s[gid].get("revision") or 1) + 1,
                    "status": "active",
                    "updated_at": now,
                },
            },
        )
        return {
            "ok": True,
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
                    **s[gid],
                    "status": new_status,
                    "last_action": action,
                    "latest_seq": next_seq,
                    "authority_epoch": next_epoch,
                    "authority_gateway_id": auth_gw if method == "groups.promote" else s[gid].get("authority_gateway_id", auth_gw),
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
        prefix = str(params.get("prefix") or "/").strip().lower()
        matches = [c for c in _SLASH_COMMANDS if c["name"].startswith(prefix)]
        return {"matches": matches}

    if method in ("command.resolve", "command.dispatch"):
        raw_cmd = str(params.get("command") or params.get("input") or params.get("name") or "").strip()
        parts = raw_cmd.split()
        if not parts:
            raise ContractValidationError(4001, "command is required")
        cmd = parts[0].lower()
        if not cmd.startswith("/"):
            cmd = "/" + cmd
        match = next((c for c in _SLASH_COMMANDS if c["name"] == cmd), None)
        if match is None:
            raise ContractValidationError(4004, f"Unknown command '{cmd}'")
        if method == "command.resolve":
            return {
                "resolved": True,
                "canonical": match["name"],
                "description": match["description"],
                "category": "system",
                "command": match,
            }
        if cmd == "/help":
            return {"ok": True, "type": "exec", "command": cmd, "commands": _SLASH_COMMANDS}
        if cmd == "/status":
            return {"ok": True, "type": "exec", "command": cmd, "status": "ok", "backend": "jaeger"}
        if cmd == "/sessions":
            rows = store.list_sessions(limit=20) if store is not None else []
            return {"ok": True, "type": "exec", "command": cmd, "count": len(rows or [])}
        return {"ok": True, "type": "exec", "command": cmd, "handled": True}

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

    if method == "message.react":
        sid = str(params.get("session_id") or "").strip()
        mid = str(params.get("message_id") or "").strip()
        emoji = str(params.get("emoji") or params.get("reaction") or "").strip()[:16]
        if not sid or not mid or not emoji:
            raise ContractValidationError(4001, "session_id, message_id, and emoji are required")
        rkey = f"{sid}:{mid}"
        updated = state.update_section("message_reactions", lambda s: {**s, rkey: sorted(set([*(s.get(rkey) or []), emoji]))})
        react_objs = [{"emoji": e, "author": "user", "count": 1} for e in updated[rkey]]
        row_id_int = int(mid) if mid.isdigit() else 0
        return {"ok": True, "session_id": sid, "message_id": mid, "row_id": row_id_int, "reactions": react_objs}

    if method == "request.answer":
        from .phone_protocol import POLICY_BLOCKED_SERVER_REQUESTS
        kind = str(params.get("kind") or params.get("request_kind") or params.get("type") or "").strip().lower()
        if kind in POLICY_BLOCKED_SERVER_REQUESTS:
            raise ContractValidationError(4003, f"Server request '{kind}' is blocked on the Jaeger phone bridge by fail-closed security policy.")
        if kind in ("device.authorize", "device.cancel", "device.exec", "device.release"):
            dev_id = str(params.get("device_id") or params.get("id") or "default").strip()
            devs = dict(state.get_section("device_bridge") or {})
            if kind == "device.authorize":
                approved = bool(params.get("approved", False))
                devs[dev_id] = {"device_id": dev_id, "authorized": approved, "updated_at": time.time()}
                state.set_section("device_bridge", devs)
                return {"ok": True, "kind": kind, "device": devs[dev_id]}
            if kind == "device.release":
                devs.pop(dev_id, None)
                state.set_section("device_bridge", devs)
                return {"ok": True, "kind": kind, "device_id": dev_id, "released": True}
            if kind == "device.cancel":
                return {"ok": True, "kind": kind, "device_id": dev_id, "cancelled": True}
            if not (devs.get(dev_id) or {}).get("authorized"):
                raise ContractValidationError(4003, f"Device '{dev_id}' is not authorized; explicit device.authorize approval is required before device.exec.")
            return {"ok": True, "kind": kind, "device_id": dev_id, "status": "accepted"}
        if kind in ("setup_beat", "tour"):
            step = str(params.get("step") or params.get("beat") or "ack").strip()
            updated = state.update_section("onboarding", lambda s: {**s, f"last_{kind}": step, "updated_at": time.time()})
            return {"ok": True, "kind": kind, "step": step, "onboarding": updated}
        return authority.dispatch("request.respond", dict(params), lambda _s, _c: None, caller=caller)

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
    execution_mode_setter: Callable[..., Any] | None = None,
) -> dict[str, Any] | None:
    """Handle config, skills, tools, cron, plugins, mcp, completions, commands, approvals, prompts, and message reactions."""
    if method == "config.show":
        overrides = state.get_section("config_overrides") or {}
        safe_overrides = {k: v for k, v in overrides.items() if not any(f in k.lower() for f in _SECRET_FRAGMENTS)}
        return {"version": "0.0.9", "backend": "jaeger", "workspace": str(workspace_root), "overrides": safe_overrides}

    if method == "config.set":
        key = str(params.get("key") or "").strip()
        if not key:
            raise ContractValidationError(4001, "config key is required")
        _check_safe_key(key)
        val = params.get("value")
        state.update_section("config_overrides", lambda s: {**s, key: val})
        out: dict[str, Any] = {"ok": True, "key": key, "value": val}
        exec_mode = resolve_approval_exec_mode(key, val)
        if exec_mode and callable(execution_mode_setter):
            try:
                mode_res = execution_mode_setter(mode=exec_mode)
                out["autonomy_mode"] = str(mode_res.get("autonomy_mode") or exec_mode) if isinstance(mode_res, Mapping) else exec_mode
            except Exception as exc:
                _LOG.warning("execution_mode_setter failed for %s=%r: %s", key, val, exc, exc_info=True)
                raise ContractValidationError(4003, f"Could not apply {key}: {exc}") from exc
        return out

    if method in ("skills.manage", "skills.reload"):
        skills_dir = workspace_root / "skills"
        found = sorted(p.name for p in skills_dir.iterdir() if p.is_dir() or p.suffix == ".md") if skills_dir.exists() else []
        action = str(params.get("action") or ("reload" if method == "skills.reload" else "list")).strip().lower()
        sec = dict(state.get_section("skills_state") or {})
        if action in ("enable", "disable"):
            sname = str(params.get("name") or params.get("skill") or "").strip()
            if not sname:
                raise ContractValidationError(4001, "skill name is required")
            sec[sname] = {"enabled": action == "enable", "updated_at": time.time()}
            state.set_section("skills_state", sec)
            return {"ok": True, "action": action, "skill": sname, "enabled": action == "enable"}
        if method == "skills.reload":
            return {"ok": True, "skills": found, "output": f"Reloaded {len(found)} skills.", "result": {"count": len(found), "skills": found}, "count": len(found), "state": sec}
        return {"ok": True, "skills_list": found, "count": len(found), "state": sec}

    if method == "tools.show":
        raw_tools = (
            tools_provider()
            if callable(tools_provider)
            else ["read_file", "write_file", "edit_file", "search_files", "shell"]
        )
        if isinstance(raw_tools, Mapping):
            tlist = list(raw_tools["tools"]) if isinstance(raw_tools.get("tools"), list) else list(raw_tools.keys())
        else:
            tlist = list(raw_tools) if isinstance(raw_tools, list) else []
        desc_map: dict[str, str] = {}
        for t in tlist:
            if isinstance(t, Mapping) and t.get("name"):
                desc_map[str(t["name"])] = str(t.get("description") or "")
            elif isinstance(t, str) and t:
                desc_map.setdefault(t, "")
        names = sorted(desc_map.keys())
        return {
            "tools": names,
            "count": len(names),
            "total": len(names),
            "sections": [{"name": "core", "tools": [{"name": n, "description": desc_map[n], "enabled": True} for n in names]}],
            "toolset_config": state.get_section("toolset_config") or {},
        }

    if method == "tools.configure":
        toolset = str(params.get("toolset") or params.get("name") or "").strip()
        if not toolset:
            raise ContractValidationError(4001, "toolset name is required")
        for k in params:
            _check_safe_key(str(k))
        enabled = bool(params.get("enabled", True))
        updated = state.update_section("toolset_config", lambda s: {**s, toolset: {**(s.get(toolset) or {}), "enabled": enabled, "updated_at": time.time()}})
        enabled_list = [k for k, v in updated.items() if isinstance(v, dict) and v.get("enabled", True)]
        return {
            "ok": True,
            "toolset": toolset,
            "config": updated[toolset],
            "changed": [toolset],
            "enabled_toolsets": enabled_list,
            "missing_servers": [],
            "reset": False,
            "unknown": [],
        }

    if method == "cron.manage":
        action = str(params.get("action") or "list").strip().lower()
        has_list = store is not None and hasattr(store, "list_scheduled_jobs")
        has_store = has_list and hasattr(store, "create_scheduled_job")
        if action == "list":
            jobs = store.list_scheduled_jobs() if has_list else list((state.get_section("cron_jobs") or {}).values())
            return {"jobs": jobs or [], "count": len(jobs or [])}
        if action == "create":
            prompt = str(params.get("prompt") or "").strip()
            if not prompt:
                raise ContractValidationError(4001, "prompt is required")
            sched = str(params.get("schedule") or "").strip()
            if has_store:
                sid = str(params.get("session_id") or "").strip()
                if not sid and hasattr(store, "list_sessions"):
                    existing = store.list_sessions(limit=1)
                    sid = str(existing[0]["session_id"]) if existing else "sess_jaeger_chat"
                rec_spec = {"cron_expr": sched} if len(sched.split()) == 5 else None
                try:
                    created = store.create_scheduled_job(
                        session_id=sid or "sess_jaeger_chat",
                        prompt=prompt,
                        due_at=None if rec_spec else (time.time() + 3600.0),
                        recurrence=rec_spec,
                        metadata={"schedule": sched, "source": "phone_ws"},
                    )
                except ValueError as exc:
                    raise ContractValidationError(4001, str(exc)) from exc
                return {"ok": True, "job": created}
            jid = f"cron_{uuid.uuid4().hex[:8]}"
            rec = {"job_id": jid, "prompt": prompt, "schedule": sched, "enabled": True, "created_at": time.time()}
            state.update_section("cron_jobs", lambda s: {**s, jid: rec})
            return {"ok": True, "job": rec}
        if action in ("pause", "resume", "cancel", "delete"):
            jid = str(params.get("job_id") or params.get("id") or "").strip()
            if not jid:
                raise ContractValidationError(4001, "job_id is required")
            if has_store:
                jobs = store.list_scheduled_jobs() or []
                match = next((j for j in jobs if str(j.get("job_id") or j.get("id") or "") == jid), None)
                if match is not None:
                    sid = str(match.get("session_id") or "sess_jaeger_chat")
                    if action in ("cancel", "delete") and hasattr(store, "cancel_pending_job"):
                        store.cancel_pending_job(jid, sid)
                    elif action in ("pause", "resume") and hasattr(store, "manage_routine"):
                        store.manage_routine(sid, jid, action, {})
                    return {"ok": True, "job_id": jid, "action": action}
            cjobs = state.get_section("cron_jobs") or {}
            if jid in cjobs:
                if action in ("cancel", "delete"):
                    state.update_section("cron_jobs", lambda s: {k: v for k, v in s.items() if k != jid})
                else:
                    state.update_section("cron_jobs", lambda s: {**s, jid: {**s[jid], "enabled": action == "resume"}})
                return {"ok": True, "job_id": jid, "action": action}
            raise ContractValidationError(4004, f"Cron job '{jid}' not found")
        raise ContractValidationError(4001, f"Unsupported cron action '{action}'")

    if method in ("reload.mcp", "mcp.catalog"):
        servers = state.get_section("mcp_servers") or {}
        safe = []
        for item in servers.values():
            if isinstance(item, dict):
                clean = {k: v for k, v in item.items() if not any(f in k.lower() for f in _SECRET_FRAGMENTS)}
                safe.append({
                    **clean,
                    "name": str(clean.get("name") or "mcp"),
                    "description": str(clean.get("description") or ""),
                    "installed": True,
                    "enabled": bool(clean.get("enabled", True)),
                    "requires": list(clean.get("requires") or []),
                    "transport": "http" if clean.get("url") else "stdio",
                })
        return {"ok": True, "status": "reloaded", "servers": safe, "count": len(safe)}

    if method in ("plugins.catalog.lookup", "plugins.manage"):
        pdir = workspace_root / "plugins"
        found = sorted(p.name for p in pdir.iterdir() if not p.name.startswith(".")) if pdir.exists() else []
        action = str(params.get("action") or "list").strip().lower()
        if method == "plugins.manage" and action in ("enable", "disable"):
            pname = str(params.get("name") or params.get("plugin") or "").strip()
            if not pname:
                raise ContractValidationError(4001, "plugin name is required")
            state.update_section("agent_plugins", lambda s: {**s, pname: {**(s.get(pname) or {}), "enabled": action == "enable"}})
            return {"ok": True, "plugin": pname, "enabled": action == "enable"}
        query = str(params.get("query") or "").strip().lower()
        if query:
            found = [n for n in found if query in n.lower()]
        if method == "plugins.catalog.lookup":
            return {"ok": True, "status": "found" if found else "unknown", "plugins": found, "count": len(found)}
        return {"ok": True, "plugin_names": found, "count": len(found)}

    return _handle_interaction_ws_rpc(
        method,
        params,
        store=store,
        authority=authority,
        caller=caller,
        state=state,
        workspace_root=workspace_root,
    )

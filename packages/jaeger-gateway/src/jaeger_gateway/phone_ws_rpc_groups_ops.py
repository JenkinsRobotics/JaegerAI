"""Jaeger-backed WS JSON-RPC handlers for groups, config, skills, tools, cron, plugins, completions, commands, and prompts."""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from .contracts import ContractValidationError
from .phone_api_state import PhoneBridgeState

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


def handle_groups_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any] | None:
    """Handle groups.* WS RPC methods backed by PhoneBridgeState."""
    if method == "groups.list_all":
        groups = state.get_section("groups") or {}
        items = [v for v in groups.values() if isinstance(v, dict)]
        return {"groups": items, "count": len(items)}

    if method == "groups.create":
        name = str(params.get("name") or params.get("title") or "").strip()
        if not name:
            raise ContractValidationError(4001, "Group name is required")
        gid = str(params.get("group_id") or f"grp_{uuid.uuid4().hex[:8]}").strip()
        members = [str(m) for m in (params.get("members") or []) if str(m).strip()]
        rec = {"id": gid, "name": name[:120], "members": members, "status": "idle", "messages": [], "created_at": time.time()}
        state.update_section("groups", lambda s: {**s, gid: rec})
        return {"ok": True, "group": rec}

    if not method.startswith("groups."):
        return None

    gid = str(params.get("group_id") or params.get("id") or "").strip()
    groups = state.get_section("groups") or {}
    grp = groups.get(gid)

    if method == "groups.state":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        return {"group": grp}

    if method == "groups.disband":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        state.update_section("groups", lambda s: {k: v for k, v in s.items() if k != gid})
        return {"ok": True, "disbanded": gid}

    if method == "groups.members.update":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        members = [str(m) for m in (params.get("members") or []) if str(m).strip()]
        updated = state.update_section("groups", lambda s: {**s, gid: {**s[gid], "members": members, "updated_at": time.time()}})
        return {"ok": True, "group": updated[gid]}

    if method == "groups.send":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        text = str(params.get("text") or params.get("content") or "").strip()
        if not text:
            raise ContractValidationError(4001, "Message text is required")
        msg = {"id": f"gmsg_{uuid.uuid4().hex[:8]}", "sender": str(params.get("sender") or "user"), "text": text[:16384], "ts": time.time()}
        updated = state.update_section("groups", lambda s: {**s, gid: {**s[gid], "messages": [*(s[gid].get("messages") or [])[-199:], msg], "status": "active"}})
        return {"ok": True, "group_id": gid, "message": msg, "message_count": len(updated[gid]["messages"])}

    if method in ("groups.stop", "groups.continue", "groups.retry", "groups.discard", "groups.approve", "groups.promote"):
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        action = method.split(".", 1)[1]
        new_status = {"stop": "stopped", "continue": "active", "retry": "active", "discard": "discarded", "approve": "approved", "promote": "promoted"}[action]
        updated = state.update_section("groups", lambda s: {**s, gid: {**s[gid], "status": new_status, "last_action": action, "updated_at": time.time()}})
        return {"ok": True, "group_id": gid, "status": updated[gid]["status"]}

    if method == "groups.attachment.upload":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        fname = Path(str(params.get("filename") or f"att_{uuid.uuid4().hex[:6]}.bin")).name
        content = str(params.get("content") or "")
        if len(content.encode("utf-8")) > 262144:
            raise ContractValidationError(4001, "Attachment exceeds 256KB WS limit")
        att_id = f"gatt_{uuid.uuid4().hex[:8]}"
        dest = _safe_group_dir(workspace_root) / f"{att_id}_{fname}"
        dest.write_text(content, encoding="utf-8")
        meta = {"id": att_id, "filename": fname, "path": str(dest), "size": dest.stat().st_size}
        state.update_section("group_attachments", lambda s: {**s, att_id: meta})
        return {"ok": True, "attachment": meta}

    if method == "groups.attachment.download":
        att_id = str(params.get("attachment_id") or params.get("id") or "").strip()
        meta = (state.get_section("group_attachments") or {}).get(att_id)
        if not isinstance(meta, dict):
            raise ContractValidationError(4004, f"Attachment '{att_id}' not found")
        p = Path(str(meta["path"])).resolve()
        p.relative_to(_safe_group_dir(workspace_root))
        return {"ok": True, "attachment": meta, "content": p.read_text(encoding="utf-8", errors="replace")}

    if method == "groups.peer.invite":
        if not isinstance(grp, dict):
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        invite_id = f"inv_{uuid.uuid4().hex[:10]}"
        rec = {"invite_id": invite_id, "group_id": gid, "created_at": time.time(), "revoked": False}
        state.update_section("group_peers", lambda s: {**s, invite_id: rec})
        return {"ok": True, "invite": rec}

    if method == "groups.peer.register":
        invite_id = str(params.get("invite_id") or "").strip()
        peer_name = str(params.get("peer_name") or params.get("name") or "peer").strip()
        peers = state.get_section("group_peers") or {}
        inv = peers.get(invite_id)
        if not isinstance(inv, dict) or inv.get("revoked"):
            raise ContractValidationError(4004, "Invite not found or revoked")
        updated = state.update_section("group_peers", lambda s: {**s, invite_id: {**s[invite_id], "peer_name": peer_name, "registered_at": time.time()}})
        return {"ok": True, "peer": updated[invite_id]}

    if method == "groups.peer.revoke":
        invite_id = str(params.get("invite_id") or params.get("peer_id") or "").strip()
        peers = state.get_section("group_peers") or {}
        if invite_id not in peers:
            raise ContractValidationError(4004, f"Peer/invite '{invite_id}' not found")
        updated = state.update_section("group_peers", lambda s: {**s, invite_id: {**s[invite_id], "revoked": True, "revoked_at": time.time()}})
        return {"ok": True, "peer": updated[invite_id]}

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
        return {"ok": True, "key": key, "value": val}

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
        return {"ok": True, "skills": found, "count": len(found), "state": sec}

    if method == "tools.show":
        raw_tools = tools_provider() if callable(tools_provider) else {}
        names = sorted(raw_tools.keys()) if isinstance(raw_tools, Mapping) else []
        return {"tools": names, "count": len(names), "toolset_config": state.get_section("toolset_config") or {}}

    if method == "tools.configure":
        toolset = str(params.get("toolset") or params.get("name") or "").strip()
        if not toolset:
            raise ContractValidationError(4001, "toolset name is required")
        for k in params:
            _check_safe_key(str(k))
        enabled = bool(params.get("enabled", True))
        updated = state.update_section("toolset_config", lambda s: {**s, toolset: {**(s.get(toolset) or {}), "enabled": enabled, "updated_at": time.time()}})
        return {"ok": True, "toolset": toolset, "config": updated[toolset]}

    if method == "cron.manage":
        action = str(params.get("action") or "list").strip().lower()
        if action == "list":
            jobs = store.list_scheduled_jobs() if (store is not None and hasattr(store, "list_scheduled_jobs")) else []
            return {"jobs": jobs or [], "count": len(jobs or [])}
        if action == "create":
            prompt = str(params.get("prompt") or "").strip()
            if not prompt:
                raise ContractValidationError(4001, "prompt is required")
            jid = f"cron_{uuid.uuid4().hex[:8]}"
            rec = {"job_id": jid, "prompt": prompt, "schedule": str(params.get("schedule") or ""), "enabled": True, "created_at": time.time()}
            state.update_section("cron_jobs", lambda s: {**s, jid: rec})
            return {"ok": True, "job": rec}
        if action in ("pause", "resume", "cancel", "delete"):
            jid = str(params.get("job_id") or params.get("id") or "").strip()
            if not jid:
                raise ContractValidationError(4001, "job_id is required")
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
        safe = [{k: v for k, v in item.items() if not any(f in k.lower() for f in _SECRET_FRAGMENTS)} for item in servers.values() if isinstance(item, dict)]
        return {"ok": True, "servers": safe, "count": len(safe)}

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
        return {"ok": True, "plugins": found, "count": len(found)}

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
        cmd = str(params.get("command") or params.get("name") or "").strip().split()[0].lower()
        if not cmd.startswith("/"):
            cmd = "/" + cmd
        match = next((c for c in _SLASH_COMMANDS if c["name"] == cmd), None)
        if match is None:
            raise ContractValidationError(4004, f"Unknown command '{cmd}'")
        if method == "command.resolve":
            return {"resolved": True, "command": match}
        if cmd == "/help":
            return {"ok": True, "command": cmd, "commands": _SLASH_COMMANDS}
        if cmd == "/status":
            return {"ok": True, "command": cmd, "status": "ok", "backend": "jaeger"}
        if cmd == "/sessions":
            rows = store.list_sessions(limit=20) if store is not None else []
            return {"ok": True, "command": cmd, "count": len(rows or [])}
        return {"ok": True, "command": cmd, "handled": True}

    if method == "approval.pending":
        pending = state.get_section("pending_approvals") or {}
        items = [v for v in pending.values() if isinstance(v, dict) and not v.get("resolved")]
        return {"pending": items, "count": len(items)}

    if method == "approval.received":
        aid = str(params.get("approval_id") or params.get("id") or "").strip()
        if not aid:
            raise ContractValidationError(4001, "approval_id is required")
        state.update_section("pending_approvals", lambda s: {**s, aid: {**(s.get(aid) or {"id": aid}), "received": True, "received_at": time.time()}})
        return {"ok": True, "approval_id": aid, "received": True}

    if method in ("prompt.background", "prompt.btw"):
        sid = str(params.get("session_id") or "").strip()
        text = str(params.get("text") or params.get("prompt") or "").strip()
        if not sid or not text:
            raise ContractValidationError(4001, "session_id and text are required")
        res = authority.dispatch("prompt.submit", {"session_id": sid, "text": text}, lambda _s, _c: None, caller=caller)
        return {"ok": True, "mode": method.split(".", 1)[1], "result": res}

    if method == "message.react":
        sid = str(params.get("session_id") or "").strip()
        mid = str(params.get("message_id") or "").strip()
        emoji = str(params.get("emoji") or params.get("reaction") or "").strip()[:16]
        if not sid or not mid or not emoji:
            raise ContractValidationError(4001, "session_id, message_id, and emoji are required")
        rkey = f"{sid}:{mid}"
        updated = state.update_section("message_reactions", lambda s: {**s, rkey: sorted(set([*(s.get(rkey) or []), emoji]))})
        return {"ok": True, "session_id": sid, "message_id": mid, "reactions": updated[rkey]}

    if method == "request.answer":
        return authority.dispatch("request.respond", dict(params), lambda _s, _c: None, caller=caller)

    return None

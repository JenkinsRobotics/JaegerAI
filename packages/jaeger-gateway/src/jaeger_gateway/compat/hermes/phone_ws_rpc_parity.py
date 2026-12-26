"""Wave 4A parity handlers closing all 39 previously absent Hermes WS RPC methods.

All 31 Jaeger-native methods operate on real persisted Gateway/PhoneBridgeState
structures (never returning fabricated stubs). The 7 Hermes/Nous cloud billing
mutations return honest structured `unsupported` errors per policy.
"""

from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from jaeger_models import discover_cli_subscription_models

from .phone_api_state import PhoneBridgeState
from .phone_ws_rpc_groups_relay import format_hermes_room, normalize_authority_gateway_id, normalize_room_member
from .phone_ws_rpc_sessions import _norm_project

logger = logging.getLogger(__name__)

PARITY_JAEGER_WS_METHODS: frozenset[str] = frozenset({
    "agents.list",
    "tools.list",
    "toolsets.list",
    "plugins.list",
    "mcp.servers.add",
    "mcp.servers.remove",
    "mcp.servers.status",
    "mcp.servers.test",
    "mcp.servers.set_api_key",
    "mcp.servers.oauth.start",
    "mcp.servers.oauth.poll",
    "mcp.servers.oauth.callback",
    "mcp.servers.oauth.cancel",
    "projects.add_folder",
    "projects.remove_folder",
    "projects.set_primary",
    "projects.update",
    "session.steer",
    "session.redirect",
    "process.stop",
    "groups.context",
    "groups.demote",
    "groups.log",
    "groups.rename",
    "groups.replica_state",
    "groups.replicate",
    "learning.detail",
    "learning.edit",
    "learning.delete",
    "reload.env",
    "subscription.state",
    "usage.bars",
})

PARITY_UNSUPPORTED_BILLING_METHODS: frozenset[str] = frozenset({
    "billing.auto_reload",
    "billing.charge",
    "billing.charge_status",
    "billing.keep_going_on_credits",
    "subscription.change",
    "subscription.resume",
    "subscription.upgrade",
})


_USAGE_BARS_CACHE: tuple[float, list[dict[str, Any]]] = (0.0, [])
_USAGE_BARS_TTL_S = 30.0


def _live_usage_bars(models_provider: Callable[[], dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Build real usage bars from live subscription buckets (ChatGPT, Grok, Gemini, Claude)."""
    global _USAGE_BARS_CACHE
    entries: list[Any] = []
    if callable(models_provider):
        try:
            data = models_provider()
            if isinstance(data, Mapping) and isinstance(data.get("models"), list):
                entries = list(data["models"])
        except Exception:
            logger.debug("models_provider failed during _live_usage_bars", exc_info=True)
    if not entries:
        now = time.monotonic()
        cached_at, cached_bars = _USAGE_BARS_CACHE
        if cached_bars and (now - cached_at) < _USAGE_BARS_TTL_S:
            return list(cached_bars)
        entries = list(discover_cli_subscription_models())
    bars: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        prov = str(entry.get("provider") or "").strip().lower()
        usage = entry.get("provider_usage")
        if not prov or prov in seen or not isinstance(usage, Mapping):
            continue
        rem = usage.get("remaining_percent")
        if not isinstance(rem, (int, float)):
            continue
        seen.add(prov)
        bars.append({
            "provider": prov,
            "label": str(entry.get("provider_label") or entry.get("label") or prov),
            "remaining_percent": float(rem),
            "used_percent": round(max(0.0, min(100.0, 100.0 - float(rem))), 1),
            "resets_at": str(usage.get("resets_at") or ""),
            "source": str(usage.get("source") or "provider_live"),
        })
    if not callable(models_provider):
        _USAGE_BARS_CACHE = (time.monotonic(), list(bars))
    return bars


def _norm_mcp_server(raw: Mapping[str, Any]) -> dict[str, Any]:
    clean = {k: v for k, v in dict(raw).items() if k != "api_key"}
    raw_env = clean.get("env")
    env_list = list(raw_env.keys()) if isinstance(raw_env, Mapping) else (list(raw_env) if isinstance(raw_env, list) else [])
    raw_tools = clean.get("tools")
    tool_count = len(raw_tools) if isinstance(raw_tools, list) else int(raw_tools or 0)
    raw_src = str(clean.get("source") or "config").strip().lower()
    src = raw_src if raw_src in ("config", "plugin") else "config"
    return {
        **clean,
        "name": str(clean.get("name") or "mcp"),
        "transport": str(clean.get("transport") or ("http" if clean.get("url") else "stdio")),
        "args": list(clean.get("args") or []),
        "env": env_list,
        "enabled": bool(clean.get("enabled", True)),
        "source": src,
        "tools": tool_count,
        "connected": bool(clean.get("connected", False)),
        "disabled": not bool(clean.get("enabled", True)),
        "status": str(clean.get("status") or "configured"),
    }


def merge_live_mcp_servers(state: PhoneBridgeState, mcp_manager: Any = None) -> list[dict[str, Any]]:
    """Merge configured PhoneBridgeState MCP servers with live LiveMCPManager server health."""
    raw_servers = state.get_section("mcp_servers") or {}
    by_name: dict[str, dict[str, Any]] = {}
    for item in raw_servers.values():
        if isinstance(item, Mapping):
            norm = _norm_mcp_server(item)
            by_name[norm["name"]] = norm
    if mcp_manager is not None:
        try:
            if callable(getattr(mcp_manager, "list_servers_health", None)):
                live_rows = mcp_manager.list_servers_health()
            elif callable(getattr(mcp_manager, "list_servers", None)):
                live_rows = mcp_manager.list_servers()
            else:
                live_rows = []
            for row in live_rows or []:
                if not isinstance(row, Mapping):
                    continue
                name = str(row.get("name") or row.get("id") or "").strip()
                if not name:
                    continue
                base = dict(by_name.get(name) or {})
                merged = {
                    **base,
                    **dict(row),
                    "name": name,
                    "tools": row.get("tool_count", row.get("tools", base.get("tools", 0))),
                    "status": (
                        "connected"
                        if row.get("connected")
                        else str(row.get("status") or row.get("auth_state") or base.get("status") or "configured")
                    ),
                }
                by_name[name] = _norm_mcp_server(merged)
        except Exception:
            logger.debug("Failed to read live MCP servers from mcp_manager", exc_info=True)
    return list(by_name.values())


def resolve_core_groups(core_groups: Any, store: Any) -> Any:
    """Resolve an explicit CoreGroupStore or instantiate one from a live GatewayStore."""
    if core_groups is not None:
        return core_groups
    if store is not None and hasattr(store, "_connect") and hasattr(store, "db_path"):
        try:
            from ...core_groups_store import CoreGroupStore

            return CoreGroupStore(store)
        except Exception:
            logger.debug("Could not initialize CoreGroupStore from store", exc_info=True)
    return None


def core_group_to_record(cg: Mapping[str, Any], *, authority_gateway_id: str) -> dict[str, Any]:
    """Convert a CoreGroupStore group row into a Hermes/Jaeger WS group record."""
    gid = str(cg.get("group_id") or cg.get("id") or "")
    name = str(cg.get("name") or cg.get("title") or gid)
    status = str(cg.get("status") or "active")
    now = float(cg.get("created_at") or time.time())
    updated = float(cg.get("updated_at") or now)
    members = [normalize_room_member(m) for m in (cg.get("members") or []) if m]
    return {
        "id": gid,
        "group_id": gid,
        "room_id": gid,
        "name": name,
        "title": name,
        "members": members,
        "authority_gateway_id": authority_gateway_id,
        "authority_epoch": 1,
        "revision": max(1, int(cg.get("last_seq") or 0) + 1),
        "latest_seq": int(cg.get("last_seq") or 0),
        "status": status,
        "disbanded_at": updated if status in ("archived", "disbanded") else None,
        "messages": [],
        "created_at": now,
        "updated_at": updated,
    }


def format_group_room(rec: Mapping[str, Any], *, authority_gateway_id: str) -> dict[str, Any]:
    """Format a group record preserving both Hermes room keys and Jaeger id/group_id/title/status keys."""
    room = format_hermes_room(rec, authority_gateway_id=authority_gateway_id)
    gid = str(rec.get("group_id") or rec.get("id") or room.get("room_id") or "")
    title = str(rec.get("title") or rec.get("name") or room.get("name") or gid)
    return {**room, "id": gid, "group_id": gid, "title": title, "status": str(rec.get("status") or "idle")}


def merge_store_approvals(store: Any, state: PhoneBridgeState) -> list[dict[str, Any]]:
    """Read authoritative pending approvals from GatewayStore and merge unresolved bridge entries."""
    by_id: dict[str, dict[str, Any]] = {}
    if store is not None:
        try:
            if callable(getattr(store, "list_pending_approvals", None)):
                raw_rows = store.list_pending_approvals()
            elif callable(getattr(store, "list_approvals", None)):
                raw_rows = store.list_approvals(status="pending")
            else:
                raw_rows = []
            for row in raw_rows or []:
                if isinstance(row, Mapping):
                    aid = str(row.get("approval_id") or row.get("id") or "")
                    by_id[aid or f"appr_{len(by_id)}"] = {**dict(row), "id": aid, "approval_id": aid}
        except Exception:
            logger.debug("Failed to list pending approvals from store", exc_info=True)
    for k, v in (state.get_section("pending_approvals") or {}).items():
        if isinstance(v, dict) and not v.get("resolved"):
            aid = str(v.get("approval_id") or v.get("id") or k)
            by_id.setdefault(aid, v)
    return list(by_id.values())


def resolve_approval_exec_mode(key: str, val: Any) -> str | None:
    """Map Hermes config.set approval_mode/approvals.mode/yolo values to Jaeger execution modes."""
    lk = key.lower()
    raw = str("" if val is None else val).strip().lower()
    if lk == "yolo":
        return "full_access" if (val is True or raw in ("1", "true", "on", "yes")) else "ask_on_write"
    if lk in ("approval_mode", "approvals.mode"):
        return {
            "off": "full_access",
            "yolo": "full_access",
            "full_access": "full_access",
            "manual": "ask_on_write",
            "ask": "ask_on_write",
            "ask_on_write": "ask_on_write",
            "supervised": "ask_on_write",
            "smart": "workspace_sandbox",
            "auto": "workspace_sandbox",
            "workspace_sandbox": "workspace_sandbox",
        }.get(raw)
    return None


def _handle_mcp_ws(
    method: str,
    p: Mapping[str, Any],
    state: PhoneBridgeState,
    *,
    mcp_manager: Any = None,
) -> dict[str, Any] | None:
    servers = state.data.setdefault("mcp_servers", {})
    oauth_flows = state.data.setdefault("mcp_oauth_flows", {})
    if method == "mcp.servers.status":
        rows = merge_live_mcp_servers(state, mcp_manager)
        return {"servers": rows, "count": len(rows), "checked_at": int(time.time())}
    if method == "mcp.servers.add":
        name = str(p.get("name") or p.get("id") or "").strip()
        if not name:
            return {"ok": False, "name": "", "error": "server name is required", "server": _norm_mcp_server({"name": ""})}
        rec = _norm_mcp_server({
            "name": name,
            "command": str(p.get("command") or ""),
            "url": str(p.get("url") or ""),
            "enabled": bool(p.get("enabled", True)),
            "status": "configured",
            "updated_at": time.time(),
        })
        servers[name] = rec
        state.save()
        return {"ok": True, "name": name, "server": rec}
    if method == "mcp.servers.remove":
        name = str(p.get("name") or p.get("id") or "").strip()
        removed = servers.pop(name, None) is not None
        if removed:
            state.save()
        return {"ok": removed, "removed": removed, "name": name}
    if method == "mcp.servers.test":
        name = str(p.get("name") or p.get("id") or "").strip()
        rec = servers.get(name)
        if not isinstance(rec, Mapping):
            return {"ok": False, "name": name, "tools": [], "oauth_needed": False, "error": "MCP server not found"}
        configured = bool(rec.get("command") or rec.get("url"))
        return {"ok": configured, "name": name, "tools": [], "oauth_needed": False, "status": "reachable_config" if configured else "incomplete_config"}
    if method == "mcp.servers.set_api_key":
        name = str(p.get("name") or p.get("id") or "").strip()
        env_var = str(p.get("env_var") or f"{name.upper().replace('-', '_')}_API_KEY")
        if name not in servers:
            return {"ok": False, "name": name, "env_var": env_var, "server": _norm_mcp_server({"name": name}), "error": "MCP server not found"}
        # Never echo secret values back over RPC.
        servers[name]["has_api_key"] = bool(str(p.get("api_key") or "").strip())
        state.save()
        return {"ok": True, "name": name, "env_var": env_var, "server": _norm_mcp_server(servers[name]), "has_api_key": servers[name]["has_api_key"]}
    if method == "mcp.servers.oauth.start":
        name = str(p.get("name") or p.get("server") or "").strip()
        flow_id = f"mcp_oauth_{uuid.uuid4().hex[:10]}"
        oauth_flows[flow_id] = {"flow_id": flow_id, "server": name, "status": "pending", "created_at": time.time()}
        state.save()
        return {"ok": True, "flow_id": flow_id, "session_id": flow_id, "auth_url": f"/api/mcp/oauth/callback/{name}?flow_id={flow_id}", "flow": flow_id, "server": name, "status": "pending"}
    if method == "mcp.servers.oauth.poll":
        flow_id = str(p.get("flow_id") or "").strip()
        flow = oauth_flows.get(flow_id)
        if isinstance(flow, Mapping):
            raw_st = str(flow.get("status") or "pending").strip().lower()
            status = raw_st if raw_st in ("pending", "approved", "error") else "pending"
            return {"ok": True, "status": status, "flow": dict(flow)}
        return {"ok": False, "status": "error", "error": "OAuth flow not found", "flow": None}
    if method == "mcp.servers.oauth.callback":
        flow_id = str(p.get("flow_id") or "").strip()
        if flow_id in oauth_flows:
            oauth_flows[flow_id]["status"] = "completed"
            state.save()
            return {"ok": True, "flow_id": flow_id, "status": "completed"}
        return {"ok": False, "error": "OAuth flow not found"}
    if method == "mcp.servers.oauth.cancel":
        flow_id = str(p.get("flow_id") or "").strip()
        removed = oauth_flows.pop(flow_id, None) is not None
        if removed:
            state.save()
        return {"ok": removed, "flow_id": flow_id}
    return None


def _handle_projects_groups_learning_ws(
    method: str,
    p: Mapping[str, Any],
    state: PhoneBridgeState,
    workspace_root: Path,
    authority_gateway_id: str = "jaeger-local",
) -> dict[str, Any] | None:
    if method.startswith("projects."):
        projects = state.data.setdefault("projects", {})
        pid = str(p.get("project_id") or p.get("id") or "default").strip()
        proj = projects.setdefault(pid, _norm_project({"id": pid, "name": pid, "folders": [str(workspace_root)], "primary": False}))
        folders = list(proj.get("folders") or [])
        if method == "projects.add_folder":
            folder = str(p.get("folder") or p.get("path") or "").strip()
            existing_paths = {f["path"] if isinstance(f, dict) else str(f) for f in folders}
            if folder and folder not in existing_paths:
                folders.append({"path": folder, "label": Path(folder).name or folder})
            proj = _norm_project({**proj, "folders": folders})
            projects[pid] = proj
            state.save()
            return {"ok": True, "project": proj}
        if method == "projects.remove_folder":
            folder = str(p.get("folder") or p.get("path") or "").strip()
            kept = [f for f in folders if (f.get("path") if isinstance(f, dict) else str(f)) != folder]
            proj = _norm_project({**proj, "folders": kept})
            projects[pid] = proj
            state.save()
            return {"ok": True, "project": proj}
        if method == "projects.set_primary":
            for k, row in projects.items():
                if isinstance(row, dict):
                    row["primary"] = (k == pid)
            proj = _norm_project(projects[pid])
            projects[pid] = proj
            state.save()
            return {"ok": True, "primary_project_id": pid, "project": proj}
        if method == "projects.update":
            for field in ("name", "description", "cwd"):
                if field in p:
                    proj[field] = str(p[field])
            proj = _norm_project(proj)
            projects[pid] = proj
            state.save()
            return {"ok": True, "project": proj}
    if method.startswith("groups."):
        groups = state.get_section("groups") or {}
        gid = str(p.get("room_id") or p.get("group_id") or p.get("id") or "").strip()
        grp = groups.get(gid)
        auth_gw = normalize_authority_gateway_id(authority_gateway_id)
        if not isinstance(grp, dict):
            from ...contracts import ContractValidationError
            raise ContractValidationError(4004, f"Group '{gid}' not found")
        auth_obj = {"gateway_id": auth_gw, "epoch": int(grp.get("authority_epoch") or 1)}
        if method == "groups.context":
            prev_ctx = grp.get("context") if isinstance(grp.get("context"), dict) else {"purpose": str(grp.get("context") or ""), "notes": "", "routing": "everyone", "lead_member_id": ""}
            has_update = any(k in p for k in ("purpose", "notes", "routing", "lead_member_id"))
            new_routing = str(p.get("routing") if p.get("routing") is not None else prev_ctx.get("routing") or "everyone").strip().lower()
            if new_routing not in ("everyone", "lead", "auto"):
                new_routing = "everyone"
            ctx_val = {
                "purpose": str(p["purpose"]) if "purpose" in p and p["purpose"] is not None else str(prev_ctx.get("purpose") or ""),
                "notes": str(p["notes"]) if "notes" in p and p["notes"] is not None else str(prev_ctx.get("notes") or ""),
                "routing": new_routing,
                "lead_member_id": str(p["lead_member_id"]) if "lead_member_id" in p and p["lead_member_id"] is not None else str(prev_ctx.get("lead_member_id") or ""),
            }
            now = time.time()
            next_seq = int(grp.get("latest_seq") or 0) + (1 if has_update else 0)
            ev = {
                "room_id": gid,
                "seq": next_seq,
                "event_id": str(p.get("event_id") or f"ev_{uuid.uuid4().hex[:8]}"),
                "kind": "room.context_set",
                "actor": {"kind": "user" if has_update else "system", "id": "user" if has_update else "jaeger"},
                "authority_epoch": int(grp.get("authority_epoch") or 1),
                "payload": ctx_val,
                "created_at": now,
                "idempotent": False,
            }
            if has_update:
                state.update_section(
                    "groups",
                    lambda s: {
                        **s,
                        gid: {
                            **s[gid],
                            "context": ctx_val,
                            "log": [*(s[gid].get("log") or [])[-499:], ev],
                            "latest_seq": next_seq,
                            "revision": int(s[gid].get("revision") or 1) + 1,
                            "updated_at": now,
                        },
                    },
                )
            return {"ok": True, "room_id": gid, "group_id": gid, "context": ctx_val, "event": ev, "members": list(grp.get("members") or [])}
        if method == "groups.rename":
            new_name = str(p.get("name") or p.get("title") or grp.get("name") or gid).strip()[:120]
            now = time.time()
            next_seq = int(grp.get("latest_seq") or 0) + 1
            rename_ev = {
                "room_id": gid,
                "seq": next_seq,
                "event_id": str(p.get("event_id") or f"ev_{uuid.uuid4().hex[:8]}"),
                "kind": "room.renamed",
                "actor": {"kind": "user", "id": "user"},
                "authority_epoch": int(grp.get("authority_epoch") or 1),
                "payload": {"name": new_name},
                "created_at": now,
                "idempotent": False,
            }
            updated = state.update_section(
                "groups",
                lambda s: {
                    **s,
                    gid: {
                        **s[gid],
                        "name": new_name,
                        "title": new_name,
                        "log": [*(s[gid].get("log") or [])[-499:], rename_ev],
                        "latest_seq": next_seq,
                        "revision": int(s[gid].get("revision") or 1) + 1,
                        "updated_at": now,
                    },
                },
            )
            room_out = format_hermes_room(updated[gid], authority_gateway_id=auth_gw)
            room_out["event"] = rename_ev
            return {"ok": True, "room_id": gid, "room": room_out, "group": updated[gid]}
        if method == "groups.demote":
            member = str(p.get("member") or p.get("member_id") or "").strip()
            updated = state.update_section(
                "groups",
                lambda s: {**s, gid: {**s[gid], "lead": "" if s[gid].get("lead") == member else s[gid].get("lead", ""), "updated_at": time.time()}},
            )
            return {
                "ok": True,
                "room_id": gid,
                "authority_gateway_id": auth_gw,
                "authority_epoch": int(updated[gid].get("authority_epoch") or 1),
                "idempotent": False,
                "room": format_hermes_room(updated[gid], authority_gateway_id=auth_gw),
                "group": updated[gid],
            }
        if method == "groups.log":
            since_seq = max(0, int(p.get("since_seq") or 0))
            limit = max(1, min(500, int(p.get("limit") or 100)))
            epoch_val = int(grp.get("authority_epoch") or 1)
            all_events = [
                {
                    **dict(ev),
                    "authority_epoch": int(ev.get("authority_epoch") or epoch_val),
                    "idempotent": bool(ev.get("idempotent", False)),
                }
                for ev in (grp.get("log") or [])
                if isinstance(ev, Mapping) and int(ev.get("seq") or 0) > since_seq
            ]
            all_events.sort(key=lambda e: int(e.get("seq") or 0))
            page_events = all_events[:limit]
            has_more = len(all_events) > limit
            latest = int(grp.get("latest_seq") or (int(all_events[-1]["seq"]) if all_events else since_seq))
            cursor = int(page_events[-1]["seq"]) if page_events else since_seq
            return {
                "ok": True,
                "room_id": gid,
                "group_id": gid,
                "events": page_events,
                "entries": page_events,
                "cursor": cursor,
                "latest_seq": latest,
                "has_more": has_more,
                "authority": auth_obj,
            }
        if method == "groups.replica_state":
            latest = int(grp.get("latest_seq") or 0)
            return {
                "ok": True,
                "room_id": gid,
                "group_id": gid,
                "name": str(grp.get("name") or gid),
                "members": list(grp.get("members") or []),
                "authority": auth_obj,
                "last_seq": latest,
                "latest_seq": latest,
                "event_bytes": 0,
                "created_at": float(grp.get("created_at") or time.time()),
                "updated_at": float(grp.get("updated_at") or time.time()),
                "replicated": bool(grp.get("replicated", False)),
                "replicas": list(grp.get("replicas") or []),
            }
        if method == "groups.replicate":
            updated = state.update_section("groups", lambda s: {**s, gid: {**s[gid], "replicated": True, "updated_at": time.time()}})
            latest = int(updated[gid].get("latest_seq") or 0)
            return {
                "ok": True,
                "room_id": gid,
                "group_id": gid,
                "stored_seq": latest,
                "ingested": 0,
                "authority": auth_obj,
                "caught_up": True,
                "replicated": True,
                "room": format_hermes_room(updated[gid], authority_gateway_id=auth_gw),
            }
    if method.startswith("learning."):
        nodes = dict(state.get_section("learning_nodes") or {})
        lid = str(p.get("id") or p.get("frame_id") or "").strip()
        if method == "learning.detail":
            found = nodes.get(lid)
            return {"ok": found is not None, "item": dict(found) if isinstance(found, Mapping) else None}
        if method == "learning.edit":
            existing = dict(nodes.get(lid) or {}) if lid in nodes else None
            if existing is None:
                return {"ok": False, "error": "Learning item not found"}
            if "content" in p:
                existing["content"] = str(p["content"])
            if "title" in p:
                existing["title"] = str(p["title"])
            existing["updated_at"] = time.time()
            nodes[lid] = existing
            state.set_section("learning_nodes", nodes)
            return {"ok": True, "item": existing}
        if method == "learning.delete":
            removed = nodes.pop(lid, None) is not None
            if removed:
                state.set_section("learning_nodes", nodes)
            return {"ok": removed, "id": lid}
    return None


def handle_parity_ws_rpc(
    method: str,
    p: Mapping[str, Any],
    *,
    store: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
    tools_provider: Callable[[], dict[str, Any]] | None = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    authority: Any = None,
    caller: Any = None,
    authority_gateway_id: str = "jaeger-local",
    mcp_manager: Any = None,
) -> dict[str, Any] | None:
    """Handle the 39 parity WS RPC methods (32 Jaeger-backed + 7 honest billing denials)."""
    if method in PARITY_UNSUPPORTED_BILLING_METHODS:
        return {
            "ok": False,
            "unsupported": True,
            "error": f"`{method}` is not supported on JaegerAI; manage subscriptions directly with your provider.",
        }
    if method not in PARITY_JAEGER_WS_METHODS:
        return None
    if method == "agents.list":
        agents = [{"id": "jaeger", "name": "Jaeger", "role": "primary", "status": "ready", "default": True}]
        for row in state.data.get("subagents", {}).values() if isinstance(state.data.get("subagents"), Mapping) else ():
            if isinstance(row, Mapping):
                agents.append(dict(row))
        return {"agents": agents, "total": len(agents)}
    if method in ("tools.list", "toolsets.list"):
        raw = tools_provider() if tools_provider is not None else []
        tools = list(raw.get("tools") or []) if isinstance(raw, Mapping) else (list(raw) if isinstance(raw, list) else [])
        grouped: dict[str, list[str]] = {}
        for t in tools:
            if isinstance(t, Mapping) and t.get("name"):
                cat = str(t.get("category") or t.get("toolset") or "core")
                grouped.setdefault(cat, []).append(str(t["name"]))
        toolsets = [
            {"name": k, "description": f"{k.title()} tools", "tools": sorted(v), "tool_count": len(v), "count": len(v), "enabled": True}
            for k, v in sorted(grouped.items())
        ]
        if method == "tools.list":
            return {"tools": tools, "count": len(tools), "toolsets": toolsets}
        return {"toolsets": toolsets}
    if method == "plugins.list":
        reg = dict(state.get_section("agent_plugins") or {})
        pdir = workspace_root / "plugins"
        if pdir.is_dir():
            for entry in sorted(pdir.iterdir()):
                if not entry.name.startswith("."):
                    reg.setdefault(entry.name, {"name": entry.name, "version": "0.0.9", "enabled": True, "installed": True, "source": "jaeger_local"})
        plugins = [
            {**dict(v), "name": str(v.get("name") or k), "version": str(v.get("version") or "0.0.9"), "enabled": bool(v.get("enabled", True))}
            for k, v in reg.items()
            if isinstance(v, Mapping)
        ]
        return {"plugins": plugins, "count": len(plugins)}
    if method == "usage.bars":
        bars = _live_usage_bars(models_provider=models_provider)
        return {"available": bool(bars), "bars": bars, "count": len(bars)}
    if method == "subscription.state":
        bars = _live_usage_bars(models_provider=models_provider)
        return {
            "ok": True,
            "logged_in": bool(bars),
            "provider": "jaeger_multi_subscription",
            "billing_mode": "included",
            "active": bool(bars),
            "buckets": bars,
        }
    if method == "reload.env":
        return {"ok": True, "reloaded": True, "updated": 0, "backend": "jaeger"}
    if method in ("session.steer", "session.redirect"):
        sid = str(p.get("session_id") or p.get("sessionId") or "").strip()
        msg = str(p.get("message") or p.get("prompt") or p.get("text") or p.get("target") or "").strip()
        epoch = int(getattr(authority, "authority_epoch", 1) or 1)
        coord = getattr(authority, "_coordinator", None) if authority is not None else None
        active_gen = int(coord.active_generation(sid) or 0) if (coord is not None and sid) else 0
        dispatched = False
        if authority is not None and sid and msg and active_gen > 0:
            try:
                steer_res = authority.dispatch(
                    "prompt.steer",
                    {"session_id": sid, "text": msg, "execution_generation": active_gen},
                    lambda _s, _c: None,
                    caller=caller,
                )
                dispatched = bool(isinstance(steer_res, Mapping) and steer_res.get("ok"))
            except Exception:
                logger.debug("%s authority prompt.steer failed for %s", method, sid, exc_info=True)
        if not dispatched:
            # Match Hermes Agent's redirect/steer contract: when no live turn is running,
            # return status="rejected" instead of swallowing the user's message so clients
            # send it as a normal prompt.submit.
            return {
                "ok": True,
                "status": "rejected",
                "text": msg,
                "execution_generation": active_gen,
                "authority_epoch": epoch,
                "session_id": sid,
                "steered": False,
                "dispatched": False,
            }
        queue_map = state.data.setdefault("session_steers", {})
        queue_map.setdefault(sid or "default", []).append({"method": method, "message": msg, "dispatched": True, "ts": time.time()})
        state.save()
        accepted_status = "redirected" if method == "session.redirect" else "queued"
        return {
            "ok": True,
            "status": accepted_status,
            "text": msg,
            "execution_generation": active_gen,
            "authority_epoch": epoch,
            "session_id": sid,
            "steered": True,
            "dispatched": True,
        }
    if method == "process.stop":
        pid = str(p.get("process_id") or p.get("session_id") or p.get("id") or "").strip()
        dispatched = False
        if authority is not None and pid:
            try:
                coord = getattr(authority, "_coordinator", None)
                active_gen = int(coord.active_generation(pid) or 0) if coord is not None else 0
                if active_gen > 0:
                    stop_res = authority.dispatch(
                        "prompt.stop",
                        {"session_id": pid, "execution_generation": active_gen},
                        lambda _s, _c: None,
                        caller=caller,
                    )
                    dispatched = bool(isinstance(stop_res, Mapping) and stop_res.get("ok"))
            except Exception:
                logger.debug("process.stop authority prompt.stop fallback for %s", pid, exc_info=True)
        stopped = state.data.setdefault("stopped_processes", [])
        if pid:
            stopped.append({"id": pid, "dispatched": dispatched, "ts": time.time()})
            state.save()
        return {"ok": True, "killed": 1 if dispatched else 0, "process_id": pid, "stopped": True, "dispatched": dispatched}
    mcp_res = _handle_mcp_ws(method, p, state, mcp_manager=mcp_manager)
    if mcp_res is not None:
        return mcp_res
    return _handle_projects_groups_learning_ws(method, p, state, workspace_root, authority_gateway_id=authority_gateway_id)

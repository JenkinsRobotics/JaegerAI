"""Tools, cron, MCP, and plugin WS RPC handlers split out of phone_ws_rpc_groups_ops."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ...contracts import ContractValidationError
from .phone_api_state import PhoneBridgeState

_SECRET_FRAGMENTS = ("token", "secret", "key", "password", "auth", "cookie")


def handle_ops_config_skills_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    state: PhoneBridgeState,
    workspace_root: Path,
    execution_mode_setter: Callable[..., Any] | None = None,
    runtime: Any = None,
    check_safe_key: Callable[[str], None],
    resolve_approval_exec_mode: Callable[[str, Any], str | None],
) -> dict[str, Any] | None:
    import logging

    log = logging.getLogger(__name__)
    if method == "config.show":
        overrides = state.get_section("config_overrides") or {}
        safe_overrides = {k: v for k, v in overrides.items() if not any(f in k.lower() for f in _SECRET_FRAGMENTS)}
        if runtime is not None:
            em_obj = getattr(runtime, "_autonomy_mode", None)
            em_str = str(getattr(em_obj, "value", em_obj) or "").strip().lower()
            if em_str:
                from ...routes_nexus_v1 import autonomy_to_approval_mode

                safe_overrides["autonomy_mode"] = em_str
                safe_overrides["approval_mode"] = autonomy_to_approval_mode(em_str)
            routing_obj = getattr(runtime, "routing", None)
            if routing_obj is not None and hasattr(routing_obj, "load"):
                try:
                    safe_overrides["reasoning_effort"] = str(routing_obj.load().reasoning_effort or "medium")
                except Exception:  # noqa: BLE001
                    log.debug("Could not load reasoning_effort in config.show", exc_info=True)
        return {"version": "0.0.9", "backend": "jaeger", "workspace": str(workspace_root), "overrides": safe_overrides}

    if method == "config.set":
        key = str(params.get("key") or "").strip()
        if not key:
            raise ContractValidationError(4001, "config key is required")
        check_safe_key(key)
        val = params.get("value")
        state.update_section("config_overrides", lambda s: {**s, key: val})
        out: dict[str, Any] = {"ok": True, "key": key, "value": val}
        exec_mode = resolve_approval_exec_mode(key, val)
        if exec_mode and callable(execution_mode_setter):
            try:
                mode_res = execution_mode_setter(mode=exec_mode)
                out["autonomy_mode"] = str(mode_res.get("autonomy_mode") or exec_mode) if isinstance(mode_res, Mapping) else exec_mode
            except Exception as exc:
                log.warning("execution_mode_setter failed for %s=%r: %s", key, val, exc, exc_info=True)
                raise ContractValidationError(4003, f"Could not apply {key}: {exc}") from exc
        return out

    if method in ("skills.manage", "skills.reload"):
        skills_dir = workspace_root / "skills"
        found_set = {p.name for p in skills_dir.iterdir() if p.is_dir() or p.suffix == ".md"} if skills_dir.exists() else set()
        if runtime is not None and hasattr(runtime, "_discover_skills"):
            try:
                for sk in runtime._discover_skills() or ():
                    if isinstance(sk, Mapping) and sk.get("name"):
                        found_set.add(str(sk["name"]))
            except Exception:  # noqa: BLE001
                log.debug("Could not discover runtime skills in %s", method, exc_info=True)
        found = sorted(found_set)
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

    return None


def handle_tools_cron_plugin_ws_rpc(
    method: str,
    params: dict[str, Any],
    *,
    store: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
    tools_provider: Callable[[], Any] | None,
    check_safe_key: Callable[[str], None],
) -> dict[str, Any] | None:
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
            check_safe_key(str(k))
        enabled = bool(params.get("enabled", True))
        updated = state.update_section(
            "toolset_config",
            lambda s: {**s, toolset: {**(s.get(toolset) or {}), "enabled": enabled, "updated_at": time.time()}},
        )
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
        return _handle_cron_manage(params, store=store, state=state)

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

    return None


def handle_groups_list_and_create(
    method: str,
    params: Mapping[str, Any],
    *,
    state: PhoneBridgeState,
    authority_gateway_id: str,
    cg_store: Any,
    core_group_to_record: Callable[..., dict[str, Any]],
    format_group_room: Callable[..., dict[str, Any]],
    normalize_room_member: Callable[[Any], dict[str, Any]],
) -> dict[str, Any] | None:
    import logging

    log = logging.getLogger(__name__)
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
                log.debug("Failed to list groups from CoreGroupStore", exc_info=True)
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
                log.debug("Failed to persist group %s to CoreGroupStore", gid, exc_info=True)
        state.update_section("groups", lambda s: {**s, rec["id"]: rec})
        return {"ok": True, "room": format_group_room(rec, authority_gateway_id=authority_gateway_id), "group": rec}
    return None


def handle_react_and_request_answer(
    method: str,
    params: Mapping[str, Any],
    *,
    state: PhoneBridgeState,
    authority: Any,
    caller: Any,
) -> dict[str, Any] | None:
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


def _handle_cron_manage(params: dict[str, Any], *, store: Any, state: PhoneBridgeState) -> dict[str, Any]:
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
            from ...dispatch import resolve_dispatch_session_id

            default_dispatch = resolve_dispatch_session_id(store)
            sid = str(params.get("session_id") or "").strip()
            if not sid and hasattr(store, "list_sessions"):
                existing = store.list_sessions(limit=1)
                sid = str(existing[0]["session_id"]) if existing else default_dispatch
            rec_spec = {"cron_expr": sched} if len(sched.split()) == 5 else None
            try:
                created = store.create_scheduled_job(
                    session_id=sid or default_dispatch,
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

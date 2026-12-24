"""MCP server configuration, live reload, and OAuth token lifecycle."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from jaeger_mcp import (
    MCPServerConfig,
    MCPToolPolicy,
    build_preset_config,
    list_mcp_presets,
    load_mcp_server_configs,
    remove_mcp_server_config,
    save_mcp_server_config,
    search_mcp_presets,
)

from .tool_dispatcher import invalidate_session_tool_registries


def upsert_mcp_server(rt: Any, spec: Mapping[str, Any], *, connect: bool = True) -> list[dict[str, Any]]:
    preset_id = str(spec.get("preset") or spec.get("preset_id") or "").strip()
    account_label = str(spec.get("account_label") or "").strip()
    has_instructions = "instructions" in spec
    instructions = str(spec.get("instructions") or "").strip() if has_instructions else None
    if preset_id:
        cfg = build_preset_config(
            preset_id,
            url=str(spec["url"]).strip() if spec.get("url") else None,
            bearer_token=str(spec.get("bearer_token") or "") or None,
            command=str(spec["command"]).strip() if spec.get("command") else None,
            args=list(spec["args"]) if isinstance(spec.get("args"), list) else None,
            headers={str(k): str(v) for k, v in (spec.get("headers") or {}).items()} or None,
            name=str(spec.get("name") or "").strip() or None,
            transport=str(spec.get("transport") or "").strip() or None,
            timeout_s=float(spec.get("timeout_s") or 30.0),
            account_label=account_label or None,
            instructions=instructions,
        )
    else:
        name = str(spec.get("name") or "").strip()
        if not name:
            raise ValueError("MCP server name is required")
        url = str(spec.get("url") or "").strip()
        cmd = str(spec.get("command") or "").strip()
        transport = str(spec.get("transport") or ("streamable_http" if url else "stdio")).strip().lower()
        headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()}
        tok = str(spec.get("bearer_token") or "").strip()
        if tok and "Authorization" not in headers:
            headers["Authorization"] = tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"
        cfg = MCPServerConfig(
            name=name,
            transport=transport,
            command=cmd,
            args=tuple(str(a) for a in (spec.get("args") or ())),
            env={str(k): str(v) for k, v in (spec.get("env") or {}).items()},
            url=url,
            headers=headers,
            timeout_s=float(spec.get("timeout_s") or 30.0),
            enabled=bool(spec.get("enabled", True)),
            sandbox_workspace=str(spec.get("sandbox_workspace") or ""),
            account_label=account_label,
            instructions=instructions or "",
        )
    if "enabled" in spec:
        if not isinstance(spec["enabled"], bool):
            raise ValueError("MCP enabled must be a boolean")
        cfg = replace(cfg, enabled=spec["enabled"])
    configs = save_mcp_server_config(rt._mcp_config_path, cfg)
    if connect and cfg.enabled:
        res = rt.mcp.reload(configs, registry=rt.tools)
    else:
        res = rt.mcp.configure(configs)
    invalidate_session_tool_registries(rt)
    return res


def patch_mcp_server(
    rt: Any, name: str, spec: Mapping[str, Any], *, connect: bool = False
) -> list[dict[str, Any]]:
    """Update per-connector instructions, account_label, or enabled on an existing MCP server."""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("MCP server name is required")
    existing = next(
        (c for c in load_mcp_server_configs(rt._mcp_config_path, include_disabled=True) if c.name == clean_name),
        None,
    )
    if existing is None:
        raise KeyError(f"Unknown MCP server: {clean_name!r}")
    updates: dict[str, Any] = {}
    if "instructions" in spec:
        if spec["instructions"] is not None and not isinstance(spec["instructions"], str):
            raise ValueError("MCP instructions must be a string")
        updates["instructions"] = str(spec["instructions"] or "").strip()
    if "account_label" in spec:
        if spec["account_label"] is not None and not isinstance(spec["account_label"], str):
            raise ValueError("MCP account_label must be a string")
        updates["account_label"] = str(spec["account_label"] or "").strip()
    if "enabled" in spec:
        if not isinstance(spec["enabled"], bool):
            raise ValueError("MCP enabled must be a boolean")
        updates["enabled"] = spec["enabled"]
    cfg = replace(existing, **updates) if updates else existing
    configs = save_mcp_server_config(rt._mcp_config_path, cfg)
    if connect and cfg.enabled:
        res = rt.mcp.reload(configs, registry=rt.tools)
    else:
        res = rt.mcp.configure(configs)
    invalidate_session_tool_registries(rt)
    return res


def on_mcp_oauth_token_ready(rt: Any, record: Any) -> None:
    existing = next(
        (c for c in load_mcp_server_configs(rt._mcp_config_path, include_disabled=True) if c.name == record.server_name),
        None,
    )
    cfg = MCPServerConfig(
        name=record.server_name,
        transport="streamable_http",
        url=record.mcp_url,
        headers={"Authorization": f"{record.token_type or 'Bearer'} {record.access_token}"},
        timeout_s=existing.timeout_s if existing is not None else 30.0,
        enabled=True,
        account_label=existing.account_label if existing is not None else "",
        instructions=existing.instructions if existing is not None else "",
        preset_id=existing.preset_id if existing is not None else "",
    )
    configs = save_mcp_server_config(rt._mcp_config_path, cfg)
    rt.mcp.reload(configs, registry=rt.tools)
    invalidate_session_tool_registries(rt)


def mcp_oauth_start(rt: Any, body: Mapping[str, Any]) -> dict[str, Any]:
    name = str(body.get("name") or "").strip()
    url = str(body.get("url") or "").strip()
    if name and not url:
        existing = next((c for c in load_mcp_server_configs(rt._mcp_config_path) if c.name == name), None)
        if existing is not None and existing.url:
            url = existing.url
    if not name or not url:
        return {"ok": False, "error": "Both 'name' and 'url' are required to start MCP OAuth."}
    return rt.mcp_oauth.start_flow(
        server_name=name,
        mcp_url=url,
        scope=str(body.get("scope") or "").strip(),
        client_id=str(body.get("client_id") or "").strip(),
        client_secret=str(body.get("client_secret") or "").strip(),
        client_name=f"{rt.identity.get().ai_name or 'Jaeger AI'}",
        open_browser=bool(body.get("open_browser", True)),
    )


def mcp_oauth_status(rt: Any, *, flow_id: str = "") -> dict[str, Any]:
    if flow_id:
        flow = rt.mcp_oauth.get_flow_status(flow_id)
        return {
            "ok": flow is not None,
            "flow": flow,
            "tokens": rt.mcp_oauth.store.list_public(),
            "servers": rt.mcp.list_servers_health(),
        }
    return {
        "ok": True,
        "flows": rt.mcp_oauth.list_flows(),
        "tokens": rt.mcp_oauth.store.list_public(),
        "servers": rt.mcp.list_servers_health(),
    }


def mcp_oauth_refresh(rt: Any, name: str) -> dict[str, Any]:
    clean = name.strip()
    if not clean:
        return {"ok": False, "error": "Server name is required for oauth_refresh."}
    rec = rt.mcp_oauth.ensure_valid_token(clean, force_refresh=True)
    if rec is None:
        return {"ok": False, "error": f"No OAuth credentials saved for '{clean}'. Run oauth_start first."}
    return {
        "ok": True,
        "oauth": rec.to_public_dict(),
        "servers": rt.mcp.list_servers_health(),
    }


def mcp_oauth_complete(rt: Any, body: Mapping[str, Any]) -> dict[str, Any]:
    flow_id = str(body.get("flow_id") or "").strip()
    callback_url = str(body.get("callback_url") or "").strip()
    res = rt.mcp_oauth.complete_callback_url(flow_id=flow_id, callback_url=callback_url)
    return {
        **res,
        "tokens": rt.mcp_oauth.store.list_public(),
        "servers": rt.mcp.list_servers_health(),
    }


def mcp_oauth_clear(rt: Any, name: str) -> dict[str, Any]:
    clean = str(name or "").strip()
    if not clean:
        return {"ok": False, "error": "Server name is required for oauth_clear."}
    cleared = bool(rt.mcp_oauth.store.delete(clean))
    configs = load_mcp_server_configs(rt._mcp_config_path, include_disabled=True)
    existing = next((c for c in configs if c.name == clean), None)
    if existing is not None:
        new_headers = {k: v for k, v in existing.headers.items() if k.lower() != "authorization"}
        if len(new_headers) != len(existing.headers):
            cfg = replace(existing, headers=new_headers)
            configs = save_mcp_server_config(rt._mcp_config_path, cfg)
            rt.mcp.configure(configs)
            invalidate_session_tool_registries(rt)
    return {
        "ok": True,
        "name": clean,
        "cleared": cleared,
        "tokens": rt.mcp_oauth.store.list_public(),
        "servers": rt.mcp.list_servers_health(),
    }


def list_mcp_server_tools(rt: Any, name: str) -> dict[str, Any]:
    clean = str(name or "").strip()
    configs = load_mcp_server_configs(rt._mcp_config_path, include_disabled=True)
    existing = next((c for c in configs if c.name == clean), None)
    if existing is None:
        raise KeyError(f"MCP server '{clean}' not found")
    return {
        "ok": True,
        "server": existing.name,
        "policy": existing.tool_policy.to_dict(),
        "tools": rt.mcp.list_server_tools(existing.name, cfg_override=existing),
    }


def patch_mcp_tool_policy(
    rt: Any,
    name: str,
    body: Mapping[str, Any],
    *,
    connect: bool = False,
) -> dict[str, Any]:
    clean = str(name or "").strip()
    configs = load_mcp_server_configs(rt._mcp_config_path, include_disabled=True)
    existing = next((c for c in configs if c.name == clean), None)
    if existing is None:
        raise KeyError(f"MCP server '{clean}' not found")
    policy = existing.tool_policy
    policy_keys = ("include", "exclude", "read_only", "max_tools", "max", "gated")
    if any(k in body for k in policy_keys):
        merged = dict(policy.to_dict())
        for k in policy_keys:
            if k in body:
                merged[k] = body[k]
        if "max_tools" in merged and "max" not in body:
            merged["max"] = merged.pop("max_tools")
        policy = MCPToolPolicy.from_dict(merged)
    if "permissions" in body:
        perms = body["permissions"]
        if not isinstance(perms, Mapping):
            raise ValueError("permissions must be an object mapping tool names to allow, ask, or block.")
        policy = policy.with_tool_permissions(perms)
    cfg = replace(existing, tool_policy=policy)
    configs = save_mcp_server_config(rt._mcp_config_path, cfg)
    if connect and cfg.enabled:
        servers = rt.mcp.reload(configs, registry=rt.tools)
    else:
        servers = rt.mcp.configure(configs)
    invalidate_session_tool_registries(rt)
    return {
        "ok": True,
        "server": cfg.name,
        "policy": cfg.tool_policy.to_dict(),
        "tools": rt.mcp.list_server_tools(cfg.name, cfg_override=cfg),
        "servers": servers,
    }


def delete_mcp_server(rt: Any, name: str) -> list[dict[str, Any]]:
    rt.mcp_oauth.store.delete(name)
    configs = remove_mcp_server_config(rt._mcp_config_path, name)
    res = rt.mcp.configure(configs)
    invalidate_session_tool_registries(rt)
    return res


def is_mcp_globally_enabled(state_dir: Path | None) -> bool:
    if state_dir is None:
        return True
    policy_path = Path(state_dir) / "mcp_policy.json"
    if not policy_path.is_file():
        return True
    try:
        raw = json.loads(policy_path.read_text(encoding="utf-8"))
        if isinstance(raw, Mapping) and "enabled" in raw:
            return bool(raw["enabled"])
    except (OSError, ValueError):
        return True
    return True


def set_mcp_globally_enabled(rt: Any, enabled: bool) -> bool:
    state_dir = Path(getattr(rt, "state_dir", Path.home() / ".jaeger"))
    policy_path = state_dir / "mcp_policy.json"
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=policy_path.parent, delete=False, mode="w", encoding="utf-8") as fp:
        json.dump({"enabled": bool(enabled)}, fp, indent=2)
        fp.write("\n")
        tmp = fp.name
    os.replace(tmp, policy_path)
    mcp_mgr = getattr(rt, "mcp", None)
    mcp_cfg = getattr(rt, "_mcp_config_path", None)
    if mcp_mgr is not None and hasattr(mcp_mgr, "reload") and mcp_cfg is not None:
        reload_mcp_servers(rt)
    return bool(enabled)


def reload_mcp_servers(rt: Any) -> list[dict[str, Any]]:
    state_dir = getattr(rt, "state_dir", None)
    configs = (
        load_mcp_server_configs(rt._mcp_config_path)
        if is_mcp_globally_enabled(state_dir)
        else []
    )
    res = rt.mcp.reload(configs, registry=rt.tools)
    invalidate_session_tool_registries(rt)
    return res


def mcp_manage_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "status").strip().lower()
    if action == "status":
        return {"ok": True, "servers": rt.mcp.list_servers_health(), "oauth_tokens": rt.mcp_oauth.store.list_public()}
    if action == "presets":
        q = str(args.get("q") or args.get("query") or "").strip()
        cat = str(args.get("category") or "").strip()
        presets = search_mcp_presets(q, category=cat) if (q or cat) else list_mcp_presets()
        return {"ok": True, "presets": presets, "count": len(presets)}
    if action == "patch":
        name = str(args.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "Server name is required for patch."}
        connect = bool(args.get("connect", False))
        return {"ok": True, "servers": patch_mcp_server(rt, name, args, connect=connect)}
    if action == "instructions":
        return {"ok": True, "instructions": rt.mcp.connector_instructions()}
    if action == "reload":
        return {"ok": True, "servers": reload_mcp_servers(rt)}
    if action == "delete":
        name = str(args.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "Server name is required for delete."}
        return {"ok": True, "servers": delete_mcp_server(rt, name)}
    if action == "upsert":
        connect = bool(args.get("connect", True))
        servers = upsert_mcp_server(rt, args, connect=connect)
        return {"ok": True, "servers": servers}
    if action == "oauth_start":
        return mcp_oauth_start(rt, args)
    if action == "oauth_status":
        return mcp_oauth_status(rt, flow_id=str(args.get("flow_id") or "").strip())
    if action == "oauth_refresh":
        return mcp_oauth_refresh(rt, str(args.get("name") or "").strip())
    if action == "list_resources":
        name = str(args.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "Server name is required for list_resources."}
        return rt.mcp.list_resources(name)
    if action == "read_resource":
        name = str(args.get("name") or "").strip()
        uri = str(args.get("uri") or "").strip()
        if not name or not uri:
            return {"ok": False, "error": "Server name and uri are required for read_resource."}
        return rt.mcp.read_resource(name, uri)
    if action == "list_prompts":
        name = str(args.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "Server name is required for list_prompts."}
        return rt.mcp.list_prompts(name)
    if action == "get_prompt":
        name = str(args.get("name") or "").strip()
        prompt_name = str(args.get("prompt_name") or "").strip()
        if not name or not prompt_name:
            return {"ok": False, "error": "Server name and prompt_name are required for get_prompt."}
        pargs = args.get("arguments")
        return rt.mcp.get_prompt(name, prompt_name, pargs if isinstance(pargs, Mapping) else None)
    return {"ok": False, "error": f"Unsupported mcp_manage action: {action!r}"}

"""Authorized Gateway agent tools for modular Python workspace extensions.

Registered on-demand (outside static ``DEFAULT_DOMAIN_TOOLSETS``) so adding
workspace-extension lifecycle tools adds zero static system-prompt bloat and
keeps ``scripts/prompt_surface.py check`` unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from ..plugin_runtime import PluginRuntime
from ..workflow_catalog import MANAGED_IDS
from ..workspace_extensions import (
    call_extension_tool,
    list_extension_tools,
    list_snapshots,
    rollback_extension,
    scaffold_extension,
    test_extension,
    upgrade_extension,
)
from . import ToolRegFn


def _resolve_plugin_runtime(runtime: Any, explicit: PluginRuntime | None = None) -> PluginRuntime:
    if explicit is not None:
        return explicit
    existing = getattr(runtime, "plugin_runtime", None)
    if isinstance(existing, PluginRuntime):
        return existing
    pr = PluginRuntime(runtime.store, governor=getattr(runtime, "governor", None))
    runtime.plugin_runtime = pr
    return pr


def _handle_extension_list(
    runtime: Any,
    plugin_runtime: PluginRuntime | None,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    pr = _resolve_plugin_runtime(runtime, plugin_runtime)
    plugin_id = str(args.get("plugin_id") or "").strip() or None
    if plugin_id:
        try:
            plugin = pr.get_plugin(plugin_id)
        except KeyError:
            return {"ok": False, "error": f"Extension {plugin_id!r} is not installed."}
        return {
            "ok": True,
            "plugin": plugin,
            "tools": list_extension_tools(pr, plugin_id=plugin_id),
            "snapshots": list_snapshots(pr, plugin_id),
        }
    return {
        "ok": True,
        "plugins_dir": str(pr.plugins_dir),
        "extensions": pr.list_installed(),
        "active_tools": list_extension_tools(pr),
    }


def _handle_extension_scaffold(
    runtime: Any,
    plugin_runtime: PluginRuntime | None,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    pr = _resolve_plugin_runtime(runtime, plugin_runtime)
    if str(args.get("plugin_id") or "").strip() in MANAGED_IDS:
        raise ValueError("Install catalog workflows through Market or Settings → Plugins.")
    plugin = scaffold_extension(
        pr,
        plugin_id=str(args.get("plugin_id") or "").strip(),
        name=str(args.get("name") or "").strip(),
        description=str(args.get("description") or "").strip(),
        version=str(args.get("version") or "0.1.0").strip(),
        entry=str(args.get("entry") or "extension.py").strip(),
        entry_source=args.get("entry_source"),
        test_source=args.get("test_source"),
        hooks=args.get("hooks") or (),
        tools=args.get("tools") or (),
        tags=args.get("tags") or ("workspace",),
        settings_schema=args.get("settings_schema") or (),
        overwrite=bool(args.get("overwrite", False)),
    )
    return {
        "ok": True,
        "plugin": plugin,
        "plugins_dir": str(pr.plugins_dir / plugin["id"]),
        "next_step": "Run extension_test, then present the test results for explicit owner approval before enabling.",
    }


def _handle_extension_test(
    runtime: Any,
    plugin_runtime: PluginRuntime | None,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    pr = _resolve_plugin_runtime(runtime, plugin_runtime)
    plugin_id = str(args.get("plugin_id") or "").strip()
    timeout_s = float(args.get("timeout_s") or 30.0)
    return test_extension(pr, plugin_id, timeout_s=max(1.0, min(timeout_s, 120.0)))


def _handle_extension_manage(
    runtime: Any,
    plugin_runtime: PluginRuntime | None,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    pr = _resolve_plugin_runtime(runtime, plugin_runtime)
    action = str(args.get("action") or "").strip().lower()
    plugin_id = str(args.get("plugin_id") or "").strip()
    if not plugin_id:
        return {"ok": False, "error": "plugin_id is required."}

    if plugin_id in MANAGED_IDS:
        raise ValueError("Manage catalog workflows through Settings → Plugins.")
    if action == "enable":
        if not bool(args.get("owner_approved", False)):
            test_res = test_extension(pr, plugin_id)
            return {
                "ok": False,
                "approval_required": True,
                "plugin_id": plugin_id,
                "test_result": test_res,
                "error": (
                    "Enabling a workspace extension requires explicit owner approval. "
                    "Present the extension summary and test results to the user first, "
                    "then call extension_manage(action='enable', owner_approved=True) once approved."
                ),
            }
        return {"ok": True, "plugin": pr.set_enabled(plugin_id, True)}

    if action == "disable":
        return {"ok": True, "plugin": pr.set_enabled(plugin_id, False)}

    if action == "upgrade":
        version = str(args.get("version") or "").strip()
        if not version:
            return {"ok": False, "error": "version is required for upgrade."}
        return upgrade_extension(
            pr,
            plugin_id,
            version=version,
            entry_source=args.get("entry_source"),
            test_source=args.get("test_source"),
            manifest_patch=args.get("manifest_patch"),
            require_tests=bool(args.get("require_tests", True)),
        )

    if action == "rollback":
        snapshot_id = str(args.get("snapshot_id") or "").strip() or None
        return rollback_extension(pr, plugin_id, snapshot_id=snapshot_id)

    if action == "reload":
        return {"ok": True, "plugin": pr.reload(plugin_id)}

    return {
        "ok": False,
        "error": f"Unsupported action {action!r}. Expected enable, disable, upgrade, rollback, or reload.",
    }


def _unique_arguments(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate argument key.")
    return obj


def _handle_extension_call(
    runtime: Any,
    plugin_runtime: PluginRuntime | None,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    pr = _resolve_plugin_runtime(runtime, plugin_runtime)
    plugin_id = str(args.get("plugin_id") or "").strip()
    tool_name = str(args.get("tool_name") or "").strip()
    tool_args = args.get("arguments")
    if tool_args is not None and not isinstance(tool_args, Mapping):
        return {"ok": False, "error": "arguments must be an object."}
    encoded = args.get("arguments_json")
    if encoded is not None and encoded != "":
        if tool_args:
            return {"ok": False, "error": "Use only one of arguments or arguments_json."}
        if not isinstance(encoded, str) or len(encoded) > 131072:
            return {"ok": False, "error": "arguments_json must be a string of up to 131072 characters."}
        try:
            tool_args = json.loads(encoded, object_pairs_hook=_unique_arguments)
        except (ValueError, RecursionError):
            return {"ok": False, "error": "Supply one valid JSON object with unique keys in arguments_json."}
        if not isinstance(tool_args, dict):
            return {"ok": False, "error": "arguments_json must encode a JSON object."}
    if not tool_args:
        for entry in list_extension_tools(pr, plugin_id=plugin_id):
            if entry["name"] == tool_name and (required := entry["parameters"].get("required")):
                return {"ok": False, "error": f"Missing {', '.join(required)}. Pass these fields as a JSON object string in arguments_json."}
    return call_extension_tool(pr, plugin_id, tool_name, tool_args or {})


def register_workspace_extension_tools(
    runtime: Any,
    reg: ToolRegFn,
    *,
    plugin_runtime: PluginRuntime | None = None,
) -> None:
    """Register the 5 workspace-extension lifecycle tools on runtime.tools."""
    reg(
        "extension_list",
        "Discover installed workspace extensions and their callable schemas, including script-to-video presenter rendering, video study, editing and generative media when enabled.",
        {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string", "description": "Optional specific extension id to inspect."},
            },
        },
        lambda a: _handle_extension_list(runtime, plugin_runtime, a),
        read_only=True,
        source="workspace_extensions",
    )
    reg(
        "extension_scaffold",
        (
            "Create a new modular Python workspace extension (plugin.json, entry module, and starter test) "
            "in the user's workspace plugins directory without modifying Jaeger AI core. Starts disabled pending tests and owner approval."
        ),
        {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string"},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "version": {"type": "string", "default": "0.1.0"},
                "entry": {"type": "string", "default": "extension.py"},
                "entry_source": {"type": "string", "description": (
                    "Python source. For a native Work studio, register a local callable with parameters, "
                    "then ctx.register_studio('tool_name', title='Title', action='Run', fields={'script':'Narration'}, "
                    "multiline=['script']). Only include declared, non-secret inputs. No publishing or approval actions."
                )},
                "test_source": {"type": "string"},
                "hooks": {"type": "array", "items": {"type": "string"}},
                "tools": {"type": "array", "items": {"type": "string"}},
                "tags": {"type": "array", "items": {"type": "string"}},
                "settings_schema": {"type": "array", "items": {"type": "object"}},
                "overwrite": {"type": "boolean", "default": False},
            },
            "required": ["plugin_id", "name"],
        },
        lambda a: _handle_extension_scaffold(runtime, plugin_runtime, a),
        read_only=False,
        source="workspace_extensions",
    )
    reg(
        "extension_test",
        "Validate a workspace extension manifest, isolated Python import, and run its pytest suite without mutating live state.",
        {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string"},
                "timeout_s": {"type": "number", "default": 30.0},
            },
            "required": ["plugin_id"],
        },
        lambda a: _handle_extension_test(runtime, plugin_runtime, a),
        read_only=True,
        source="workspace_extensions",
    )
    reg(
        "extension_manage",
        "Manage a workspace extension lifecycle: enable (requires owner_approved=True), disable, upgrade (with snapshot + tests), rollback, or reload.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["enable", "disable", "upgrade", "rollback", "reload"]},
                "plugin_id": {"type": "string"},
                "owner_approved": {"type": "boolean", "default": False},
                "version": {"type": "string"},
                "entry_source": {"type": "string"},
                "test_source": {"type": "string"},
                "manifest_patch": {"type": "object"},
                "require_tests": {"type": "boolean", "default": True},
                "snapshot_id": {"type": "string"},
            },
            "required": ["action", "plugin_id"],
        },
        lambda a: _handle_extension_manage(runtime, plugin_runtime, a),
        read_only=False,
        source="workspace_extensions",
    )
    reg(
        "extension_call",
        "Invoke an enabled extension tool. Use extension_list for its schema. Prefer arguments_json for nonempty inputs.",
        {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string"},
                "tool_name": {"type": "string"},
                "arguments": {"type": "object", "description": "Object form for clients supporting free-form keys. Otherwise pass {}."},
                "arguments_json": {
                    "type": "string", "maxLength": 131072,
                    "description": 'Tool inputs serialized as one JSON object, for example {"source":"pilot.mp4","start_s":0}. Leave arguments empty.',
                },
            },
            "required": ["plugin_id", "tool_name"],
        },
        lambda a: _handle_extension_call(runtime, plugin_runtime, a),
        read_only=False,
        source="workspace_extensions",
    )


__all__ = ["register_workspace_extension_tools"]

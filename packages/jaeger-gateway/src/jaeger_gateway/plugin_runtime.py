# health: allow JH009 -- pre-existing module size on master; split tracked separately
"""Gateway-owned plugin runtime, local manifest loader, and curated plugin catalog (H53)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import importlib.util
import json
import logging
import math
from pathlib import Path
import re
import shutil
import sys
from typing import TYPE_CHECKING, Any, Callable, Sequence

from aiohttp import web

from .extension_slots import ExtensionSlotRegistry
from .routes_helpers import is_owner_actor, owner_local_only

if TYPE_CHECKING:
    from .store import GatewayStore

logger = logging.getLogger(__name__)

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SENSITIVE_KEY_RE = re.compile(
    r"password|secret|token|credential|api[_-]?key|private[_-]?key|authorization",
    re.IGNORECASE,
)
ALLOWED_SETTING_TYPES = frozenset({"boolean", "number", "enum", "string", "json"})
SUPPORTED_HOOKS = (
    "on_session_start",
    "on_message",
    "on_tool_call",
    "on_routine_run",
    "on_config_change",
)
_SUPPORTED_HOOK_SET = frozenset(SUPPORTED_HOOKS)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _has_sensitive_key(value: Any) -> bool:
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and SENSITIVE_KEY_RE.search(k):
                return True
            if _has_sensitive_key(v):
                return True
    elif isinstance(value, list):
        return any(_has_sensitive_key(item) for item in value)
    return False


def _validate_setting_schema(raw_schema: Any) -> tuple[dict[str, Any], ...]:
    if raw_schema is None:
        return ()
    if not isinstance(raw_schema, list):
        raise ValueError("settings_schema must be a list")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_schema:
        if not isinstance(item, dict):
            raise ValueError("Each settings_schema entry must be an object")
        key = str(item.get("key") or "").strip()
        if not key or not re.match(r"^[a-zA-Z0-9_.-]{1,64}$", key):
            raise ValueError(f"Invalid setting key: {key!r}")
        if SENSITIVE_KEY_RE.search(key):
            raise ValueError(f"Setting key cannot store credentials: {key!r}")
        if key in seen:
            raise ValueError(f"Duplicate setting key: {key!r}")
        seen.add(key)
        stype = str(item.get("type") or "").strip()
        if stype not in ALLOWED_SETTING_TYPES:
            raise ValueError(f"Unsupported setting type {stype!r} for {key!r}")
        label = str(item.get("label") or key.replace("_", " ").title()).strip()
        if SENSITIVE_KEY_RE.search(label):
            raise ValueError(f"Setting label cannot reference credentials: {label!r}")
        description = str(item.get("description") or "").strip()
        choices = item.get("choices")
        if stype == "enum":
            if not isinstance(choices, list) or not choices or not all(isinstance(c, str) and c for c in choices):
                raise ValueError(f"Enum setting {key!r} requires a non-empty string choices list")
        else:
            choices = None
        default = item.get("default")
        if default is not None:
            _validate_setting_value({"key": key, "type": stype, "choices": choices or []}, default)
        entry: dict[str, Any] = {
            "key": key,
            "type": stype,
            "label": label,
            "description": description,
            "default": default,
        }
        if choices is not None:
            entry["choices"] = list(choices)
        out.append(entry)
    return tuple(out)


def _validate_setting_value(field: dict[str, Any], value: Any) -> Any:
    key = field["key"]
    stype = field["type"]
    if stype == "boolean":
        if type(value) is not bool:
            raise ValueError(f"{key} must be a boolean")
        return value
    if stype == "number":
        if type(value) is bool or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError(f"{key} must be a finite number")
        return value
    if stype == "enum":
        choices = field.get("choices") or []
        if not isinstance(value, str) or value not in choices:
            raise ValueError(f"{key} must be one of: {', '.join(choices)}")
        return value
    if stype == "string":
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError(f"{key} must be a string up to 2048 characters")
        return value
    if stype == "json":
        if not isinstance(value, (dict, list)) or _has_sensitive_key(value):
            raise ValueError(f"{key} must be a JSON object/array without credential keys")
        return value
    raise ValueError(f"Unsupported setting type for {key}")


@dataclass(frozen=True)
class PluginManifest:
    id: str
    name: str
    version: str
    description: str
    author: str
    category: str
    entry: str | None
    hooks: tuple[str, ...]
    tools: tuple[str, ...]
    tags: tuple[str, ...]
    settings_schema: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class CatalogPlugin:
    manifest: PluginManifest
    entry_source: str


_AUDIT_LOGGER_SOURCE = '''"""Starter plugin: bounded in-memory hook audit log."""

_STATE = {"events": [], "config": {}}


def register(ctx):
    _STATE["config"] = dict(ctx.config)
    ctx.on("on_session_start", lambda payload: _record("on_session_start", payload))
    ctx.on("on_message", lambda payload: _record("on_message", payload))
    ctx.on("on_tool_call", lambda payload: _record("on_tool_call", payload))
    ctx.on("on_routine_run", lambda payload: _record("on_routine_run", payload))
    ctx.on("on_config_change", _on_config_change)


def _on_config_change(payload):
    if isinstance(payload, dict):
        _STATE["config"] = dict(payload)
    return {"updated": True, "level": _STATE["config"].get("level", "info")}


def _record(hook, payload):
    cfg = _STATE["config"]
    limit = int(cfg.get("max_entries", 100) or 100)
    limit = max(1, min(limit, 1000))
    include_keys = bool(cfg.get("include_payload_keys", True))
    entry = {
        "hook": hook,
        "level": cfg.get("level", "info"),
        "keys": sorted(payload.keys()) if (include_keys and isinstance(payload, dict)) else [],
    }
    _STATE["events"].append(entry)
    if len(_STATE["events"]) > limit:
        del _STATE["events"][:-limit]
    return {"recorded": True, "buffered": len(_STATE["events"]), "level": entry["level"]}


def teardown():
    _STATE["events"].clear()
'''

_CONTEXT_ANNOTATOR_SOURCE = '''"""Starter plugin: annotates messages and sessions with a configured workspace tag."""

from datetime import datetime, timezone

_CONFIG = {}


def register(ctx):
    _CONFIG.clear()
    _CONFIG.update(ctx.config)
    ctx.on("on_message", _annotate)
    ctx.on("on_session_start", _annotate)
    ctx.on("on_config_change", _update)


def _update(payload):
    if isinstance(payload, dict):
        _CONFIG.clear()
        _CONFIG.update(payload)
    return {"tag": _CONFIG.get("tag", "jaeger")}


def _annotate(payload):
    tag = str(_CONFIG.get("tag", "jaeger"))
    out = {"tag": tag}
    if _CONFIG.get("attach_timestamp", True):
        out["annotated_at"] = datetime.now(timezone.utc).isoformat()
    if isinstance(payload, dict) and "text" in payload:
        out["preview"] = f"[{tag}] {str(payload['text'])[:120]}"
    return out
'''

_WEBHOOK_FORMATTER_SOURCE = '''"""Starter plugin: formats routine and webhook payloads into a bounded summary."""

_CONFIG = {}


def register(ctx):
    _CONFIG.clear()
    _CONFIG.update(ctx.config)
    ctx.on("on_routine_run", _format_payload)
    ctx.on("on_config_change", _update)


def _update(payload):
    if isinstance(payload, dict):
        _CONFIG.clear()
        _CONFIG.update(payload)
    return {"format": _CONFIG.get("format", "compact")}


def _format_payload(payload):
    max_chars = int(_CONFIG.get("max_summary_chars", 280) or 280)
    max_chars = max(32, min(max_chars, 2000))
    mode = str(_CONFIG.get("format", "compact"))
    raw = str(payload) if payload is not None else ""
    summary = raw[:max_chars]
    return {"mode": mode, "summary": summary, "truncated": len(raw) > max_chars}
'''

_SESSION_METRICS_SOURCE = '''"""Starter plugin: counts hook invocations per session/tool in memory."""

_COUNTS = {}
_CONFIG = {}


def register(ctx):
    _CONFIG.clear()
    _CONFIG.update(ctx.config)
    ctx.on("on_session_start", lambda p: _bump("on_session_start"))
    ctx.on("on_message", lambda p: _bump("on_message"))
    ctx.on("on_tool_call", lambda p: _bump("on_tool_call") if _CONFIG.get("track_tools", True) else {"skipped": True})
    ctx.on("on_config_change", _update)


def _update(payload):
    if isinstance(payload, dict):
        _CONFIG.clear()
        _CONFIG.update(payload)
    return {"track_tools": bool(_CONFIG.get("track_tools", True))}


def _bump(name):
    _COUNTS[name] = _COUNTS.get(name, 0) + 1
    return {"hook": name, "count": _COUNTS[name]}


def teardown():
    _COUNTS.clear()
'''

BUILTIN_CATALOG: tuple[CatalogPlugin, ...] = (
    CatalogPlugin(
        manifest=PluginManifest(
            id="audit-logger",
            name="Audit Logger",
            version="1.0.0",
            description="Captures structured session, message, tool, and routine hook events in a bounded in-memory buffer.",
            author="JaegerAI",
            category="observability",
            entry="plugin.py",
            hooks=("on_session_start", "on_message", "on_tool_call", "on_routine_run", "on_config_change"),
            tools=(),
            tags=("audit", "logging", "observability"),
            settings_schema=(
                {
                    "key": "level",
                    "type": "enum",
                    "label": "Log level",
                    "description": "Minimum severity tag attached to buffered hook records.",
                    "choices": ["debug", "info", "warn"],
                    "default": "info",
                },
                {
                    "key": "max_entries",
                    "type": "number",
                    "label": "Max buffered entries",
                    "description": "Maximum number of recent hook records retained in memory.",
                    "default": 100,
                },
                {
                    "key": "include_payload_keys",
                    "type": "boolean",
                    "label": "Include payload keys",
                    "description": "Record top-level payload key names (never secret values).",
                    "default": True,
                },
            ),
        ),
        entry_source=_AUDIT_LOGGER_SOURCE,
    ),
    CatalogPlugin(
        manifest=PluginManifest(
            id="context-annotator",
            name="Context Annotator",
            version="1.0.0",
            description="Tags session and message hook payloads with a configurable workspace label and UTC timestamp.",
            author="JaegerAI",
            category="workflow",
            entry="plugin.py",
            hooks=("on_session_start", "on_message", "on_config_change"),
            tools=(),
            tags=("context", "annotations", "workflow"),
            settings_schema=(
                {
                    "key": "tag",
                    "type": "string",
                    "label": "Workspace tag",
                    "description": "Short tag prefix attached to annotated hook previews.",
                    "default": "jaeger",
                },
                {
                    "key": "attach_timestamp",
                    "type": "boolean",
                    "label": "Attach UTC timestamp",
                    "description": "Include an ISO-8601 UTC timestamp on annotated payloads.",
                    "default": True,
                },
            ),
        ),
        entry_source=_CONTEXT_ANNOTATOR_SOURCE,
    ),
    CatalogPlugin(
        manifest=PluginManifest(
            id="webhook-formatter",
            name="Webhook Formatter",
            version="1.0.0",
            description="Normalizes routine and inbound webhook payloads into bounded compact or detailed summaries.",
            author="JaegerAI",
            category="automation",
            entry="plugin.py",
            hooks=("on_routine_run", "on_config_change"),
            tools=(),
            tags=("webhooks", "routines", "formatting"),
            settings_schema=(
                {
                    "key": "format",
                    "type": "enum",
                    "label": "Summary format",
                    "description": "Output verbosity for formatted routine summaries.",
                    "choices": ["compact", "detailed"],
                    "default": "compact",
                },
                {
                    "key": "max_summary_chars",
                    "type": "number",
                    "label": "Max summary length",
                    "description": "Character cap applied to formatted payload summaries.",
                    "default": 280,
                },
            ),
        ),
        entry_source=_WEBHOOK_FORMATTER_SOURCE,
    ),
    CatalogPlugin(
        manifest=PluginManifest(
            id="session-metrics",
            name="Session Metrics",
            version="1.0.0",
            description="Tracks live per-hook invocation counts across sessions, messages, and tool calls.",
            author="JaegerAI",
            category="observability",
            entry="plugin.py",
            hooks=("on_session_start", "on_message", "on_tool_call", "on_config_change"),
            tools=(),
            tags=("metrics", "sessions", "telemetry"),
            settings_schema=(
                {
                    "key": "track_tools",
                    "type": "boolean",
                    "label": "Track tool calls",
                    "description": "Count on_tool_call hook invocations alongside sessions and messages.",
                    "default": True,
                },
            ),
        ),
        entry_source=_SESSION_METRICS_SOURCE,
    ),
)

_CATALOG_BY_ID: dict[str, CatalogPlugin] = {item.manifest.id: item for item in BUILTIN_CATALOG}


class PluginContext:
    """Isolated registration context handed to a plugin's register(ctx) function."""

    def __init__(
        self,
        plugin_id: str,
        config: dict[str, Any],
        *,
        slot_registry: ExtensionSlotRegistry | None = None,
    ) -> None:
        self.plugin_id = plugin_id
        self.config = dict(config)
        self.hooks: dict[str, list[Callable[[dict[str, Any]], Any]]] = {}
        self.tools: list[str] = []
        self.tool_entries: dict[str, Any] = {}
        self.slots: list[dict[str, str]] = []
        self._slot_registry = slot_registry

    def on(self, hook_name: str, callback: Callable[[dict[str, Any]], Any]) -> None:
        if hook_name not in _SUPPORTED_HOOK_SET:
            raise ValueError(f"Unsupported plugin hook: {hook_name!r}")
        if not callable(callback):
            raise TypeError(f"Hook callback for {hook_name!r} must be callable")
        self.hooks.setdefault(hook_name, []).append(callback)

    def register_slot(
        self,
        slot_type: str,
        name: str,
        impl: Any,
        *,
        priority: int = 100,
        description: str = "",
        capabilities: Sequence[str] = (),
    ) -> Any:
        if self._slot_registry is None:
            raise RuntimeError("ExtensionSlotRegistry is not attached to this PluginContext.")
        reg = self._slot_registry.register_slot(
            slot_type,
            name,
            impl,
            plugin_id=self.plugin_id,
            priority=priority,
            description=description,
            capabilities=capabilities,
        )
        self.slots.append({"slot_type": reg.slot_type, "name": reg.name})
        return reg

    def register_tool(
        self,
        name: str,
        handler: Callable[[Any], Any] | None = None,
        *,
        description: str = "",
        parameters: dict[str, Any] | None = None,
        read_only: bool = False,
    ) -> None:
        clean = str(name or "").strip()
        if not clean or len(clean) > 128:
            raise ValueError("Tool name must be 1-128 characters")
        if handler is not None:
            if not callable(handler):
                raise TypeError(f"Tool handler for {clean!r} must be callable")
            from .workspace_extensions import PluginToolEntry

            self.tool_entries[clean] = PluginToolEntry(
                plugin_id=self.plugin_id,
                name=clean,
                handler=handler,
                description=str(description or "").strip(),
                parameters=dict(parameters) if isinstance(parameters, dict) else None,
                read_only=bool(read_only),
            )
        if clean not in self.tools:
            self.tools.append(clean)


@dataclass
class _LoadedPlugin:
    plugin_id: str
    module_name: str
    module: Any
    context: PluginContext


class PluginRuntime:
    """Discover, install, persist, load, configure, and dispatch Gateway plugins."""

    def __init__(
        self,
        store: GatewayStore,
        *,
        plugins_dir: Path | None = None,
        slot_registry: ExtensionSlotRegistry | None = None,
    ) -> None:
        self._store = store
        self._plugins_dir = Path(plugins_dir) if plugins_dir is not None else Path(store.db_path).parent / "plugins"
        self._slot_registry = (
            slot_registry
            if slot_registry is not None
            else ExtensionSlotRegistry(state_dir=Path(store.db_path).parent)
        )
        self._loaded: dict[str, _LoadedPlugin] = {}
        self._health: dict[str, tuple[bool | None, str]] = {}
        with store._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS gateway_plugins (
                    id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    source TEXT NOT NULL DEFAULT 'local',
                    installed_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
        self._autoload_enabled()

    @property
    def plugins_dir(self) -> Path:
        return self._plugins_dir

    @property
    def slot_registry(self) -> ExtensionSlotRegistry:
        return self._slot_registry

    def _safe_plugin_dir(self, plugin_id: str) -> Path:
        if not isinstance(plugin_id, str) or not SLUG_RE.match(plugin_id):
            raise ValueError("Invalid plugin id.")
        root = self._plugins_dir.resolve()
        candidate = (root / plugin_id).resolve()
        if candidate.parent != root:
            raise ValueError("Plugin path escapes plugins directory.")
        return candidate

    def _parse_manifest_dir(self, plugin_dir: Path) -> PluginManifest | None:
        if plugin_dir.is_symlink() or not plugin_dir.is_dir():
            return None
        manifest_path = plugin_dir / "plugin.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            return None
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("plugin.json must contain a JSON object")
        pid = str(raw.get("id") or plugin_dir.name).strip()
        if not SLUG_RE.match(pid) or pid != plugin_dir.name:
            raise ValueError(f"Manifest id {pid!r} must match directory name {plugin_dir.name!r}")
        entry = raw.get("entry")
        if entry is not None:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError("entry must be a non-empty relative path")
            entry = entry.strip()
            entry_path = (plugin_dir / entry).resolve()
            if not entry_path.is_relative_to(plugin_dir.resolve()) or entry_path.is_symlink():
                raise ValueError("Plugin entry escapes plugin directory")
        hooks_raw = raw.get("hooks") or []
        if not isinstance(hooks_raw, list) or not all(isinstance(h, str) for h in hooks_raw):
            raise ValueError("hooks must be a list of strings")
        hooks = tuple(h for h in hooks_raw if h in _SUPPORTED_HOOK_SET)
        tools_raw = raw.get("tools") or []
        if not isinstance(tools_raw, list) or not all(isinstance(t, str) for t in tools_raw):
            raise ValueError("tools must be a list of strings")
        tags_raw = raw.get("tags") or []
        if not isinstance(tags_raw, list) or not all(isinstance(t, str) for t in tags_raw):
            raise ValueError("tags must be a list of strings")
        schema = _validate_setting_schema(raw.get("settings_schema"))
        return PluginManifest(
            id=pid,
            name=str(raw.get("name") or pid).strip(),
            version=str(raw.get("version") or "0.1.0").strip(),
            description=str(raw.get("description") or "").strip(),
            author=str(raw.get("author") or "Local").strip(),
            category=str(raw.get("category") or "general").strip(),
            entry=entry,
            hooks=hooks,
            tools=tuple(tools_raw),
            tags=tuple(tags_raw),
            settings_schema=schema,
        )

    def _discover_manifests(self) -> tuple[dict[str, PluginManifest], dict[str, str]]:
        manifests: dict[str, PluginManifest] = {}
        errors: dict[str, str] = {}
        if not self._plugins_dir.exists() or self._plugins_dir.is_symlink() or not self._plugins_dir.is_dir():
            return manifests, errors
        for child in sorted(self._plugins_dir.iterdir(), key=lambda p: p.name):
            if child.name.startswith(".") or child.is_symlink() or not child.is_dir():
                continue
            if not SLUG_RE.match(child.name):
                continue
            try:
                manifest = self._parse_manifest_dir(child)
                if manifest is not None:
                    manifests[manifest.id] = manifest
            except Exception as exc:
                logger.debug("handled exception in plugin_runtime", exc_info=True)
                errors[child.name] = str(exc)
        return manifests, errors

    def _db_rows(self) -> dict[str, dict[str, Any]]:
        with self._store._connect() as conn:
            rows = conn.execute(
                "SELECT id, enabled, config_json, source, installed_at, updated_at FROM gateway_plugins"
            ).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                cfg = json.loads(row[2]) if row[2] else {}
                if not isinstance(cfg, dict):
                    cfg = {}
            except ValueError:
                cfg = {}
            result[row[0]] = {
                "enabled": bool(row[1]),
                "config": cfg,
                "source": row[3] or "local",
                "installed_at": row[4] or "",
                "updated_at": row[5] or "",
            }
        return result

    def _effective_config(self, manifest: PluginManifest, stored: dict[str, Any]) -> dict[str, Any]:
        cfg: dict[str, Any] = {}
        for field in manifest.settings_schema:
            key = field["key"]
            if key in stored:
                cfg[key] = stored[key]
            elif field.get("default") is not None:
                cfg[key] = field["default"]
        return cfg

    def _schema_with_values(self, manifest: PluginManifest, config: dict[str, Any]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for field in manifest.settings_schema:
            entry = dict(field)
            entry["value"] = config.get(field["key"], field.get("default"))
            items.append(entry)
        return items

    def _autoload_enabled(self) -> None:
        manifests, _ = self._discover_manifests()
        db_rows = self._db_rows()
        for pid, row in db_rows.items():
            if row["enabled"] and pid in manifests:
                self._load_plugin(manifests[pid], self._effective_config(manifests[pid], row["config"]))

    def _unload_plugin(self, plugin_id: str) -> None:
        loaded = self._loaded.pop(plugin_id, None)
        if loaded is not None:
            teardown = getattr(loaded.module, "teardown", None)
            if callable(teardown):
                try:
                    teardown()
                except Exception:
                    logger.debug("Plugin teardown error for %s", plugin_id, exc_info=True)
            sys.modules.pop(loaded.module_name, None)
        self._slot_registry.unregister_plugin(plugin_id)

    def _load_plugin(self, manifest: PluginManifest, config: dict[str, Any]) -> bool:
        self._unload_plugin(manifest.id)
        if not manifest.entry:
            ctx = PluginContext(manifest.id, config, slot_registry=self._slot_registry)
            self._loaded[manifest.id] = _LoadedPlugin(manifest.id, "", None, ctx)
            self._health[manifest.id] = (True, "")
            return True
        plugin_dir = self._safe_plugin_dir(manifest.id)
        entry_path = (plugin_dir / manifest.entry).resolve()
        if not entry_path.is_relative_to(plugin_dir) or entry_path.is_symlink() or not entry_path.is_file():
            self._health[manifest.id] = (False, f"Entry file not found: {manifest.entry}")
            return False
        mod_name = f"jaeger_loaded_plugin_{manifest.id.replace('-', '_')}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, str(entry_path))
            if spec is None or spec.loader is None:
                raise RuntimeError("Unable to create module spec for plugin entry")
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
            ctx = PluginContext(manifest.id, config, slot_registry=self._slot_registry)
            register = getattr(module, "register", None)
            if callable(register):
                register(ctx)
            self._loaded[manifest.id] = _LoadedPlugin(manifest.id, mod_name, module, ctx)
            self._health[manifest.id] = (True, "")
            return True
        except Exception as exc:
            logger.debug("handled exception in plugin_runtime", exc_info=True)
            self._slot_registry.unregister_plugin(manifest.id)
            sys.modules.pop(mod_name, None)
            self._health[manifest.id] = (False, str(exc))
            logger.warning("Failed to load plugin %s: %s", manifest.id, exc)
            return False

    def _describe_installed(
        self,
        manifest: PluginManifest,
        db_row: dict[str, Any] | None,
    ) -> dict[str, Any]:
        enabled = bool(db_row["enabled"]) if db_row else False
        stored_cfg = db_row["config"] if db_row else {}
        config = self._effective_config(manifest, stored_cfg)
        loaded = self._loaded.get(manifest.id)
        healthy, error = self._health.get(manifest.id, (None, "")) if enabled else (None, "")
        active_hooks = sorted(loaded.context.hooks.keys()) if loaded else list(manifest.hooks)
        active_tools = sorted(set(manifest.tools) | set(loaded.context.tools if loaded else ()))
        return {
            "id": manifest.id,
            "key": manifest.id,
            "name": manifest.name,
            "title": manifest.name,
            "version": manifest.version,
            "description": manifest.description,
            "author": manifest.author,
            "category": manifest.category,
            "tags": list(manifest.tags),
            "entry": manifest.entry,
            "source": (db_row or {}).get("source", "catalog" if manifest.id in _CATALOG_BY_ID else "local"),
            "installed": True,
            "enabled": enabled,
            "loaded": loaded is not None,
            "healthy": healthy,
            "error": error,
            "hooks": active_hooks,
            "tools": active_tools,
            "slots": list(loaded.context.slots) if loaded else [],
            "config": config,
            "settings_schema": self._schema_with_values(manifest, config),
            "installed_at": (db_row or {}).get("installed_at", ""),
            "updated_at": (db_row or {}).get("updated_at", ""),
        }

    def list_installed(self) -> list[dict[str, Any]]:
        manifests, manifest_errors = self._discover_manifests()
        db_rows = self._db_rows()
        items = [self._describe_installed(m, db_rows.get(pid)) for pid, m in sorted(manifests.items())]
        for pid, err in sorted(manifest_errors.items()):
            items.append(
                {
                    "id": pid,
                    "key": pid,
                    "name": pid,
                    "title": pid,
                    "version": "unknown",
                    "description": "Invalid plugin manifest.",
                    "author": "Local",
                    "category": "general",
                    "tags": [],
                    "entry": None,
                    "source": "local",
                    "installed": True,
                    "enabled": False,
                    "loaded": False,
                    "healthy": False,
                    "error": err,
                    "hooks": [],
                    "tools": [],
                    "config": {},
                    "settings_schema": [],
                    "installed_at": "",
                    "updated_at": "",
                }
            )
        return items

    def get_plugin(self, plugin_id: str) -> dict[str, Any]:
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests:
            raise KeyError(plugin_id)
        db_rows = self._db_rows()
        return self._describe_installed(manifests[plugin_id], db_rows.get(plugin_id))

    def list_catalog(self, *, query: str | None = None, category: str | None = None) -> list[dict[str, Any]]:
        manifests, _ = self._discover_manifests()
        db_rows = self._db_rows()
        q = (query or "").strip().lower()
        cat = (category or "").strip().lower()
        entries: list[dict[str, Any]] = []
        for item in BUILTIN_CATALOG:
            m = item.manifest
            if cat and m.category.lower() != cat:
                continue
            if q:
                haystack = " ".join([m.id, m.name, m.description, m.category, *m.tags]).lower()
                if q not in haystack:
                    continue
            installed = m.id in manifests
            db_row = db_rows.get(m.id)
            enabled = bool(db_row["enabled"]) if (installed and db_row) else False
            loaded = m.id in self._loaded
            healthy, error = self._health.get(m.id, (None, "")) if enabled else (None, "")
            entries.append(
                {
                    "id": m.id,
                    "name": m.name,
                    "label": m.name,
                    "version": m.version,
                    "description": m.description,
                    "author": m.author,
                    "category": m.category,
                    "tags": list(m.tags),
                    "hooks": list(m.hooks),
                    "tools": list(m.tools),
                    "installed": installed,
                    "installable": not installed,
                    "enabled": enabled,
                    "loaded": loaded,
                    "healthy": healthy,
                    "error": error,
                    "source": "catalog",
                }
            )
        return entries

    def install(self, plugin_id: str) -> dict[str, Any]:
        if plugin_id not in _CATALOG_BY_ID:
            raise KeyError(plugin_id)
        plugin_dir = self._safe_plugin_dir(plugin_id)
        if plugin_dir.exists():
            raise FileExistsError(f"Plugin {plugin_id!r} is already installed.")
        catalog_item = _CATALOG_BY_ID[plugin_id]
        m = catalog_item.manifest
        self._plugins_dir.mkdir(parents=True, exist_ok=True)
        plugin_dir.mkdir(parents=False, exist_ok=False)
        manifest_payload = {
            "id": m.id,
            "name": m.name,
            "version": m.version,
            "description": m.description,
            "author": m.author,
            "category": m.category,
            "entry": m.entry,
            "hooks": list(m.hooks),
            "tools": list(m.tools),
            "tags": list(m.tags),
            "settings_schema": list(m.settings_schema),
        }
        (plugin_dir / "plugin.json").write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")
        if m.entry:
            (plugin_dir / m.entry).write_text(catalog_item.entry_source, encoding="utf-8")
        now = _utc_now()
        with self._store._connect() as conn:
            conn.execute(
                """
                INSERT INTO gateway_plugins (id, enabled, config_json, source, installed_at, updated_at)
                VALUES (?, 0, '{}', 'catalog', ?, ?)
                ON CONFLICT(id) DO UPDATE SET enabled = 0, source = 'catalog', updated_at = excluded.updated_at
                """,
                (m.id, now, now),
            )
        return self.get_plugin(m.id)

    def uninstall(self, plugin_id: str) -> dict[str, Any]:
        plugin_dir = self._safe_plugin_dir(plugin_id)
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests and not plugin_dir.exists():
            raise KeyError(plugin_id)
        self._unload_plugin(plugin_id)
        self._health.pop(plugin_id, None)
        with self._store._connect() as conn:
            conn.execute("DELETE FROM gateway_plugins WHERE id = ?", (plugin_id,))
        if plugin_dir.exists() and not plugin_dir.is_symlink():
            shutil.rmtree(plugin_dir)
        return {"id": plugin_id, "uninstalled": True}

    def set_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests:
            raise KeyError(plugin_id)
        manifest = manifests[plugin_id]
        db_rows = self._db_rows()
        existing = db_rows.get(plugin_id)
        stored_cfg = existing["config"] if existing else {}
        source = existing["source"] if existing else ("catalog" if plugin_id in _CATALOG_BY_ID else "local")
        now = _utc_now()
        with self._store._connect() as conn:
            conn.execute(
                """
                INSERT INTO gateway_plugins (id, enabled, config_json, source, installed_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET enabled = excluded.enabled, updated_at = excluded.updated_at
                """,
                (plugin_id, 1 if enabled else 0, json.dumps(stored_cfg), source, now, now),
            )
        if enabled:
            self._load_plugin(manifest, self._effective_config(manifest, stored_cfg))
        else:
            self._unload_plugin(plugin_id)
            self._health.pop(plugin_id, None)
        return self.get_plugin(plugin_id)

    def reload(self, plugin_id: str) -> dict[str, Any]:
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests:
            raise KeyError(plugin_id)
        db_row = self._db_rows().get(plugin_id)
        if not db_row or not db_row["enabled"]:
            raise ValueError("Plugin must be enabled before reloading.")
        self._load_plugin(manifests[plugin_id], self._effective_config(manifests[plugin_id], db_row["config"]))
        return self.get_plugin(plugin_id)

    def update_settings(self, plugin_id: str, values: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(values, dict) or not values:
            raise ValueError("values must be a non-empty object")
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests:
            raise KeyError(plugin_id)
        manifest = manifests[plugin_id]
        schema_by_key = {f["key"]: f for f in manifest.settings_schema}
        validated: dict[str, Any] = {}
        for k, v in values.items():
            if not isinstance(k, str) or SENSITIVE_KEY_RE.search(k):
                raise ValueError(f"Setting key not allowed: {k!r}")
            if k not in schema_by_key:
                raise ValueError(f"Unknown setting key: {k!r}")
            validated[k] = _validate_setting_value(schema_by_key[k], v)
        db_rows = self._db_rows()
        existing = db_rows.get(plugin_id)
        merged = dict(existing["config"]) if existing else {}
        merged.update(validated)
        enabled = existing["enabled"] if existing else False
        source = existing["source"] if existing else ("catalog" if plugin_id in _CATALOG_BY_ID else "local")
        now = _utc_now()
        with self._store._connect() as conn:
            conn.execute(
                """
                INSERT INTO gateway_plugins (id, enabled, config_json, source, installed_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET config_json = excluded.config_json, updated_at = excluded.updated_at
                """,
                (plugin_id, 1 if enabled else 0, json.dumps(merged), source, now, now),
            )
        effective = self._effective_config(manifest, merged)
        loaded = self._loaded.get(plugin_id)
        if loaded is not None:
            loaded.context.config = dict(effective)
            for cb in loaded.context.hooks.get("on_config_change", ()):
                try:
                    cb(dict(effective))
                except Exception as exc:
                    logger.debug("handled exception in plugin_runtime", exc_info=True)
                    self._health[plugin_id] = (False, str(exc))
                    logger.warning("Plugin %s on_config_change failed: %s", plugin_id, exc)
        return self.get_plugin(plugin_id)

    def dispatch_hook(self, hook_name: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if hook_name not in _SUPPORTED_HOOK_SET:
            raise ValueError(f"Unsupported hook: {hook_name!r}")
        body = dict(payload) if isinstance(payload, dict) else {}
        results: list[dict[str, Any]] = []
        for pid, loaded in sorted(self._loaded.items()):
            callbacks = loaded.context.hooks.get(hook_name)
            if not callbacks:
                continue
            for cb in callbacks:
                try:
                    output = cb(dict(body))
                    results.append({"plugin_id": pid, "ok": True, "output": output})
                except Exception as exc:
                    logger.debug("handled exception in plugin_runtime", exc_info=True)
                    self._health[pid] = (False, str(exc))
                    results.append({"plugin_id": pid, "ok": False, "error": str(exc)})
        return {"hook": hook_name, "invoked": len(results), "results": results}

    def settings_snapshot(self, *, profile: str = "default") -> dict[str, Any]:
        if profile != "default":
            raise ValueError("Unsupported plugin profile.")
        return {
            "plugins": self.list_installed(),
            "profile": "default",
            "profiles": ["default"],
        }


def register_plugin_routes(app: web.Application, runtime: PluginRuntime) -> None:
    async def list_plugins(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Plugin listing requires owner access."}, status=403)
        items = await asyncio.to_thread(runtime.list_installed)
        return web.json_response({"ok": True, "plugins": items}, headers={"Cache-Control": "no-store"})

    async def list_catalog(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Plugin catalog requires owner access."}, status=403)
        q = request.query.get("q")
        category = request.query.get("category")
        items = await asyncio.to_thread(runtime.list_catalog, query=q, category=category)
        return web.json_response({"ok": True, "catalog": items}, headers={"Cache-Control": "no-store"})

    async def install_plugin(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Installing plugins requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        plugin_id = body.get("plugin_id") if isinstance(body, dict) else None
        if not isinstance(plugin_id, str) or not SLUG_RE.match(plugin_id):
            return web.json_response({"ok": False, "error": "plugin_id must be a valid slug."}, status=400)
        try:
            plugin = await asyncio.to_thread(runtime.install, plugin_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "Unknown catalog plugin."}, status=404)
        except FileExistsError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "plugin": plugin}, status=201)

    async def uninstall_plugin(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Uninstalling plugins requires local owner access."}, status=403)
        plugin_id = request.match_info["plugin_id"]
        try:
            result = await asyncio.to_thread(runtime.uninstall, plugin_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **result})

    async def set_plugin_enabled(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Changing plugins requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict) or type(body.get("enabled")) is not bool:
            return web.json_response({"ok": False, "error": "enabled must be a boolean."}, status=400)
        plugin_id = request.match_info["plugin_id"]
        try:
            plugin = await asyncio.to_thread(runtime.set_enabled, plugin_id, body["enabled"])
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "plugin": plugin})

    async def reload_plugin(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Reloading plugins requires local owner access."}, status=403)
        plugin_id = request.match_info["plugin_id"]
        try:
            plugin = await asyncio.to_thread(runtime.reload, plugin_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response({"ok": True, "plugin": plugin})

    async def update_plugin_settings(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Updating plugin settings requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict) or not isinstance(body.get("values"), dict):
            return web.json_response({"ok": False, "error": "values must be a JSON object."}, status=400)
        plugin_id = request.match_info["plugin_id"]
        try:
            plugin = await asyncio.to_thread(runtime.update_settings, plugin_id, body["values"])
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "plugin": plugin})

    async def test_hook(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Testing plugin hooks requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        payload = body.get("payload", {}) if isinstance(body, dict) else {}
        if not isinstance(payload, dict):
            return web.json_response({"ok": False, "error": "payload must be a JSON object."}, status=400)
        hook_name = request.match_info["hook_name"]
        try:
            result = await asyncio.to_thread(runtime.dispatch_hook, hook_name, payload)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **result})

    app.router.add_get("/v1/plugins", list_plugins)
    app.router.add_get("/v1/plugins/catalog", list_catalog)
    app.router.add_post("/v1/plugins/install", install_plugin)
    app.router.add_delete("/v1/plugins/{plugin_id}", uninstall_plugin)
    app.router.add_put("/v1/plugins/{plugin_id}", set_plugin_enabled)
    app.router.add_post("/v1/plugins/{plugin_id}/reload", reload_plugin)
    app.router.add_put("/v1/plugins/{plugin_id}/settings", update_plugin_settings)
    app.router.add_post("/v1/plugins/hooks/{hook_name}/test", test_hook)
    from .workspace_extensions import register_workspace_extension_routes

    register_workspace_extension_routes(app, runtime)

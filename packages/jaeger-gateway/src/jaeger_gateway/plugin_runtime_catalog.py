"""Gateway-owned plugin runtime, local manifest loader, and curated plugin catalog (H53)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import logging
import math
import re
from typing import TYPE_CHECKING, Any, Callable, Sequence


from .extension_slots import ExtensionSlotRegistry

if TYPE_CHECKING:
    pass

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
    entry_source: str = ""
    bundled_module: str = ""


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

def _workflows():
    from .workflow_catalog import WORKFLOWS

    for key, pack in WORKFLOWS.items():
        yield CatalogPlugin(
            manifest=PluginManifest(
                id=key, name=pack.title, version="1.0.0", description=pack.description,
                author="JaegerAI", category=pack.category, entry="plugin.py", hooks=(),
                tools=pack.tools + pack.extension_tools, tags=(pack.category,), settings_schema=(),
            ),
            bundled_module="workflow",
        )


BUILTIN_CATALOG: tuple[CatalogPlugin, ...] = (
    CatalogPlugin(
        manifest=PluginManifest(
            id="system-diagnostics", name="System Diagnostics", version="0.1.0",
            description="Check Gateway availability, disk space, memory and earliest iOS signing expiry on demand.",
            author="JaegerAI", category="workspace", entry="plugin.py", hooks=(),
            tools=("system_diagnostics",), tags=("health", "monitoring", "signing"), settings_schema=(),
        ),
        bundled_module="system_diagnostics",
    ),
    *_workflows(),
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
    CatalogPlugin(
        manifest=PluginManifest(
            id="youtube-director", name="YouTube Director", version="1.0.0",
            description="Manage episodes, scripts, playlists, reference videos, archive, avatar cues, narrated MP4 cuts and OTIO exports. Enable in Settings → Plugins.",
            author="JaegerAI", category="creative", entry="plugin.py", hooks=(),
            tools=("episode", "capture_window", "study_video", "remix_plan", "cut_draft", "finish_video"), tags=("youtube", "video", "vtuber", "editing"),
            settings_schema=(),
        ),
        bundled_module="youtube_director",
    ),
    CatalogPlugin(
        manifest=PluginManifest(
            id="generative-studio", name="Generative Studio", version="1.0.0",
            description="Generate local thumbnails and storyboard frames with cached SDXL Turbo. Keep prompts and seeds for revisions. Enable in Settings → Plugins.",
            author="JaegerAI", category="creative", entry="plugin.py", hooks=(),
            tools=("generate_image", "image_history"), tags=("generative ai", "thumbnail", "storyboard"),
            settings_schema=(),
        ),
        bundled_module="generative_studio",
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
        state_dir: Path | None = None,
        model_slot: Callable[..., Any] | None = None,
    ) -> None:
        self.services: dict[str, Any] = {}
        self.plugin_id = plugin_id
        self.state_dir = state_dir
        self.model_slot = model_slot
        self.config = dict(config)
        self.hooks: dict[str, list[Callable[[dict[str, Any]], Any]]] = {}
        self.tools: list[str] = []
        self.tool_entries: dict[str, Any] = {}
        self.slots: list[dict[str, str]] = []
        self._slot_registry = slot_registry
        self.studios: dict[str, dict[str, Any]] = {}

    def register_studio(self, tool: str, **options: Any) -> None:
        from .studio_schema import declaration

        self.studios[tool] = declaration(self, tool, **options)

    def on(self, hook_name: str, callback: Callable[[dict[str, Any]], Any]) -> None:
        if hook_name not in _SUPPORTED_HOOK_SET:
            raise ValueError(f"Unsupported plugin hook: {hook_name!r}")
        if not callable(callback):
            raise TypeError(f"Hook callback for {hook_name!r} must be callable")
        self.hooks.setdefault(hook_name, []).append(callback)

    def register_service(self, name: str, service: Any) -> None:
        """Expose an instance-local implementation only for this load's lifetime."""
        if not name or name in self.services or service is None:
            raise ValueError("Expected a unique named plugin service.")
        self.services[name] = service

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



"""Optional per-run client restrictions. These never expand Gateway authority.

The default empty controls preserve the existing loop's behavior. A desktop UI
may narrow tool admission or reduce a work budget without changing other clients.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from jaeger_contracts import ToolResult
from jaeger_tools.arg_coercion import extract_tool_call

_LOCAL_TOOLS = frozenset({
    "read_file", "write_file", "edit_file", "apply_patch", "glob", "search_files",
    "shell", "execute_code", "pty_start", "pty_read", "pty_send", "pty_stop", "tool_call", "tool_search", "tool_describe",
})
_NO_NETWORK = re.compile(
    r"\b(?:no network(?: access| calls| requests)?|(?:do not|don't|never|without) "
    r"(?:(?:use|using|access|accessing|contact|contacting|call|calling) )?(?:the |any )?(?:network|loopback|localhost|127\.0\.0\.1))\b"
)
_OFFLINE = re.compile(
    r"(?:^|[.!?;,]\s*)(?:please )?(?:(?:work|run|stay|operate)(?: entirely| strictly| fully)? offline|"
    r"(?:strictly |fully )?offline only|(?:use )?(?:only local|local[- ]only) (?:tools|files?|commands)|use local tools only)\b"
    r"|\b(?:do not|don't|never|without|no) (?:(?:use|using|access|accessing|call|calling|contact|contacting) )?"
    r"(?:any |the )?(?:external (?:services|calls|apis|tools)|internet|web access|web searches?|remote services)\b"
)
_LOCAL_SERVER = re.compile(
    r"\b(?:build|start|run|test|serve|fetch|connect|curl|allow)\b[^.!?;]{0,110}"
    r"\b(?:local(?:host)? (?:test |web |http )?server|localhost|127\.0\.0\.1|loopback)\b"
)


# A restriction scoped to the thing being built ("no network calls from the solution",
# "the code must not access the internet") is a requirement on the deliverable, not on
# how the agent may work. Only that explicit artifact scoping is exempted.
_ARTIFACT = (
    r"(?:solution|code|codebase|implementation|program|library|module|package|app|application|"
    r"script|submission|deliverable|recorder|service|function|class|tests?|test suite)"
)
_ARTIFACT_AFTER = re.compile(r"^\s*(?:from|in|by|inside|within) (?:the |your |its |this |that |any )?" + _ARTIFACT + r"\b")
_ARTIFACT_BEFORE = re.compile(
    r"\b(?:the |your |its |this |that )" + _ARTIFACT
    + r"(?: (?:must|should|may|can|will|shall)(?: not| never)?(?: (?:make|use|do|have|perform))?|"
    r" (?:makes|uses|does|has|performs))\s*$"
)
_AGENT_TOO = re.compile(r"^[^.!?;]{0,80}\b(?:or|and|nor) (?:by |from )?(?:you|yourself|the agent|jaeger)\b")


def _restricts_agent(pattern, text: str) -> bool:
    for match in pattern.finditer(text):
        after = text[match.end():]
        before = text[max(0, match.start() - 60):match.start()]
        scoped = _ARTIFACT_AFTER.search(after) or _ARTIFACT_BEFORE.search(before)
        if not scoped or _AGENT_TOO.search(after):
            return True
    return False


def offline_scope(prompt: str) -> str:
    """Recognize a restriction in the original request, before file expansion or steering."""
    text = " ".join(str(prompt).casefold().replace("’", "'").split())
    if _restricts_agent(_NO_NETWORK, text):
        return "offline"
    if _restricts_agent(_OFFLINE, text):
        return "loopback" if _LOCAL_SERVER.search(text) else "offline"
    return ""


def offline_tools(rt, workspace, scope: str, *, session_id: str = "", prompt: str = ""):
    """Build the ordinary registry with narrower capabilities for just one request."""
    from jaeger_authority import DisabledProcessSandbox, default_os_sandbox
    from jaeger_contracts import AutonomyMode
    from jaeger_tools import ToolRegistry, register_builtin_tools

    mode = rt._autonomy_mode
    if mode == AutonomyMode.FULL_ACCESS:
        mode = AutonomyMode.WORKSPACE_SANDBOX
    shell = rt.tools.get_spec("shell") is not None and not rt.portable_core
    try:
        sandbox = default_os_sandbox(workspace_only=True, allow_loopback=scope == "loopback") if shell else DisabledProcessSandbox()
    except PermissionError:
        shell = False
        sandbox = DisabledProcessSandbox()
    from .offline_preservation import PreservingSandbox, protected_inputs

    protected = protected_inputs(workspace, prompt)
    if protected:
        sandbox = PreservingSandbox(sandbox, protected)
    registry = ToolRegistry(
        workspace=workspace, policy=rt.policy, sandbox=sandbox, autonomy_mode=mode,
        approval_handler=rt._request_tool_approval, allowed_tools=frozenset(name for name in _LOCAL_TOOLS if rt.tools.get_spec(name)),
        proposal_context={"workspace_only": True},
    )
    register_builtin_tools(
        registry, workspace=workspace, include_macos=False, include_process_tools=shell, read_only_subpaths=protected,
        allow_network=False, shell_timeout_s=45.0,
    )
    if shell and session_id:
        from .runtime_modules.worker_terminal import register_offline_terminal

        register_offline_terminal(rt, registry, workspace, session_id, scope, sandbox)
    return registry


def local_model_endpoint(url: str) -> bool:
    """Keep setup recommendations and offline admission on the same loopback boundary."""
    from urllib.parse import urlsplit

    from jaeger_models.http_transport import is_loopback

    try:
        endpoint = urlsplit(url)
        return (
            endpoint.scheme in {"http", "https"}
            and endpoint.username is None
            and endpoint.port != 0
            and is_loopback(url)
        )
    except ValueError:
        logging.getLogger(__name__).warning("Invalid inference endpoint. Declining on-device classification.")
        return False


def offline_model(model) -> bool:
    """A user-selected name alone is not evidence of an on-device route."""
    from pathlib import Path

    from jaeger_models import (
        OllamaModel,
        OpenAICompatModel,
        ReplayModel,
        StickyFallbackModel,
        is_cloud_model_id,
    )
    from jaeger_models.llama_server import WarmLlamaServerModel
    from jaeger_models.local_engine import (
        LlamaCppChatModel,
        MlxLocalModel,
        resolve_mlx_source,
    )

    if isinstance(model, StickyFallbackModel):
        legs = [model.primary, *getattr(model, "fallbacks", ())]
        return bool(legs) and all(offline_model(leg) for leg in legs)
    if isinstance(model, OllamaModel) and model.declared_cloud:
        return False
    if isinstance(model, ReplayModel):
        return not is_cloud_model_id(model.name)
    if isinstance(model, LlamaCppChatModel):
        return True
    if isinstance(model, WarmLlamaServerModel):
        url = str(getattr(model, "base_url", "") or getattr(model, "_base_url", "") or "")
        return bool(url) and local_model_endpoint(url)
    if isinstance(model, MlxLocalModel):
        source = resolve_mlx_source(model.model_id, model._state_dir)
        return (Path(source) / "config.json").is_file()
    if isinstance(model, (OllamaModel, OpenAICompatModel)) and not is_cloud_model_id(model.model_id):
        return local_model_endpoint(model._base_url)
    return False


@dataclass(frozen=True)
class ClientControls:
    tools_enabled: bool = True
    helpers_enabled: bool = True
    read_only_tools: bool = False
    disabled_tools: tuple[str, ...] = ()
    max_iterations: int | None = None
    max_tool_calls: int | None = None
    system_prompt: str = ""
    model: str = ""
    capability_tier: str = ""
    offline_only: bool = False
    focused_context: bool = False

    @classmethod
    def parse(cls, value):
        if value is None:
            return cls()
        if not isinstance(value, dict) or set(value) - set(cls.__dataclass_fields__):
            raise ValueError("Unknown client controls")
        for key in ("tools_enabled", "read_only_tools", "helpers_enabled", "offline_only", "focused_context"):
            if key in value and not isinstance(value[key], bool):
                raise ValueError(f"{key} must be boolean")
        for key in ("max_iterations", "max_tool_calls"):
            if key in value and value[key] is not None and (type(value[key]) is not int or not 1 <= value[key] <= 256):
                raise ValueError(f"{key} must be an integer between 1 and 256")
        disabled = value.get("disabled_tools", [])
        if not isinstance(disabled, (list, tuple)) or len(disabled) > 1000 or any(not isinstance(n, str) or len(n) > 200 for n in disabled):
            raise ValueError("disabled_tools must contain tool names")
        prompt = value.get("system_prompt", "")
        if not isinstance(prompt, str) or len(prompt) > 50000:
            raise ValueError("Instructions must be at most 50000 characters")
        model = value.get('model', '')
        if not isinstance(model, str) or len(model) > 300:
            raise ValueError('Model must be a Gateway model ID of at most 300 characters')
        raw_tier = value.get('capability_tier', '')
        if not isinstance(raw_tier, str) or len(raw_tier) > 64:
            raise ValueError('capability_tier must be a string of at most 64 characters')
        norm_tier = ''
        if raw_tier.strip():
            from jaeger_models import normalize_capability_tier
            resolved_tier = normalize_capability_tier(raw_tier)
            if resolved_tier is None:
                raise ValueError(f'Unknown capability_tier: {raw_tier!r}')
            norm_tier = resolved_tier
        return cls(
            tools_enabled=value.get("tools_enabled", True),
            helpers_enabled=value.get("helpers_enabled", True),
            read_only_tools=value.get("read_only_tools", False),
            disabled_tools=tuple(disabled),
            max_iterations=value.get("max_iterations"),
            max_tool_calls=value.get("max_tool_calls"),
            system_prompt=prompt, model=model, capability_tier=norm_tier,
            focused_context=value.get("focused_context", False),
            offline_only=value.get("offline_only", False),
        )

    def for_scope(self, prompt: str, scope: str) -> ClientControls:
        """A parent-directed offline write must never become a local substitute."""
        if scope and re.search(
            r"""(?:^|[.!?;]\s+|\n)(?:please\s+)?(?:create|write|save|append|edit|overwrite)\s+"""
            r"""(?:(?:to|the|a|file|at|into)\s+){0,4}[`'"]?\.\./""",
            prompt.strip(), re.IGNORECASE,
        ):
            return replace(self, read_only_tools=True, helpers_enabled=False)
        return self

    def budget(self, existing, workflow=None):
        # Apply explicit caller ceilings last, including on goal/planning turns.
        if workflow and workflow.get("boost_budget"):
            goal = workflow.get("goal_mode")
            existing = {
                **existing,
                "max_steps": max(int(existing["max_steps"]), 80),
                "extra_slices": max(int(existing["extra_slices"]), 5 if goal else 4),
                "max_tool_calls": max(int(existing["max_tool_calls"]), 280 if goal else 220),
            }
        return {**existing,
                "extra_slices": 0 if self.max_iterations is not None else existing.get("extra_slices", 0),
                "max_steps": min(existing["max_steps"], self.max_iterations or existing["max_steps"]),
                "max_tool_calls": min(existing["max_tool_calls"], self.max_tool_calls or existing["max_tool_calls"])}


# Keys a caller may set through the X-Jaeger-Client-Controls header on the OpenAI-compatible
# route. Every one of them can only narrow a turn (fewer tools, fewer steps); keys that change the
# model or the instructions are refused so the header can never widen what a turn may do.
HEADER_CONTROL_KEYS = frozenset({
    "tools_enabled", "helpers_enabled", "read_only_tools", "disabled_tools", "max_iterations", "max_tool_calls",
})


def restrictive_header_controls(raw: str | None) -> dict | None:
    """Parse X-Jaeger-Client-Controls (a JSON object) into client controls, or None when absent.

    Used by worker lanes (for example the Hermes kanban lane) that must run Jaeger without shell.
    Raises ValueError for malformed JSON, non-object values, unknown or widening keys.
    """
    if raw is None or not raw.strip():
        return None
    try:
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise TypeError("Expected object")
    except (ValueError, TypeError) as exc:
        raise ValueError("X-Jaeger-Client-Controls must be a JSON object") from exc
    extra = sorted(set(value) - HEADER_CONTROL_KEYS)
    if extra:
        raise ValueError("X-Jaeger-Client-Controls accepts only restricting keys; refused: " + ", ".join(extra))
    ClientControls.parse(value)
    return value


def requires_owner_context(name: str) -> bool:
    """Workers and separate identities cannot inherit the owner's history."""
    return name.startswith(("memory_", "session_", "owner_", "learning_", "character_", "jaeger_settings_")) or name in {
        "save_operator_calibration", "switch_character", "persistent_goals", "execute_with_tools",
        "intake_search", "commitments_list",
    }


_CURRENT_CHAT_TOOLS = frozenset({"session_search", "session_reset"})


class ClientToolGate:
    name = "client_tool_gate"

    def __init__(
        self, controls: ClientControls, tools, *, scope: frozenset[str] | None = None,
        offline: str = "", session_id: str = "", owner_recall: bool = False,
        channel_agent: str = "",
    ):
        self.controls, self.tools = controls, tools
        self.scope = scope
        self.offline = offline
        self.session_id = session_id
        self.channel_agent = channel_agent
        self.owner_recall = owner_recall

    def list_tools(self, *, query: str | None = None):
        """Expose the same turn-local boundary to routing and execution."""
        list_fn = getattr(self.tools, "list_tools", None)
        if not callable(list_fn):
            return []
        rows = list_fn(query=query) if query else list_fn()
        return [row for row in rows if self._permitted(row["name"])]

    def get_spec(self, name):
        return self.tools.get_spec(name) if self._permitted(name) else None

    def execute(self, tool_name, arguments):
        return self.on_tool_call(None, tool_name, arguments, self.tools.execute)

    def _permitted(self, name):
        # A model cannot authorize access to other chats by supplying an ID.
        if name in {"chat_tasks", "chat_task_control"} and not (self.owner_recall and self.session_id):
            return False
        if name == "channel_recall" and not (self.session_id and self.channel_agent):
            return False
        if name.startswith("session_") and (not self.session_id or name not in _CURRENT_CHAT_TOOLS):
            return False
        if self.offline and name not in _LOCAL_TOOLS:
            return False
        if self.scope is not None and name not in self.scope:
            return False
        controls = self.controls
        if not controls.tools_enabled or name in controls.disabled_tools:
            return False
        if controls.read_only_tools:
            spec = self.tools.get_spec(name)
            if not (spec and spec.read_only):
                return False
        if name in {"execute_with_tools", "spawn_agent", "delegate_task", "chat_task_control"}:
            return controls.helpers_enabled and not (controls.disabled_tools or controls.read_only_tools)
        return True

    def _filter_discovery(self, result: ToolResult) -> ToolResult:
        # The project registry can be shared by multiple chats. Filter
        # discovery and automatic promotions without mutating the registry.
        if not result.ok:
            return result
        try:
            data = json.loads(result.output)
            visible = [row for row in data["tools"] if self._permitted(row["name"])]
        except (KeyError, TypeError, ValueError):
            return ToolResult(result.tool_name, False, error="Invalid tool discovery response.")
        data["tools"] = visible
        if "count" in data:
            data["count"] = len(visible)
        return replace(
            result, output=json.dumps(data, ensure_ascii=False),
            metadata={**result.metadata, "matched_tools": [row["name"] for row in visible]},
        )

    def on_model_call(self, ctx, call_next):
        return call_next(ctx)

    def on_tool_call(self, ctx, tool_name, arguments, call_next):
        name = tool_name
        args = arguments
        if tool_name == "tool_call":
            schemas = {row["name"]: row.get("schema") or {} for row in self.list_tools()}
            name, args, error = extract_tool_call(arguments if isinstance(arguments, Mapping) else {}, schemas)
            if error or not name or name == "tool_call":
                return ToolResult(tool_name=tool_name, ok=False, error=error or "Recursive tool_call is disabled.")
        if self.offline and (name not in _LOCAL_TOOLS or (name == "shell" and args.get("unsandboxed"))):
            return ToolResult(tool_name, False, error="Offline task. Use local workspace file tools or sandboxed shell only.")
        if not self._permitted(name) or not self._permitted(tool_name):
            return ToolResult(tool_name=tool_name, ok=False, error="This tool is disabled by the conversation's tool controls.")
        if name in {"chat_tasks", "chat_task_control"}:
            from .owner_recall import SEARCH_SCOPE

            token = SEARCH_SCOPE.set((self.session_id, ""))
            try:
                dispatch = {"name": name, "arguments": args} if tool_name == "tool_call" else args
                return call_next(tool_name, dispatch)
            finally:
                SEARCH_SCOPE.reset(token)
        if name == "channel_recall":
            from .channel_recall import SCOPE

            token = SCOPE.set((self.session_id, self.channel_agent))
            try:
                dispatch = {"name": name, "arguments": args} if tool_name == "tool_call" else args
                return call_next(tool_name, dispatch)
            finally:
                SCOPE.reset(token)
        if name == "session_search" and self.owner_recall and isinstance(args, Mapping):
            from .owner_recall import SEARCH_SCOPE

            target = args.get("session_id") or ""
            if not isinstance(target, str):
                return ToolResult(tool_name, False, error="Invalid session identifier.")
            # Pin the forwarded arguments so loss of execution context can only narrow access.
            pinned = {**args, "session_id": self.session_id}
            dispatch = {"name": name, "arguments": pinned} if tool_name == "tool_call" else pinned
            token = SEARCH_SCOPE.set((self.session_id, target))
            try:
                return call_next(tool_name, dispatch)
            finally:
                SEARCH_SCOPE.reset(token)
        if name in _CURRENT_CHAT_TOOLS:
            if not isinstance(args, Mapping) or args.get("session_id", self.session_id) != self.session_id:
                return ToolResult(tool_name, False, error="Only the active conversation is available to this tool.")
            args = {**args, "session_id": self.session_id}
        # Forward precisely the arguments checked above, including aliases
        # and serialized arguments supplied through the progressive bridge.
        dispatch = {"name": name, "arguments": args} if tool_name == "tool_call" else args
        result = call_next(tool_name, dispatch)
        return self._filter_discovery(result) if name in {"tool_search", "tool_describe"} else result

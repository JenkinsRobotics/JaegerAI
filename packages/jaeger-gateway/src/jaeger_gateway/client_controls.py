"""Optional per-run client restrictions. These never expand Gateway authority.

The default empty controls preserve the existing loop's behavior. A desktop UI
may narrow tool admission or reduce a work budget without changing other clients.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Mapping

from jaeger_contracts import ToolResult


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

    @classmethod
    def parse(cls, value):
        if value is None:
            return cls()
        if not isinstance(value, dict) or set(value) - set(cls.__dataclass_fields__):
            raise ValueError("Unknown client controls")
        for key in ("tools_enabled", "read_only_tools", "helpers_enabled"):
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
        return cls(**{**value, "disabled_tools": tuple(disabled)})

    def budget(self, existing):
        return {**existing,
                "extra_slices": 0 if self.max_iterations is not None else existing.get("extra_slices", 0),
                "max_steps": min(existing["max_steps"], self.max_iterations or existing["max_steps"]),
                "max_tool_calls": min(existing["max_tool_calls"], self.max_tool_calls or existing["max_tool_calls"])}


class ClientToolGate:
    def __init__(self, controls: ClientControls, tools):
        self.controls, self.tools = controls, tools

    def on_model_call(self, ctx, call_next):
        return call_next(ctx)

    def on_tool_call(self, ctx, tool_name, arguments, call_next):
        controls = self.controls
        if tool_name == "tool_call" and isinstance(arguments, Mapping):
            cur: Mapping[str, Any] = arguments
            for _ in range(2):
                cand = str(cur.get("name") or cur.get("tool") or cur.get("tool_name") or cur.get("function") or "").strip()
                if cand:
                    break
                nested = cur.get("arguments") or cur.get("args") or cur.get("params") or cur.get("parameters") or cur.get("input")
                if isinstance(nested, str):
                    try:
                        nested = json.loads(nested)
                    except Exception:  # noqa: BLE001
                        break
                if isinstance(nested, Mapping):
                    cur = nested
                else:
                    break
            name = str(cur.get("name") or cur.get("tool") or cur.get("tool_name") or cur.get("function") or "").strip()
        else:
            name = tool_name
        spec = self.tools.get_spec(name)
        restricted = not controls.tools_enabled or controls.read_only_tools or bool(controls.disabled_tools)
        denied = (not controls.tools_enabled or name in controls.disabled_tools or tool_name in controls.disabled_tools
                  or (controls.read_only_tools and not (spec and spec.read_only))
                  or ((restricted or not controls.helpers_enabled) and name in {"execute_with_tools", "spawn_agent", "delegate_task"}))
        if denied:
            return ToolResult(tool_name=tool_name, ok=False, error="This tool is disabled by the conversation's tool controls.")
        return call_next(tool_name, arguments)

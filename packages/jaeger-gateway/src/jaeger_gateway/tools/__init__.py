"""Domain-partitioned Gateway platform tool packs (aligned with DomainToolsetRouter)."""

from __future__ import annotations

import json as _json
from collections.abc import Callable, Mapping
from typing import Any

from jaeger_contracts import ToolResult
from jaeger_tools import ToolSpec

from ..permissions import is_external_effect_tool
from ..runtime_modules.runtime_config_helpers import legacy_addon_available
import logging
logger = logging.getLogger(__name__)

ToolRegFn = Callable[..., None]


def make_tool_registrar(runtime: Any, *, registry: Any = None) -> ToolRegFn:
    """Create the shared tool registration helper preserving portable_core filtering and ToolSpec metadata."""

    def _ok(tool_name: str, obj: Any) -> ToolResult:
        return ToolResult(tool_name=tool_name, ok=True, output=_json.dumps(obj, ensure_ascii=False, indent=2))

    def _reg(
        name: str,
        description: str,
        schema: dict[str, Any],
        fn: Any,
        *,
        read_only: bool = False,
        source: str = "platform",
        enabled_when: Callable[[], bool] | None = None,
    ) -> None:
        if runtime.portable_core and name.startswith(("pty_", "droid_", "jp01_", "nexus_", "apple_")):
            return
        if source == "jaeger-embodiment-minecraft" and not legacy_addon_available(runtime, "jaeger_embodiment_minecraft"):
            return

        def _wrapped(args: Mapping[str, Any]) -> ToolResult:
            try:
                if enabled_when is not None and not enabled_when():
                    return ToolResult(tool_name=name, ok=False, error="Plugin disabled. Check Settings → Plugins.")
                result = fn(args)
                if name == "extension_call" and result.get("ok") is False:
                    return ToolResult(tool_name=name, ok=False, error=_json.dumps(result, ensure_ascii=False))
                return _ok(name, result)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
                return ToolResult(tool_name=name, ok=False, error=str(exc))

        target = runtime.tools if registry is None else registry
        external = is_external_effect_tool(name, source=source)
        target.register(
            ToolSpec(
                name=name,
                description=description,
                schema=schema,
                handler=_wrapped,
                read_only=read_only and not external,
                tier="external_effect" if external else "read_only" if read_only else "write_local",
                source=source,
                enabled_when=enabled_when,
            )
        )

    return _reg


def register_all_platform_tools(runtime: Any) -> None:
    """Register all 8 domain tool packs + orchestration/schedule tools onto runtime.tools."""
    from ..clarifications import register_clarification_tool
    from ..runtime_modules.intake_runtime_service import register_intake_tools
    from .tools_apple_pim import register_apple_pim_tools
    from .tools_coding_workspace import register_coding_workspace_tools
    from .tools_core_chat import register_core_chat_tools
    from .tools_droid_vision import register_droid_vision_tools
    from .tools_grokbot_team import register_grokbot_team_tools
    from .tools_home_control import register_home_control_tools
    from .tools_knowledge_unified import register_knowledge_unified_tools
    from .tools_mail_steward import register_mail_steward_tools
    from .tools_media_browser import register_media_browser_tools
    from .tools_memory_goals import register_memory_goals_tools
    from .tools_orchestration_schedule import register_orchestration_schedule_tools
    from .tools_personal_life import register_personal_life_tools
    from .tools_remote_nodes import register_remote_nodes_tools
    from .tools_workspace_extensions import register_workspace_extension_tools
    from .tools_workspace_intelligence import register_workspace_intelligence_tools
    from .tools_workout import register_workout_tools
    from .tools_worldview import register_worldview_tools

    reg = make_tool_registrar(runtime)
    register_droid_vision_tools(runtime, reg)
    register_media_browser_tools(runtime, reg)
    from .tools_youtube import register_youtube_tools

    register_youtube_tools(runtime, reg)
    register_core_chat_tools(runtime, reg)
    register_clarification_tool(runtime)
    register_coding_workspace_tools(runtime, reg)
    register_home_control_tools(runtime, reg)
    register_apple_pim_tools(runtime, reg)
    register_mail_steward_tools(runtime, reg)
    register_remote_nodes_tools(runtime, reg)
    register_memory_goals_tools(runtime, reg)
    if getattr(runtime, "module_status", None) is not None:
        from .tools_module_status import register_module_status_tools
        register_module_status_tools(runtime, reg)
    from .tools_work_live import register_work_live_tools
    register_work_live_tools(runtime, reg)
    register_intake_tools(runtime, reg)
    register_knowledge_unified_tools(runtime, reg)
    register_personal_life_tools(runtime, reg)
    register_orchestration_schedule_tools(runtime, reg)
    register_grokbot_team_tools(runtime, reg)
    register_worldview_tools(runtime, reg)
    register_workspace_extension_tools(runtime, reg)
    register_workspace_intelligence_tools(runtime, reg)
    register_workout_tools(runtime, reg)


__all__ = ["ToolRegFn", "make_tool_registrar", "register_all_platform_tools"]

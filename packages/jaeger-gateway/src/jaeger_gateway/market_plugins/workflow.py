"""Installed entry point for a Gateway-owned workflow. Loaded only by PluginRuntime."""

import os
from importlib import import_module
from importlib.util import find_spec

from jaeger_gateway.workflow_catalog import WORKFLOWS


class ToolPack:
    """Keep original tool ownership, metadata, policy and per-workspace limits."""

    def __init__(self, key):
        self.key = key
        self.specs = []
        self.host = None

    def attach(self, host):
        from jaeger_gateway.tools import make_tool_registrar
        from jaeger_gateway.runtime_modules.runtime_config_helpers import (
            legacy_addon_available,
        )

        if self.host is not None:
            self.close()
        self.host = host
        key = self.key
        if key == "minecraft":
            if not legacy_addon_available(host, "jaeger_embodiment_minecraft"):
                raise ValueError(
                    "Minecraft requires the full runtime and optional workers."
                )
            from jaeger_embodiment_minecraft import (
                MinecraftEmbodiment,
                MinecraftSkillLibrary,
            )

            host.minecraft_skills = MinecraftSkillLibrary(host.state_dir)
            host.minecraft = MinecraftEmbodiment(host.state_dir)
            if host.governor.snapshot().get("estop_active"):
                host.minecraft.estop("Global E-Stop")
        if key == "worldview":
            if os.environ.get("JAEGER_WORLDVIEW_ENABLED", "1").strip().lower() in (
                "0",
                "false",
                "no",
                "off",
            ):
                raise ValueError("Worldview is disabled by this Gateway's environment.")
            from jaeger_worldview import WorldviewService

            host.worldview = WorldviewService(
                enabled=True,
                estop_checker=lambda: bool(
                    host.governor.snapshot().get("estop_active")
                ),
            )
        pack = {
            "fitness-coach": "workout",
            "personal-finance": "personal_life",
            "shopping-travel": "personal_life",
            "mail-manager": "mail_steward",
            "smart-home": "home_control",
            "worldview": "worldview",
            "minecraft": "minecraft",
            "avatar-production": "avatar_production",
        }.get(key)
        if pack is None:
            return
        module = import_module(f"jaeger_gateway.tools.tools_{pack}")
        register = getattr(module, f"register_{pack}_tools")

        def enabled():
            return host.plugin_runtime.service(key, "workflow") is self

        def reg(name, *a, **kw):
            if name not in WORKFLOWS[key].tools:
                return
            make_tool_registrar(host, registry=self)(
                name, *a, enabled_when=enabled, **kw
            )

        register(host, reg)
        if {s.name for s in self.specs} != set(WORKFLOWS[key].tools):
            raise ValueError(f"Required tool pack unavailable for {key}.")
        with host._session_tool_registries_lock:
            for registry in (host.tools, *host._session_tool_registries.values()):
                for spec in self.specs:
                    registry.register(spec)

    def register(self, spec):
        self.specs.append(spec)

    def close(self):
        host = self.host
        self.host = None
        if host is None:
            return
        with host._session_tool_registries_lock:
            for registry in (host.tools, *host._session_tool_registries.values()):
                for spec in self.specs:
                    registry.unregister(spec)
        self.specs.clear()
        if self.key == "mail-manager" and host.mail_steward is not None:
            host.mail_steward.cancel_active_cycle()
        if (
            self.key == "avatar-production"
            and host.plugin_runtime.stop_avatar is not None
        ):
            host.plugin_runtime.stop_avatar()
        if self.key == "fitness-coach":
            from jaeger_gateway.runtime_modules.workout_session import (
                WorkoutSessionService,
            )

            WorkoutSessionService(host.store).recover_on_restart()
        if self.key == "minecraft":
            game = host.minecraft
            host.minecraft = host.minecraft_skills = None
            if game is not None:
                try:
                    game.pause(reason="Plugin disabled")
                finally:
                    game.close()
        if self.key == "worldview":
            host.worldview = None


def register(ctx):
    key = ctx.plugin_id
    spec = WORKFLOWS[key]
    missing = [
        dep.replace("_", "-") for dep in spec.dependencies if find_spec(dep) is None
    ]
    if missing:
        raise ValueError("Install the optional packages: " + ", ".join(missing))
    if key in {"camera-production", "avatar-production"}:
        from jaeger_gateway.market_plugins.production import register_media

        register_media(ctx)
    if key == "youtube-publisher":
        from jaeger_gateway.market_plugins.publisher import register_publisher

        register_publisher(ctx)
    ctx.register_service("workflow", ToolPack(key))

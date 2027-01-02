"""One catalog for optional workflow ownership across tools, HTTP and Settings."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Workflow:
    title: str
    category: str
    description: str
    tools: tuple[str, ...]
    routes: tuple[str, ...] = ()
    extension_tools: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    owner_page: str = ""


WORKFLOWS = {
    "avatar-production": Workflow(
        "Avatar Production Studio",
        "creative",
        "Render narrated presenter videos with animated scenes, capture performances and composite local footage.",
        ("avatar_express", "avatar_packs", "avatar_perform", "avatar_hud"),
        # Home uses the core voice loop even without the optional production tools.
        ("/v1/avatar/perform", "/v1/avatars/packs"),
        ("composite_avatar", "render_presenter"),
        ("jaeger_avatar",),
        owner_page="record",
    ),
    "camera-production": Workflow(
        "Camera Production",
        "creative",
        "Scan local Insta360 footage and export stitched MP4 using VideoToolbox or CPU encoding.",
        (),
        extension_tools=("camera_intake", "camera_export"),
        dependencies=("jaeger_youtube",),
    ),
    "youtube-publisher": Workflow(
        "YouTube Publisher",
        "creative",
        "Prepare a review MP4 for private upload or scheduled publication. Requires separate owner confirmation and OAuth.",
        (),
        extension_tools=("prepare_upload", "channel_analytics"),
        dependencies=("jaeger_youtube",),
        owner_page="studio",
    ),
    "fitness-coach": Workflow(
        "Fitness Coach",
        "personal",
        "Manage workout sessions, cue timing, rest periods and saved preferences.",
        ("workout_status", "workout_manage"),
        ("/v1/presence/workouts",),
    ),
    "personal-finance": Workflow(
        "Personal Finance",
        "personal",
        "Review budgets, transactions and upcoming bills. Propose changes for owner review.",
        ("finance_overview", "finance_propose_mutation"),
        ("/v1/life/finance",),
        dependencies=("jaeger_finance",),
    ),
    "shopping-travel": Workflow(
        "Shopping & Travel",
        "personal",
        "Track prices and shopping watchlists. Plan trips and itineraries without purchases.",
        ("shopping_watchlist", "travel_itinerary"),
        ("/v1/life/shopping", "/v1/life/travel"),
        dependencies=("jaeger_shopping", "jaeger_travel"),
    ),
    "smart-home": Workflow(
        "Smart Home",
        "devices",
        "Connect Apple Home, Shortcuts and the desk lamp. Existing device permissions still apply.",
        ("apple_home", "desk_light"),
        ("/v1/integrations/apple-home",),
    ),
    "mail-manager": Workflow(
        "Mail Manager",
        "productivity",
        "Manage Apple Mail and Mail Steward. Automatic processing has its own opt-in and account protections.",
        (
            "read_mail",
            "plan_mail_triage",
            "move_mail",
            "mark_mail",
            "mail_steward",
            "mail_discover",
            "mail_list",
            "mail_read",
            "mail_plan",
            "mail_index",
            "mail_vip_diagnostics",
            "mail_pilot",
            "mail_move",
            "mail_archive",
            "mail_delete",
            "mail_tag",
        ),
        ("/v1/addons/mail-steward",),
    ),
    "minecraft": Workflow(
        "Minecraft",
        "games",
        "Connect the game client, inspect the world and manage cooperative play.",
        ("minecraft_status", "minecraft_act"),
        ("/v1/embodiment/minecraft",),
        dependencies=("jaeger_embodiment_minecraft",),
    ),
    "worldview": Workflow(
        "Worldview",
        "research",
        "Explore events and focus geographic layers in the current session.",
        (
            "worldview_get_selected_event",
            "worldview_list_events",
            "worldview_focus_event",
            "worldview_set_layer_visibility",
        ),
        ("/v1/worldview",),
        dependencies=("jaeger_worldview",),
    ),
}
MANAGED_IDS = frozenset(WORKFLOWS) | {"youtube-director", "generative-studio"}
LEGACY_ALIASES = {
    "avatar": "avatar-production",
    "minecraft": "minecraft",
    "worldview": "worldview",
    "youtube": "youtube-director",
    "creator": "youtube-director",
}


def active(plugins, pid):
    return plugins.service(pid, "workflow") is not None


def bind_switches(modules, plugins):
    modules.bind_plugin(
        "youtube_studio",
        lambda: plugins.service("youtube-director", "studio") is not None,
    )
    for pid in ("minecraft", "worldview"):
        modules.bind_plugin(pid, lambda key=pid: active(plugins, key))
    modules.bind_plugin(
        "finance_life",
        lambda: any(
            active(plugins, key)
            for key in ("personal-finance", "shopping-travel", "fitness-coach")
        ),
    )


def workflow_middleware(plugins):
    from aiohttp import web

    paths = [(prefix, key) for key, spec in WORKFLOWS.items() for prefix in spec.routes]

    @web.middleware
    async def guard(request, handler):
        resource = request.match_info.route.resource
        path = resource.canonical if resource else request.path
        if request.match_info.get("body") == "minecraft":
            path = "/v1/embodiment/minecraft"
        for prefix, key in paths:
            if (path == prefix or path.startswith(prefix + "/")) and not active(
                plugins, key
            ):
                return web.json_response(
                    {
                        "ok": False,
                        "code": "plugin_disabled",
                        "error": f"Enable {WORKFLOWS[key].title} in Settings → Plugins.",
                    },
                    status=403,
                )
        return await handler(request)

    return guard


class LiveMinecraft:
    """Resolve the device on each call, including after uninstall/reinstall."""

    def __init__(self, runtime):
        self.runtime = runtime

    def __getattr__(self, name):
        device = self.runtime.minecraft
        if device is not None:
            return getattr(device, name)
        if name == "paused":
            return True
        if name in ("observe", "estop", "release_estop"):
            return lambda *args, **kwargs: {}
        raise AttributeError(name)


def wire_workflows(app, plugins, extensions, mail_auth):
    from .market_plugins.owner_pages import register_owner_pages
    from .routes_publisher import register_publisher_routes
    from .routes_avatar_loop import AVATAR_LOOP_MANAGER_KEY

    app.middlewares.append(workflow_middleware(plugins))
    extensions.bind_plugins(plugins)
    if mail_auth is not None:
        mail_auth.plugin_enabled = lambda: active(plugins, "mail-manager")
    register_publisher_routes(app, plugins)
    register_owner_pages(app, plugins)

    def stop_avatar():
        manager = app.get(AVATAR_LOOP_MANAGER_KEY)
        if manager is not None:
            manager.stop_all()

    plugins.stop_avatar = stop_avatar

"""Compatibility endpoints resolve the current Settings-owned Director on every request."""

from functools import cached_property
from typing import Any

from aiohttp import web

DIRECTOR_ID = "youtube-director"
DISABLED = "Install and enable YouTube Director in Settings → Plugins."


def director(runtime: Any):
    plugins = getattr(runtime, "plugin_runtime", None)
    return plugins.service(DIRECTOR_ID, "studio") if plugins is not None else None


def require_director(runtime: Any):
    service = director(runtime)
    if service is None:
        raise RuntimeError(DISABLED)
    return service


class StoreView:
    """Keep existing route signatures without retaining a disabled plugin's stores."""

    def __init__(self, plugins, name):
        self.plugins = plugins
        self.name = name

    def __getattr__(self, key):
        studio = self.plugins.service(DIRECTOR_ID, "studio")
        if studio is None:
            raise web.HTTPForbidden(reason=DISABLED)
        return getattr(getattr(studio, self.name), key)


class LazyFeed:
    """The general feed remains independent. Load its optional backend only on use."""

    def __init__(self, state_dir):
        self.state_dir = state_dir

    @cached_property
    def store(self):
        try:
            from jaeger_youtube.feed import FeedStore
        except ImportError as exc:
            raise web.HTTPServiceUnavailable(reason="Feed backend unavailable") from exc
        return FeedStore(self.state_dir)

    def __getattr__(self, name):
        return getattr(self.store, name)


def director_middleware(plugins):
    @web.middleware
    async def check(request, handler):
        resource = request.match_info.route.resource
        route = resource.canonical if resource is not None else ""
        protected = route.startswith("/v1/youtube/") or route in {
            "/v1/media/archive",
            "/v1/feed/items/{item_id}/promote",
        }
        if protected and plugins.service(DIRECTOR_ID, "studio") is None:
            return web.json_response(
                {"ok": False, "code": "plugin_disabled", "error": DISABLED},
                status=403,
            )
        return await handler(request)

    return check

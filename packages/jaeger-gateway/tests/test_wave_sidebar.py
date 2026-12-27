"""Offline contract tests for Nexus Market shortcut preferences."""
from contextlib import asynccontextmanager
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.store import GatewayStore

URL = "/v1/market/sidebar"


@asynccontextmanager
async def client(store, actor="owner:test", scopes=("*",)):
    @web.middleware
    async def auth(request, handler):
        request[ACTOR_KEY] = actor
        request[SCOPES_KEY] = frozenset(scopes)
        return await handler(request)

    app = web.Application(middlewares=[auth])
    if find_spec("jaeger_gateway.routes_market_sidebar"):
        from jaeger_gateway.routes_market_sidebar import register_market_sidebar_routes
        register_market_sidebar_routes(app, store)
    async with TestClient(TestServer(app)) as http:
        yield http


class SidebarTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "profile.db"
        self.store = GatewayStore(self.path)

    async def ids(self, http):
        response = await http.get(URL)
        self.assertEqual(response.status, 200)
        body = await response.json()
        self.assertIs(body["ok"], True)
        return body["ids"]

    async def change(self, http, key, added):
        payload = {"id": key, "added": added}
        response = await http.put(URL, json=payload)
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), {"ok": True, **payload})

    async def test_persistent_idempotent_and_scoped(self):
        keys = ["office", "mac", "logs", "feed", "creator", "developer", "robotics"]
        async with client(self.store) as http:
            self.assertEqual(await self.ids(http), [])
            for key in keys:
                await self.change(http, key, True)
            await self.change(http, "office", True)
        async with client(GatewayStore(self.path.with_name("other.db"))) as other:
            self.assertEqual(await self.ids(other), [])
        async with client(GatewayStore(self.path)) as reopened:
            self.assertEqual(await self.ids(reopened), keys)
            for _ in range(2):
                await self.change(reopened, "feed", False)
            self.assertEqual(await self.ids(reopened), [k for k in keys if k != "feed"])

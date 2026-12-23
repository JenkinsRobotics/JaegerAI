"""Hermes + Jaeger phone contract. No server, network, or owner state."""
import tempfile
import unittest
import json
from pathlib import Path
from types import SimpleNamespace
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from jaeger_gateway.phone_api_gateway_desktop import _register_messaging_setup_routes
from jaeger_gateway.phone_api_state import PhoneBridgeState


class Install(unittest.IsolatedAsyncioTestCase):
    async def install(self, name, status=None):
        async def auth(request):
            return None
        app = web.Application()
        hub = None if status is None else SimpleNamespace(status=lambda: status)
        with tempfile.TemporaryDirectory() as root:
            state = PhoneBridgeState(Path(root))
            _register_messaging_setup_routes(app, require_auth=auth, state=state, channel_hub=hub)
            route = next(r for r in app.router.routes() if r.resource.canonical == '/api/messaging/catalog/{name}/install' and r.method == 'POST')
            req = make_mocked_request('POST', f'/api/messaging/catalog/{name}/install', app=app, match_info={'name':name})
            result = await route.handler(req)
            saved = PhoneBridgeState(Path(root)).get_section('messaging_platforms').get(name.lower())
            return result.status, json.loads(result.body), saved

    async def test_saved_without_hub_not_live(self):
        code, data, saved = await self.install('TeLeGrAm')
        self.assertEqual(code, 200)
        self.assertTrue(saved['installed'])
        self.assertIs(data['live_connected'], False)
        self.assertIs(saved['live_connected'], False)

    async def test_configured_is_not_proof_of_connection(self):
        code, data, saved = await self.install('telegram', {'configured_adapters':['telegram'], 'supported_channels':['telegram']})
        self.assertEqual(code, 200)
        self.assertIn('telegram', data['registered_adapters'])
        self.assertIs(data['live_connected'], False)
        self.assertIs(saved['live_connected'], False)

    async def test_disconnected(self):
        code, data, saved = await self.install('telegram', {'adapters':{'telegram':{'connected':False}}})
        self.assertEqual(code, 200)
        self.assertIs(data['live_connected'], False)
        self.assertIs(saved['live_connected'], False)

    async def test_unknown_not_saved(self):
        code, data, saved = await self.install('not-a-real-channel', {'supported_channels':['telegram'], 'configured_adapters':[]})
        self.assertEqual((code in (400,404), saved), (True, None))

if __name__ == '__main__':
    unittest.main()

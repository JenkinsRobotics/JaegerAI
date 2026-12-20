import unittest
from aiohttp.test_utils import AioHTTPTestCase
from bridge import app, MODEL

class TestBridge(AioHTTPTestCase):
    async def get_application(self):
        return app('unit-only')

    async def test_subscription_models(self):
        from unittest.mock import patch
        from aiohttp import web
        headers = {'Authorization': 'Bearer unit-only'}
        r = await self.client.get('/v1/models', headers=headers)
        self.assertEqual({m['id'] for m in (await r.json())['data']}, {MODEL, 'grok-4.7'})
        with patch('bridge.complete', return_value=web.json_response({})) as send:
            r = await self.client.post('/v1/chat/completions', headers=headers,
                json={'model': 'grok-4.7', 'messages': [{'role':'user','content':'test'}]})
            self.assertEqual(r.status, 200)
            send.assert_awaited_once()

    async def test_limit_fallback(self):
        from unittest.mock import patch
        from aiohttp import web
        with patch('bridge.complete', side_effect=[web.HTTPTooManyRequests(), web.json_response({})]) as send:
            r = await self.client.post('/v1/chat/completions', headers={'Authorization':'Bearer unit-only'},
                json={'model': MODEL, 'messages': [{'role':'user','content':'test'}]})
            self.assertEqual(r.status, 200)
            self.assertEqual([c.args[1]['model'] for c in send.await_args_list], [MODEL, 'grok-4.7'])

    def test_local_config(self):
        import bridge
        self.assertTrue(hasattr(bridge, 'local_auth'))
        with self.assertRaises(ValueError):
            bridge.local_auth({'OPENAI_BASE_URL': 'https://api.openai.com/v1', 'OPENAI_API_KEY':'a'*40})
        self.assertEqual(bridge.local_auth({'OPENAI_BASE_URL':'http://127.0.0.1:33428/v1', 'OPENAI_API_KEY':'x'*40}), 'x'*40)

    async def test_restricted(self):
        for headers,model,status in [({},MODEL,401),({'Authorization':'Bearer unit-only'},'other',400)]:
            r=await self.client.post('/v1/chat/completions',headers=headers,json={'model':model,'messages':[{'role':'user','content':'test'}]})
            self.assertEqual(r.status,status)

if __name__=='__main__': unittest.main()

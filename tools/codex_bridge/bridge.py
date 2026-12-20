"""Loopback Jaeger Chat Completions adapter. Uses Hermes runtime, never runs tools."""
import asyncio
import json
import secrets
from pathlib import Path
from typing import cast
from dotenv import dotenv_values
from openai.types.responses import ResponseInputParam, ToolParam

import openai
from aiohttp import web
from agent.codex_responses_adapter import _chat_messages_to_responses_input, _responses_tools
from hermes_cli.runtime_provider import resolve_runtime_provider

MODEL = 'gpt-6.3-astra'
BASE = 'https://chatgpt.com/backend-api/codex'


ROUTES = {
    MODEL: ('openai-codex', BASE),
    'grok-4.7': ('xai-oauth', 'https://cli-chat-proxy.grok.com/v1'),
}


def resolve(model):
    provider, base = ROUTES[model]
    c = resolve_runtime_provider(requested=provider, target_model=model)
    if c['provider'] != provider or c['base_url'].rstrip('/') != base or not c['api_key']:
        raise RuntimeError('Subscription sign-in unavailable')
    return c['api_key']


async def complete(req, data):
    model = data['model']
    _, base = ROUTES[model]
    messages = data['messages']
    instructions = '\n'.join(str(m['content']) for m in messages if m['role'] == 'system')
    items = _chat_messages_to_responses_input([m for m in messages if m['role'] != 'system'], drop_replay_item_ids=True)
    tools = _responses_tools(data.get('tools')) or []
    key = await asyncio.to_thread(resolve, model)
    streaming = data.get('stream') is True
    out = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
    meta = {'model': model, 'id': 'chatcmpl-' + secrets.token_hex(12)}

    async def emit(delta, finish=None, usage=None):
        row = dict(meta, object='chat.completion.chunk', choices=[dict(index=0, delta=delta, finish_reason=finish)])
        if usage:
            row['usage'] = usage
        await out.write(('data: ' + json.dumps(row) + '\n\n').encode())

    async with openai.AsyncOpenAI(api_key=key, base_url=base, max_retries=0, timeout=130) as client:
        events = await client.responses.create(model=model, instructions=instructions or 'Follow the user request.',
            input=cast(ResponseInputParam, items), tools=cast(list[ToolParam], tools),
            stream=True, store=False, reasoning={'effort': 'medium'})
        sent = False
        async for event in events:
            if event.type == 'response.created':
                if event.response.model != model:
                    raise RuntimeError('unexpected model')
                if streaming:
                    req['started'] = True
                    await out.prepare(req)
                    await emit({'role': 'assistant'})
            if event.type == 'response.output_text.delta' and streaming:
                await emit({'content': event.delta})
                sent = True
            if event.type != 'response.completed':
                continue
            r = event.response
            if r.model != model:
                raise RuntimeError('unexpected model')
            calls = [dict(id=x.call_id, type='function', function=dict(name=x.name, arguments=x.arguments))
                     for x in r.output if x.type == 'function_call']
            finish = 'tool_calls' if calls else 'stop'
            usage = (dict(prompt_tokens=r.usage.input_tokens, completion_tokens=r.usage.output_tokens,
                          total_tokens=r.usage.total_tokens) if r.usage else None)
            print(r.model, 'stream' if streaming else 'plain', finish, len(tools), flush=True)
            if streaming:
                if not sent and r.output_text:
                    await emit({'content': r.output_text})
                if calls:
                    await emit({'tool_calls': [dict(x, index=i) for i, x in enumerate(calls)]})
                await emit({}, finish, usage)
                await out.write(b'data: [DONE]\n\n')
                return out
            msg = dict(role='assistant', content=r.output_text, tool_calls=calls)
            return web.json_response(dict(meta, object='chat.completion', usage=usage,
                choices=[dict(index=0, message=msg, finish_reason=finish)]))
        raise RuntimeError('incomplete response')


def app(token):
    server = web.Application(client_max_size=8*1024*1024)
    slots = asyncio.Semaphore(3)

    async def handle(req):
        if not token or not secrets.compare_digest(req.headers.get('Authorization', ''), 'Bearer ' + token):
            raise web.HTTPUnauthorized()
        if req.method == 'GET':
            return web.json_response({'object': 'list', 'data': [{'id': name, 'object': 'model'} for name in ROUTES]})
        data = await req.json()
        if not isinstance(data.get('model'), str) or data['model'] not in ROUTES or not data.get('messages'):
            raise web.HTTPBadRequest()
        try:
            async with slots:
                try:
                    return await complete(req, data)
                except Exception as exc:
                    if (getattr(exc, 'status_code', None) != 429 or req.get('started')
                            or data['model'] != MODEL):
                        raise
                    return await complete(req, dict(data, model='grok-4.7'))
        except Exception as exc:
            status = getattr(exc, 'status_code', None) or 502
            print(type(exc).__name__, status, getattr(exc, 'param', None), flush=True)
            return web.json_response({'error': {'message': 'Subscription request failed', 'type': type(exc).__name__}}, status=status)

    server.router.add_post('/v1/chat/completions', handle)
    server.router.add_get('/v1/models', handle)
    return server


def local_auth(config):
    token = config.get('OPENAI_API_KEY') or ''
    if (config.get('OPENAI_BASE_URL') != 'http://127.0.0.1:33428/v1'
            or len(token) < 32 or token.startswith('sk-')):
        raise ValueError('Expected a dedicated loopback configuration')
    return token


if __name__ == '__main__':
    config = dotenv_values(Path.home() / '.jaeger/secrets.env', interpolate=False)
    server = app(local_auth(config))
    del config
    web.run_app(server, host='127.0.0.1', port=33428, access_log=None)
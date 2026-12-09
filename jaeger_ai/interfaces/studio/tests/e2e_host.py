"""Isolated release fixture: real Gateway, Operator and HTTP servers; replay inference."""
import asyncio
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
import threading
import time
from uuid import uuid4
from unittest.mock import patch


async def serve(root):
    # Use this checkout's standalone packages, never a second installed engine.
    repo = Path(__file__).resolve().parents[4]
    sys.path[:0] = [str(p) for p in (repo / 'packages').glob('*/src')]
    from aiohttp import web
    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_models import CallableModel, ReplayModel
    from jaeger_models.providers import _emit_delta
    from jaeger_ai.interfaces.studio.defaults import seed, PROJECT
    from jaeger_ai.interfaces.studio.gateway import Gateway
    from jaeger_ai.interfaces.studio.operator import AIOperator
    from jaeger_ai.interfaces.studio.host import create_server
    from jaeger_ai.interfaces.studio.build import DIST, FEATURES
    from jaeger_agent.ui.settings import load, save

    runtime = ModularGatewayRuntime(state_dir=root / 'gateway', workspace=root / 'workspace')
    release_model = ReplayModel([
        {'content': '', 'tool_calls': [{'id': 'release-write', 'name': 'write_file',
            'arguments': {'path': 'release-evidence.txt', 'content': 'Studio 1.0.6 end-to-end'}}]},
        {'content': 'Created release-evidence.txt through the existing Gateway.'},
    ])
    def primary_replay(messages, options):
        prompt = next((message.get('content') for message in reversed(messages) if message.get('role') == 'user'), '')
        dispatch = re.fullmatch(r'UI audit: ask Coder to verify the dispatcher brief\. Run ([0-9a-f-]+)\.', prompt) if isinstance(prompt, str) else None
        if dispatch:
            if messages[-1].get('role') == 'tool':
                return {'content': 'Assigned the dispatcher brief to Coder.'}
            return {'content': '', 'tool_calls': [{'id': 'audit-dispatch', 'name': 'coordinate_bots', 'arguments': {
                'bot_ids': ['coder'], 'message': f'Read dispatcher-brief.txt and report its exact receipt. Run {dispatch[1]}.',
                'reason': 'Verify dispatcher brief', 'reply': 'poll', 'consult': True,
            }}]}
        if prompt == 'UI audit: hold this turn for Stop.':
            time.sleep(5)
            _emit_delta('text', 'This token must be discarded after cancellation.')
            return {'content': 'The audit turn completed without cancellation.'}
        if prompt == 'UI audit: hold this turn for queue controls.':
            time.sleep(15)
            return {'content': 'The queue audit turn ended.'}
        if isinstance(prompt, str) and prompt.startswith(
            'Review the file workspace/outputs/workspace-audit-report.txt and help me with it.'
        ):
            if messages[-1].get('role') == 'tool':
                content = str(messages[-1].get('content') or '')
                if 'Gateway-only workspace audit artifact.' not in content:
                    raise RuntimeError('Workspace replay did not receive the file contents.')
                return {'content': 'Workspace file receipt: Gateway-only workspace audit artifact.'}
            return {'content': '', 'tool_calls': [{
                'id': 'workspace-read', 'name': 'read_file',
                'arguments': {'path': 'outputs/workspace-audit-report.txt'},
            }]}
        return release_model.complete(messages, **options)

    runtime.model = CallableModel('local/mlx-qwen3-coder', primary_replay)
    (root / 'workspace').mkdir(exist_ok=True)
    (root / 'workspace' / 'office-brief.txt').write_text(
        f'Office acceptance receipt: OBSERVATORY-{uuid4().hex}\n', encoding='utf-8',
    )
    (root / 'workspace' / 'dispatcher-brief.txt').write_text(
        f'Dispatcher acceptance receipt: DISPATCH-{uuid4().hex}\n', encoding='utf-8',
    )
    (root / 'workspace' / 'outputs').mkdir(exist_ok=True)
    (root / 'workspace' / 'outputs' / 'workspace-audit-report.txt').write_text(
        'Gateway-only workspace audit artifact.', encoding='utf-8',
    )

    def research_replay(messages, _kwargs):
        # Let the real child AgentLoop invoke read_file. The receipt is not
        # presented in the prompt or available to the model until the tool runs.
        tool_messages = [str(m.get('content') or '') for m in messages if m.get('role') == 'tool']
        for content in tool_messages:
            match = re.search(r'(?:OBSERVATORY|DISPATCH)-[0-9a-f]{32}', content)
            if match:
                time.sleep(10)  # Keep the genuine tool-backed run visible during CI UI polling.
                return {'content': f'Verified the brief. Receipt {match[0]}.'}
        if tool_messages:
            raise RuntimeError('Office research replay did not receive the file receipt.')
        path = 'dispatcher-brief.txt' if any('dispatcher-brief.txt' in str(m.get('content') or '') for m in messages) else 'office-brief.txt'
        return {'content': '', 'tool_calls': [{'id': 'office-read', 'name': 'read_file', 'arguments': {'path': path}}]}

    research_model = CallableModel('local/mlx-qwen3-coder', research_replay)
    runtime._background_model = lambda **_kwargs: research_model
    runner = web.AppRunner(runtime.build_app())
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    gateway = Gateway(f'http://127.0.0.1:{port}', token='')
    with patch('jaeger_ai.interfaces.studio.defaults._avatar_source_dirs', return_value=[(PROJECT / 'avatars', False)]):
        await asyncio.to_thread(seed, root / 'studio', gateway)
    # Exercise multiple alternatives without depending on saved personal cards
    # or sibling checkouts on the machine running the test.
    import shutil
    import yaml
    library = root / 'studio' / 'avatars'
    sample = library / 'migration_sample'
    shutil.copytree(library / 'pill_bot', sample)
    manifest = sample / 'avatar.yaml'
    pack = yaml.safe_load(manifest.read_text())
    rig = pack['representations']['obsidian']
    pack.update(avatar='migration_sample', name='Migration Sample', default_representation='sample_3d',
                representations={'card': {'format': 'character/v1', 'root': '.', 'presentation': {
                    'kind': 'clip_set', 'render': {'adapter': 'image', 'asset': 'card.png'}}}, 'sample_3d': rig})
    manifest.write_text(yaml.safe_dump(pack), encoding='utf-8')
    settings = load(root / 'studio/operator.json')
    settings.avatar.enabled = False
    settings.app.show_chat_activity = True
    save(root / 'studio/operator.json', settings)
    project = root / 'project'
    project.mkdir()
    operator = AIOperator(root / 'studio', gateway, project=project, background=True)
    server = create_server(operator, port=int(os.environ.get('STUDIO_TEST_PORT', '18797')), dist=DIST, feature_dist=FEATURES)
    server.live.no_voice = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    operator.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    print(f'Studio test host ready: {server.server_port}', flush=True)
    try:
        await stop.wait()
    finally:
        await asyncio.to_thread(server.shutdown)
        await asyncio.to_thread(server.live.close)
        await asyncio.to_thread(operator.close)
        server.server_close()
        await runner.cleanup()
        runtime.close()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='jaeger-ai-1.0.6-') as path:
        os.environ['JAEGER_STATE_DIR'] = path
        os.environ['JAEGER_NO_ATTACH'] = '1'
        os.environ['JAEGER_TEST_HEADLESS'] = '1'
        asyncio.run(serve(Path(path)))

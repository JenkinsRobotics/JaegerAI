"""Jaeger AI desktop, powered by the full Agent 1.6.1 interface and the existing Gateway."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

from .build import build, DIST, FEATURES
from .gateway import Gateway


def _start_avatar_sleep_sync(operator, gateway) -> threading.Event:
    """Keep the Mac app's avatar visibly asleep ('sleepy') whenever Droid is asleep, and wake it on WAKE."""
    import json as _json
    from urllib.request import urlopen as _urlopen

    stop_ev = threading.Event()
    bridge_port = int(os.environ.get('JAEGER_DROID_BRIDGE_PORT') or '8799')

    def _is_droid_awake() -> bool | None:
        try:
            with _urlopen(f'http://127.0.0.1:{bridge_port}/deck/state', timeout=1.5) as resp:  # noqa: S310
                data = _json.loads(resp.read() or b'{}')
                if isinstance(data, dict) and 'droid_awake' in data:
                    return bool(data.get('droid_awake'))
        except Exception:  # noqa: BLE001
            pass
        try:
            mods = gateway.call('GET', '/v1/system/modules')
            m = mods.get('modules') if isinstance(mods, dict) else {}
            if isinstance(m, dict) and m:
                return bool(
                    (m.get('voice_duplex') or {}).get('enabled')
                    or (m.get('camera_gimbal') or {}).get('enabled')
                )
        except Exception:  # noqa: BLE001
            pass
        return None

    def _loop() -> None:
        last_awake: bool | None = None
        last_sleep_push = 0.0
        drift_toggle = False
        # Wait for Studio startup before touching avatar controls so /api/avatar never contends on boot
        stop_ev.wait(3.0)
        while not stop_ev.is_set():
            body = getattr(operator.avatar, 'body', None)
            offered = getattr(body, '_offered_at', None) if body is not None else None
            body_ready = body is not None and (not getattr(body, 'live', False) or offered is None or offered.is_set())
            if not body_ready:
                last_awake = None
                stop_ev.wait(2.5)
                continue
            awake = _is_droid_awake()
            now = time.monotonic()
            if awake is False:
                if last_awake is not False or (now - last_sleep_push) >= 11.0:
                    drift_toggle = not drift_toggle
                    try:
                        # Refresh safely inside the 15 s TTL without contending on operator.avatar.lock
                        operator.avatar.control('emotion', 'sleepy', ttl_ms=15000)
                        operator.avatar.control('gaze', [0.0, -0.42 if drift_toggle else -0.40], ttl_ms=15000)
                        last_sleep_push = now
                    except Exception:  # noqa: BLE001
                        pass
                last_awake = False
            elif awake is True:
                if last_awake is False:
                    try:
                        operator.avatar.control('emotion', 'neutral', ttl_ms=5000)
                        operator.avatar.control('gaze', [0.0, 0.0], ttl_ms=3000)
                    except Exception:  # noqa: BLE001
                        pass
                last_awake = True
            stop_ev.wait(2.5)

    threading.Thread(target=_loop, name='jaeger-avatar-sleep-sync', daemon=True).start()
    return stop_ev


def serve(args):
    from .defaults import seed, PROJECT
    from .operator import AIOperator
    from .host import create_server
    gateway = Gateway(args.gateway)
    seed(args.state_dir, gateway)
    operator = AIOperator(args.state_dir, gateway, project=PROJECT)
    server = create_server(operator, port=args.port, dist=DIST, feature_dist=FEATURES)
    from .updates import manager as update_manager
    update_manager(operator).automatic()
    server.live.no_voice = args.no_voice
    threading.Thread(target=server.serve_forever, daemon=True, name='studio-http').start()
    avatar_sync_stop = _start_avatar_sleep_sync(operator, gateway)
    def terminate(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    try:
        try:
            operator.import_sessions()
        except Exception as exc:
            print(f'Gateway history unavailable: {exc}', flush=True)
        operator.start()
        print(f'Jaeger AI: http://127.0.0.1:{server.server_port}/', flush=True)
        operator.run()
    except KeyboardInterrupt:
        pass
    finally:
        avatar_sync_stop.set()
        server.shutdown()
        server.server_close()
        server.live.close()
        operator.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', '--headless', action='store_true', help='Serve the WebUI without a native window')
    parser.add_argument('--service', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--window', action='store_true')
    parser.add_argument('--build', action='store_true')
    parser.add_argument('--port', type=int, default=8798)
    parser.add_argument('--gateway')
    parser.add_argument('--no-voice', action='store_true')
    parser.add_argument('--open', help='Existing jaeger:// deep link')
    parser.add_argument('--no-supervisor', action='store_true', help='Connect only; do not start a local Gateway')
    parser.add_argument('--state-dir', type=Path, default=Path.home() / '.jaeger/studio')
    parser.add_argument('--page', default='chat')
    args = parser.parse_args(argv)
    args.state_dir = args.state_dir.expanduser().resolve()
    if not args.service:
        build(args.build)
    if args.service:
        serve(args)
        return
    supervisor = None
    gateway = Gateway(args.gateway)
    from urllib.parse import urlsplit
    if not args.no_supervisor and urlsplit(gateway.url).hostname in {'127.0.0.1', 'localhost'}:
        from ..nexus.supervisor import StackSupervisor
        from ..nexus.shell import load
        supervisor = StackSupervisor(
            gateway_url=gateway.url,
            enable_tailnet=bool(load().get('tailnet_enabled', True)),
            enable_droid_bridge=not args.browser,
        ).start()
    if args.browser and not args.window:
        try:
            serve(args)
        finally:
            if supervisor:
                supervisor.stop_all(stop_adopted_gateway=False)
        return
    from jaeger_agent.ui.desktop import Client
    client = Client(args.port)
    child = None
    log = None
    try:
        if not client.running(args.state_dir):
            args.state_dir.mkdir(parents=True, exist_ok=True)
            log = (args.state_dir / 'operator.log').open('a')
            command = [sys.executable, '-m', 'jaeger_ai.interfaces.studio', '--service',
                       '--port', str(args.port), '--state-dir', str(args.state_dir)]
            if args.no_voice:
                command += ['--no-voice']
            if args.gateway:
                command += ['--gateway', args.gateway]
            child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                     env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            deadline = time.monotonic() + 40
            while not client.running(args.state_dir):
                if child.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f'Jaeger AI UI service did not start. See {log.name}')
                time.sleep(.2)
        if args.open:
            args.page = client.request('/api/product/open-link', {'link': args.open})['page']
        from .desktop import run
        run(args)
    finally:
        # Own only this UI service. Never stop an adopted Gateway or another app.
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if log:
            log.close()
        if supervisor:
            supervisor.stop_all(stop_adopted_gateway=True)


if __name__ == '__main__':
    main()

"""Jaeger AI in its own NexusUI window: `python -m jaeger_ai.interfaces.nexus` (`--browser` serves the same screen).

The default local WebUI and native screen. It talks to the running Gateway (:33418);
start that first (`./jaeger start`, or Start Jaeger stack… in the menu). The screen is built from web/ into
~/.cache/jaeger/nexus-ui/dist (outside the repo) on first run or with --build.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import faces, serve, shell
from .gateway import Bridge, Gateway
from .supervisor import StackSupervisor

WEB = Path(__file__).with_name('web')
KEEP = []   # the menu-bar item and hotkey live as long as the app
SUGGEST = ['What can you do?', 'What is on my schedule today?', 'Summarize my unread mail', 'What time is it?']


def build():
    """npm ci + vite build into the screen folder outside the repo (node_modules stay git-ignored in web/)."""
    npm = shutil.which('npm') or sys.exit('Building the screen needs Node (npm).')
    if not (WEB / 'node_modules').is_dir():
        subprocess.run([npm, 'ci', '--no-audit', '--no-fund'], cwd=WEB, check=True)
    subprocess.run([npm, 'run', 'build', '--', '--outDir', str(serve.SCREEN), '--emptyOutDir'], cwd=WEB, check=True)


def build_workspace():
    ui = WEB.parents[1] / 'ui'
    npm = shutil.which('npm') or sys.exit('Building workspace pages needs Node (npm).')
    if not (ui / 'node_modules').is_dir():
        subprocess.run([npm, 'ci', '--no-audit', '--no-fund'], cwd=ui, check=True)
    subprocess.run([npm, 'exec', '--', 'vite', 'build', '--configLoader', 'runner',
                    '--base', '/workspace-bundle/', '--outDir', str(serve.SCREEN / 'workspace-bundle'),
                    '--emptyOutDir'], cwd=ui, check=True)


def _handoff_existing_instance(port: int, open_link: str | None = None) -> bool:
    """Single-instance guard: if Jaeger AI is already live on this port, focus its window instead of spawning a second app."""
    import urllib.request

    base = f'http://127.0.0.1:{port}'
    try:
        with urllib.request.urlopen(f'{base}/health', timeout=0.6) as r:  # noqa: S310 (loopback)
            if r.status != 200:
                return False
            data = json.loads(r.read().decode('utf-8', 'replace'))
            if not isinstance(data, dict) or 'brain' not in data:
                return False
    except Exception:  # noqa: BLE001
        return False

    try:
        if open_link:
            req = urllib.request.Request(
                f'{base}/shell/open',
                data=json.dumps({'link': open_link}).encode(),
                headers={'Content-Type': 'application/json', 'X-Jaeger': '1'},
                method='POST',
            )
            urllib.request.urlopen(req, timeout=1.5).close()  # noqa: S310
        else:
            req = urllib.request.Request(
                f'{base}/shell/action',
                data=json.dumps({'name': 'window.show'}).encode(),
                headers={'Content-Type': 'application/json', 'X-Jaeger': '1'},
                method='POST',
            )
            urllib.request.urlopen(req, timeout=1.5).close()  # noqa: S310
    except Exception:  # noqa: BLE001
        pass
    return True


def legacy_main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--browser', '--headless', dest='browser', action='store_true', help='run headless WebUI only without opening a Mac window or menu-bar icon')
    p.add_argument('--window', action='store_true', help='force native Mac app window + menu-bar icon even if headless is saved in settings')
    p.add_argument('--port', type=int, default=None, help='screen port (default 8798 so local Mac app and remote WebUI share the same port)')
    p.add_argument('--gateway', help='Gateway URL (default http://127.0.0.1:33418)')
    p.add_argument('--open', metavar='LINK', help='open a jaeger:// deep link (jaeger://conversation/<id>, jaeger://notifications)')
    p.add_argument('--build', action='store_true', help='rebuild the screen first')
    p.add_argument('--no-voice', action='store_true', help='no avatar voice (JAEGER_VOICE_PYTHON is used otherwise)')
    p.add_argument('--no-supervisor', action='store_true', help='connect only; parent app supervises Gateway')
    a = p.parse_args(argv)
    desired_port = a.port if a.port is not None else int(os.environ.get('JAEGER_NEXUS_PORT') or 8798)
    headless = False if a.window else (bool(a.browser) or bool(shell.load().get('headless', False)))
    if not headless and _handoff_existing_instance(desired_port, a.open):
        print(f'Jaeger AI is already running on http://127.0.0.1:{desired_port}/ — focused existing window.', flush=True)
        return
    if a.build or not (serve.SCREEN / 'index.html').is_file():
        build()
    if a.build or not (serve.SCREEN / "workspace-bundle/index.html").is_file():
        build_workspace()

    gw = Gateway(a.gateway)
    saved_settings = shell.load()
    supervisor = None
    if not a.no_supervisor:
        supervisor = StackSupervisor(
            gateway_url=gw.url,
            enable_tailnet=bool(saved_settings.get('tailnet_enabled', True)),
        ).start()
    bridge = Bridge(gw)
    if not a.no_voice:
        from .voice import Voice
        bridge.voice = Voice(log=shell.STATE / 'nexus-voice.log').start()
    bridge.start()
    mon = shell.Monitors(gw)
    actions = shell.Actions(gw, mon, bridge, supervisor=supervisor)
    cfg = {'name': 'Jaeger', 'title': 'Jaeger AI', 'suggestions': SUGGEST,
           'gateway': gw.url, 'webui': shell.WEBUI, 'faces': faces.faces(),
           'company': os.environ.get('JAEGER_COMPANY', '')}
    try:
        screen = serve.Screen(bridge, actions, cfg, desired_port).start()
    except OSError:
        if a.port is not None:
            raise
        screen = serve.Screen(bridge, actions, cfg, 0).start()
    try: screen.wear(shell.load().get('face') or 'jaeger')
    except ValueError: screen.wear('jaeger')   # the saved face's pack is gone
    mon.webui_url = screen.url.rstrip('/')
    screen.config['webui'] = mon.webui_url
    mon.start()
    if a.open:
        screen.open_link(a.open)
    mode_label = 'headless WebUI' if headless else 'Mac app + WebUI'
    print(f'Jaeger AI ({mode_label}): {screen.url}  ·  Gateway {gw.url}', flush=True)
    import signal as _sig

    def _on_term(*_):
        raise KeyboardInterrupt

    _sig.signal(_sig.SIGTERM, _on_term)
    try:
        if headless:
            while True: time.sleep(1)
        else:
            run_window(screen, actions)
    except KeyboardInterrupt:
        pass
    finally:
        mon.stop(); bridge.close(); screen.stop()
        if bridge.voice: bridge.voice.close()
        if supervisor is not None:
            supervisor.stop_all(stop_adopted_gateway=True)


def run_window(screen, actions):
    import webview
    from . import native
    from .window import grant_media
    native.apply_app_identity()
    grant_media()
    quitting = {'now': False}
    main = webview.create_window('Jaeger AI', screen.url, width=1280, height=820, min_size=(900, 600),
                                 background_color='#111722')
    pill = webview.create_window('Ask Jaeger', screen.url + '#pill', width=520, height=240, frameless=True,
                                 easy_drag=True, on_top=True, hidden=True, background_color='#171f2b')
    actions.window = main

    def hide_instead(win):   # the close button hides (Swift: windowShouldClose); Quit is in the menu
        def closing():
            if quitting['now']: return True
            win.hide()
            if win is main: actions.shown = False
            return False
        return closing
    main.events.closing += hide_instead(main)
    pill.events.closing += hide_instead(pill)

    def quit_app():
        quitting['now'] = True
        for w in list(webview.windows): w.destroy()

    def started():
        import AppKit
        from PyObjCTools import AppHelper
        from . import native
        def toggle_pill():
            pill.show()
        def install():
            try:
                show_dock = bool(shell.load().get('show_dock_icon', False))
                target_policy = (
                    AppKit.NSApplicationActivationPolicyRegular
                    if show_dock
                    else AppKit.NSApplicationActivationPolicyAccessory
                )
                if AppKit.NSApp.activationPolicy() != target_policy:
                    AppKit.NSApp.setActivationPolicy_(target_policy)
                native.apply_app_identity()
                KEEP.append(native.install(actions, quit_app, toggle_pill))
                AppKit.NSApp.activateIgnoringOtherApps_(True)
                print(
                    f"Menu-bar item, supervisor, and hotkey are on ({'Dock + Menu Bar' if show_dock else 'Menu Bar only'}).",
                    flush=True,
                )
            except Exception:  # noqa: BLE001 — the window still works without them; say why they are missing
                import traceback; traceback.print_exc()
        AppHelper.callAfter(install)
        # Verify WKWebView rendered content (and force reload if initial load was empty)
        time.sleep(2.5)
        try:
            root_len = main.evaluate_js('(document.getElementById("root") && document.getElementById("root").innerHTML.length) || 0')
            if not root_len:
                print('WKWebView initial load empty; reloading main screen…', flush=True)
                main.load_url(screen.url)
                time.sleep(2.0)
                root_len = main.evaluate_js('(document.getElementById("root") && document.getElementById("root").innerHTML.length) || 0')
            print(f'WKWebView ready: root_len={root_len}', flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f'WKWebView check error: {exc}', flush=True)
    webview.start(started, private_mode=False)


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if '--legacy' in arguments:
        arguments.remove('--legacy')
        return legacy_main(arguments)
    from ..studio.launcher import launch
    return launch(arguments)


if __name__ == '__main__':
    main()

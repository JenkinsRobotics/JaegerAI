"""Lazy host for JaegerAI's existing live voice/camera/display client.

It is a presentation client of the same Gateway, not another agent runtime.
The new shell keeps the entire live experience available during refinement.
"""
from importlib import import_module
from pathlib import Path
import sys
import threading
from .build import LIVE


def _load_droid_support():
    packages_root = Path(__file__).resolve().parents[3] / 'packages'
    for src in sorted(packages_root.glob('*/src')):
        if src.is_dir() and str(src) not in sys.path:
            sys.path.insert(0, str(src))
    try:
        import_module('jaeger_droid')
    except ModuleNotFoundError as error:
        source = packages_root / 'jaeger-droid/src'
        if error.name != 'jaeger_droid' or not (source / 'jaeger_droid/__init__.py').is_file():
            raise
        if str(source) not in sys.path:
            sys.path.append(str(source))
        import_module('jaeger_droid')


class LiveExperience:
    def __init__(self, gateway, *, no_voice=False):
        self.gateway, self.no_voice = gateway, no_voice
        self.lock = threading.Lock()
        self.screen = None

    def url(self, *, voice=False):
        with self.lock:
            if self.screen is None:
                _load_droid_support()
                from ..nexus import faces, serve, shell
                from ..nexus.gateway import Bridge, Gateway
                serve.SCREEN = LIVE
                gw = Gateway(self.gateway.url)
                bridge = Bridge(gw)
                monitor = shell.Monitors(gw)
                actions = shell.Actions(gw, monitor, bridge)
                screen = serve.Screen(bridge, actions, {
                    'name': 'Jaeger', 'title': 'Jaeger AI', 'suggestions': [],
                    'gateway': gw.url, 'webui': '/ai/', 'faces': faces.faces(),
                    'worn': shell.load().get('face') or 'jaeger',
                }, 0)
                # An incompatible screen dependency must fail before starting polling workers.
                screen.start()
                bridge.start()
                monitor.start()
                self.screen = screen
                # Loading a view must not switch the user's active character.
                self.monitor = monitor
            if voice and not self.no_voice and not self.screen.bridge.voice:
                from ..nexus.voice import Voice
                self.screen.bridge.voice = Voice().start()
            return self.screen.url.rstrip('/')

    def close(self):
        if self.screen:
            self.monitor.stop()
            self.screen.bridge.close()
            if self.screen.bridge.voice:
                self.screen.bridge.voice.close()
            self.screen.stop()

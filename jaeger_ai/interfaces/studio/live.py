"""Lazy host for JaegerAI's existing live voice/camera/display client.

It is a presentation client of the same Gateway, not another agent runtime.
The new shell keeps the entire live experience available during refinement.
"""
import threading
from .build import LIVE


class LiveExperience:
    def __init__(self, gateway, *, no_voice=False):
        self.gateway, self.no_voice = gateway, no_voice
        self.lock = threading.Lock()
        self.screen = None

    def url(self, *, voice=False):
        with self.lock:
            if self.screen is None:
                from ..nexus import faces, serve, shell
                from ..nexus.gateway import Bridge, Gateway
                serve.SCREEN = LIVE
                gw = Gateway(self.gateway.url)
                bridge = Bridge(gw)
                bridge.start()
                monitor = shell.Monitors(gw).start()
                actions = shell.Actions(gw, monitor, bridge)
                self.screen = serve.Screen(bridge, actions, {
                    'name': 'Jaeger', 'title': 'Jaeger AI', 'suggestions': [],
                    'gateway': gw.url, 'webui': '/ai/', 'faces': faces.faces(),
                    'worn': shell.load().get('face') or 'jaeger',
                }, 0).start()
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

"""Small display cache for the Gateway-owned primary model, without discovery."""
import threading
import time

from .gateway import GatewayError


class ModelState:
    def __init__(self, gateway):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.model = ''
        self.checked = 0.0

    def read(self, fallback=''):
        with self.lock:
            if time.monotonic() - self.checked >= 5:
                self.checked = time.monotonic()
                try:
                    value = self.gateway.call('GET', '/v1/models/routing', timeout=1).get('active')
                    if isinstance(value, str) and value:
                        self.model = value
                except GatewayError:
                    pass  # Keep the last known label while the Gateway reconnects.
            return self.model or fallback

    def selected(self, response, fallback):
        with self.lock:
            self.model = response.get('active') or fallback
            self.checked = time.monotonic()

"""Small HTTP/SSE client usable from the isolated Agent UI environment."""
from __future__ import annotations

import json
import os
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


class GatewayError(RuntimeError):
    pass


class Gateway:
    def __init__(self, url=None, *, token=None):
        self.url = (url or os.environ.get("JAEGER_SHELL_GATEWAY_URL")
                    or os.environ.get("JAEGER_GATEWAY_URL") or "http://127.0.0.1:33418").rstrip("/")
        parsed = urlsplit(self.url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Use an HTTP(S) Gateway URL without embedded credentials")
        self.token = token if token is not None else os.environ.get("JAEGER_CALLER_TOKEN", "")

    def request(self, method, path, body=None):
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("Expected a Gateway API path")
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        return Request(self.url + path, method=method, headers=headers,
                       data=None if body is None else json.dumps(body).encode())

    def call(self, method, path, body=None, *, timeout=15):
        try:
            with urlopen(self.request(method, path, body), timeout=timeout) as response:
                return json.loads(response.read() or b"{}")
        except HTTPError as error:
            try:
                message = json.loads(error.read()).get("error") or error.reason
            except (ValueError, AttributeError):
                message = error.reason
            raise GatewayError(f"Gateway {error.code}: {message}") from error
        except OSError as error:
            raise GatewayError("JaegerAI Gateway is unavailable. Start the JaegerAI stack and reconnect.") from error

    def events(self, session, after=0):
        from urllib.parse import quote
        path = f"/v1/sessions/{quote(session, safe='')}/events?after_seq={int(after)}"
        with urlopen(self.request("GET", path), timeout=30) as response:
            seq, event, data = 0, "message", []
            for raw in response:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line:
                    if data:
                        yield seq, event, json.loads("\n".join(data))
                    seq, event, data = 0, "message", []
                elif line.startswith(":"):
                    yield 0, "heartbeat", {}
                elif line.startswith("id:"):
                    seq = int(line[3:].strip() or 0)
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].lstrip())

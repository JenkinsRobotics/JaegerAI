"""A single-run, authenticated loopback relay for the installed oMLX chat smoke."""

from __future__ import annotations

import http.client
import json
import re
import secrets
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
CHAT = "/v1/chat/completions"


def ollama_preflight() -> bool:
    """Like the runtime, distinguish Ollama not running from an unreadable probe."""
    with closing(http.client.HTTPConnection(HOST, 11434, timeout=5)) as conn:
        try:
            conn.request("GET", "/api/ps")
        except ConnectionRefusedError:
            return False
        response = conn.getresponse()
        if response.status != 200 or json.loads(response.read()).get("models") != []:
            raise RuntimeError("Ollama must have no resident models before this run")
        return True


def confirmed_response(body: bytes, model: str, *, streaming: bool) -> bool:
    """Require provider evidence, including stream termination and no mixed IDs."""
    try:
        if streaming:
            events = [
                line[5:].strip()
                for line in body.splitlines()
                if line.startswith(b"data:")
            ]
            if not events or events.pop() != b"[DONE]":
                return False
            frames = [json.loads(event) for event in events]
        else:
            frames = [json.loads(body)]
        return (
            all(isinstance(frame, dict) and "error" not in frame for frame in frames)
            and {frame["model"] for frame in frames if "model" in frame} == {model}
            and any(frame.get("choices") for frame in frames)
        )
    except (TypeError, ValueError):
        return False


class OmlxRelay(ThreadingHTTPServer):
    """Keep the real key in this process. No prompts, results or headers in traces."""

    def __init__(self, model: str, key: str, *, port: int = 8000):
        self.upstream_port = self.validate_port(port)
        if not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?", model
        ):
            raise ValueError("Supply the exact bare oMLX catalog ID")
        if not key or not key.isascii() or not key.isprintable():
            raise ValueError("Set OMLX_API_KEY for the installed oMLX check")
        self.model = model
        self.token = secrets.token_hex(32)
        self._key = key
        self._lock = threading.Lock()
        self._attempts = []
        self._prompt = None
        super().__init__((HOST, 0), _Handler)

    @staticmethod
    def validate_port(port: int) -> int:
        if not 1024 < port <= 65535 or port in (11434, 33418):
            raise ValueError("Select a separate local oMLX port")
        return port

    def watch(self, prompt):
        with self._lock:
            self._prompt = prompt
            self._attempts = []

    def begin(self, payload):
        with self._lock:
            if not self._prompt:
                return None
            users = [
                m.get("content")
                for m in payload.get("messages", [])
                if isinstance(m, dict) and m.get("role") == "user"
            ]
            # Do not credit a setup probe or a prompt from earlier in the conversation.
            attempt = {
                "matched": bool(users and self._prompt in str(users[-1])),
                "served": False,
            }
            self._attempts.append(attempt)
            return attempt

    def verify(self):
        with self._lock:
            if not any(row["matched"] for row in self._attempts) or not all(
                row["served"] for row in self._attempts
            ):
                raise RuntimeError(
                    "Missing independent oMLX evidence for this user turn"
                )
            self._prompt = None
            return len(self._attempts)


class _Handler(BaseHTTPRequestHandler):
    server: OmlxRelay

    def log_message(self, *args):
        return

    def do_GET(self):
        # Forward actual residency reads if Ollama is running. Never allow
        # an unload, a generation or a credential to reach that service.
        if self.path in {"/api/ps", "/api/tags", "/api/version"}:
            self.forward(11434)
        elif self.path in {"/admin/api/models", "/v1/models"} and self.authorized():
            self.forward(self.server.upstream_port)
        else:
            self.send_error(403)

    def authorized(self):
        return secrets.compare_digest(
            self.headers.get("Authorization", "").encode(),
            f"Bearer {self.server.token}".encode(),
        )

    def do_POST(self):
        if self.path != CHAT or not self.authorized():
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8 * 1024 * 1024 or self.headers.get(
                "Transfer-Encoding"
            ):
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            if (
                not isinstance(payload, dict)
                or payload.get("model") != self.server.model
                or not isinstance(payload.get("messages"), list)
            ):
                raise ValueError
        except ValueError:
            self.send_error(422)
            return
        self.forward(self.server.upstream_port, payload)

    def forward(self, port, payload=None):
        headers = {"Content-Type": "application/json"}
        if port == self.server.upstream_port:
            headers["Authorization"] = f"Bearer {self.server._key}"
        attempt = self.server.begin(payload) if payload else None
        body = json.dumps(payload).encode() if payload else None
        started = False
        with closing(http.client.HTTPConnection(HOST, port, timeout=180)) as conn:
            try:
                conn.request(self.command, self.path, body=body, headers=headers)
                response = conn.getresponse()
                if response.status != 200:
                    # Do not forward redirects, error bodies or authentication headers.
                    self.send_error(502)
                    return
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    "text/event-stream"
                    if payload and payload.get("stream")
                    else "application/json",
                )
                self.end_headers()
                started = True
                received = bytearray()
                while chunk := response.read1(8192):
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    if attempt is not None:
                        received.extend(chunk)
                if attempt is not None:
                    served = confirmed_response(
                        received,
                        self.server.model,
                        streaming=bool(payload.get("stream")),
                    )
                    with self.server._lock:
                        attempt["served"] = served
            except (OSError, http.client.HTTPException):
                if not started:
                    self.send_error(502)

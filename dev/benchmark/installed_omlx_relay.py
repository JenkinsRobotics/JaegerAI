"""A single-run, authenticated loopback relay for the installed oMLX chat smoke."""

from __future__ import annotations

import http.client
import json
import re
import secrets
import select
import socket
import threading
from collections import Counter
from contextlib import ExitStack, closing, contextmanager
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


def response_status(body: bytes, model: str, *, streaming: bool) -> str:
    """Classify only transport evidence. Never return provider text or model IDs."""
    try:
        if streaming:
            events = [
                line[5:].strip()
                for line in body.splitlines()
                if line.startswith(b"data:")
            ]
            if not events or events.pop() != b"[DONE]":
                return "truncated"
            frames = [json.loads(event) for event in events]
        else:
            frames = [json.loads(body)]
    except ValueError:
        return "malformed"
    if any(not isinstance(frame, dict) for frame in frames):
        return "malformed"
    # oMLX can report a mid-stream abort inside an HTTP 200, then emit [DONE].
    if any("error" in frame for frame in frames):
        return "provider_error"
    if not any("model" in frame for frame in frames):
        return "missing_model"
    if any(frame.get("model", model) != model for frame in frames):
        return "model_mismatch"
    output = False
    for frame in frames:
        choices = frame.get("choices", [])
        if not isinstance(choices, list):
            return "malformed"
        for choice in choices:
            if not isinstance(choice, dict):
                return "malformed"
            if choice.get("finish_reason") in (
                "abort",
                "aborted",
                "cancelled",
                "canceled",
                "error",
                "failed",
            ):
                return "abort"
            if not streaming:
                output = True
                continue
            delta = choice.get("delta", {})
            if not isinstance(delta, dict):
                return "malformed"
            # Opening role and prefill keepalives already carry the requested
            # model name. They alone cannot establish that it supplied a reply.
            if delta.get("content") or delta.get("tool_calls"):
                if frame.get("model") != model:
                    return "missing_model"
                output = True
    return "confirmed" if output else "keepalive_only"


def confirmed_response(body: bytes, model: str, *, streaming: bool) -> bool:
    return response_status(body, model, streaming=streaming) == "confirmed"


class OmlxRelay(ThreadingHTTPServer):
    """Keep the real key in this process. No prompts, results or headers in traces."""

    require_tools = False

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
                "tools": bool(payload.get("tools")),
                "stream": bool(payload.get("stream")),
                "status": "pending",
            }
            self._attempts.append(attempt)
            return attempt

    def finish(self, attempt, status):
        if attempt is not None:
            with self._lock:
                attempt["status"] = status

    def evidence(self):
        """Return safe aggregate diagnostics, including failed attempts."""
        with self._lock:
            return {
                "attempts": len(self._attempts),
                "streamed": sum(a["stream"] for a in self._attempts),
                "prompt_matches": sum(a["matched"] for a in self._attempts),
                "tool_matches": sum(
                    a["matched"] and a["tools"] for a in self._attempts
                ),
                "responses": dict(Counter(a["status"] for a in self._attempts)),
            }

    def verify(self):
        with self._lock:
            self._prompt = None
            if not any(
                a["matched"] and (a["tools"] or not self.require_tools)
                for a in self._attempts
            ) or not all(a["status"] == "confirmed" for a in self._attempts):
                raise RuntimeError(
                    "Missing independent oMLX evidence for this user turn"
                )
            return len(self._attempts)


@contextmanager
def _watch_client(
    client: socket.socket, upstream: socket.socket, disconnected: threading.Event
):
    """Interrupt a silent model when the Gateway drops its one-request connection."""
    done = threading.Event()

    def client_closed():
        try:
            readable, _, _ = select.select([client], [], [], 0)
            return bool(readable) and not client.recv(1, socket.MSG_PEEK)
        except ConnectionError:
            # A reset has the same meaning as EOF after the complete request.
            return True

    def watch():
        while not done.wait(0.05):
            if not client_closed():
                continue
            disconnected.set()
            try:
                upstream.shutdown(socket.SHUT_RDWR)
            except OSError:
                # Response cleanup can finish concurrently with the disconnect.
                return
            return

    thread = threading.Thread(target=watch, daemon=True, name="benchmark-client-stop")
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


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

    def _finish_stream(self, attempt, received, disconnected):
        # A client may close immediately after reading the SSE terminator.
        # Only bytes already forwarded successfully are eligible as proof.
        if disconnected and not (
            attempt["stream"]
            and received.endswith(b"\n")
            and received.rstrip().endswith(b"[DONE]")
        ):
            self.server.finish(attempt, "disconnected")
            return
        status = response_status(
            received, self.server.model, streaming=attempt["stream"]
        )
        self.server.finish(attempt, status)

    def forward(self, port, payload=None):
        headers = {"Content-Type": "application/json"}
        if port == self.server.upstream_port:
            headers["Authorization"] = f"Bearer {self.server._key}"
        attempt = self.server.begin(payload) if payload else None
        body = json.dumps(payload).encode() if payload else None
        started = False
        disconnected = threading.Event()
        received = bytearray()
        with (
            closing(http.client.HTTPConnection(HOST, port, timeout=180)) as conn,
            ExitStack() as scope,
        ):
            try:
                conn.request(self.command, self.path, body=body, headers=headers)
                if payload and isinstance(self.connection, socket.socket):
                    scope.enter_context(
                        _watch_client(self.connection, conn.sock, disconnected)
                    )
                response = scope.enter_context(closing(conn.getresponse()))
                if response.status != 200:
                    self.server.finish(attempt, "http_error")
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
                while chunk := response.read1(8192):
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    if attempt is not None:
                        received.extend(chunk)
                if attempt is not None:
                    self._finish_stream(attempt, received, disconnected.is_set())
            except (OSError, http.client.HTTPException):
                if disconnected.is_set():
                    if attempt is not None:
                        self._finish_stream(attempt, received, True)
                    return
                self.server.finish(attempt, "transport_error")
                if not started:
                    self.send_error(502)

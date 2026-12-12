"""An abandoned benchmark must release a silent oMLX request before the next task."""

import http.client
import json
import threading
import time
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dev.benchmark.installed_omlx_relay import CHAT, HOST, OmlxRelay


@contextmanager
def serving(server):
    with server:
        thread = threading.Thread(
            target=server.serve_forever, args=(0.02,), daemon=True
        )
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(2)


@pytest.mark.parametrize("send_headers", [False, True])
def test_disconnect_reaches_model_during_silence(send_headers):
    started = threading.Event()
    stopped = threading.Event()

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            if send_headers:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'data: {"choices":')
                self.wfile.flush()
            started.set()
            self.connection.settimeout(3)
            try:
                if not self.connection.recv(1):
                    stopped.set()
            except ConnectionError:
                stopped.set()
            except TimeoutError:
                return

    with (
        serving(ThreadingHTTPServer((HOST, 0), Provider)) as provider,
        serving(OmlxRelay("test", "fixture", port=provider.server_port)) as relay,
    ):
        relay.watch("test")
        body = {
            "model": "test",
            "stream": True,
            "messages": [{"role": "user", "content": "test"}],
        }
        headers = {"Authorization": f"Bearer {relay.token}"}
        with closing(
            http.client.HTTPConnection(HOST, relay.server_port, timeout=3)
        ) as client:
            client.request("POST", CHAT, json.dumps(body), headers)
            assert started.wait(2)
            if send_headers:
                with client.getresponse() as response:
                    assert response.read(4) == b"data"
        assert stopped.wait(1), "relay held the model request open"
        until = time.monotonic() + 1
        while "pending" in relay.evidence()["responses"] and time.monotonic() < until:
            time.sleep(0.01)
        assert relay.evidence()["responses"] == {"disconnected": 1}
        with pytest.raises(RuntimeError):
            relay.verify()


@pytest.mark.parametrize("finish", ["stop", "abort", "missing"])
def test_client_finishes_a_stream_before_upstream_http_eof(finish):
    """A delivered SSE terminator, not the timing of HTTP EOF, ends a chat."""
    frame = {
        "model": "test",
        "choices": [{"delta": {"content": "ok"}, "finish_reason": finish}],
    }
    wire = b"data: " + json.dumps(frame).encode() + b"\n\n"
    if finish != "missing":
        wire += b"data: [DONE]\n\n"
    disconnected = threading.Event()

    class DelayedEOF(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(wire)
            self.wfile.flush()
            self.connection.settimeout(3)
            try:
                if not self.connection.recv(1):
                    disconnected.set()
            except ConnectionError:
                disconnected.set()
            except TimeoutError:
                return

    with (
        serving(ThreadingHTTPServer((HOST, 0), DelayedEOF)) as provider,
        serving(OmlxRelay("test", "fixture", port=provider.server_port)) as relay,
    ):
        relay.watch("test")
        body = {
            "model": "test",
            "stream": True,
            "messages": [{"role": "user", "content": "test"}],
        }
        headers = {"Authorization": f"Bearer {relay.token}"}
        with closing(
            http.client.HTTPConnection(HOST, relay.server_port, timeout=3)
        ) as client:
            client.request("POST", CHAT, json.dumps(body), headers)
            with client.getresponse() as response:
                assert response.read(len(wire)) == wire
        assert disconnected.wait(1)
        until = time.monotonic() + 1
        while "pending" in relay.evidence()["responses"] and time.monotonic() < until:
            time.sleep(0.01)
        if finish == "stop":
            assert relay.verify() == 1
        else:
            with pytest.raises(RuntimeError):
                relay.verify()

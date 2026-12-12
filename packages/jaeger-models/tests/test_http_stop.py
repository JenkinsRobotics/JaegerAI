"""A stalled HTTP peer must not control when the owner can stop a model call."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from jaeger_models import providers
from jaeger_models.invocation import complete_model
from jaeger_models.omlx import OmlxLocalModel
from jaeger_models.router import CallableModel, StickyFallbackModel


@contextmanager
def stalled_peer(stage):
    received = threading.Event()
    disconnected = threading.Event()
    release = threading.Event()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(data["messages"][-1]["content"])
            if requests[-1] == "healthy":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"healthy"}}]}')
                return
            if stage != "headers":
                self.send_response(503 if stage == "error" else 200)
                self.end_headers()
                if stage == "partial":
                    self.wfile.write(
                        b'data: {"choices":[{"delta":{"content":"initial"}}]}\n\n'
                    )
                if stage == "malformed":
                    self.wfile.write(b"data: {broken}\n\n")
                if stage == "bad_tool":
                    self.wfile.write(
                        b'data: {"choices":[{"delta":{"tool_calls":[{"function":{"arguments":7}}]}}]}\n\n'
                    )
                self.wfile.write(b'{"unfinished":')
                self.wfile.flush()
            received.set()
            self.connection.settimeout(0.05)
            while not release.is_set():
                try:
                    if not self.connection.recv(1):
                        disconnected.set()
                        return
                except TimeoutError:
                    continue
                except ConnectionError:
                    disconnected.set()
                    return

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(
            target=server.serve_forever, args=(0.02,), daemon=True
        )
        thread.start()
        try:
            yield (
                f"http://127.0.0.1:{server.server_port}",
                received,
                disconnected,
                release,
                requests,
            )
        finally:
            release.set()
            server.shutdown()
            thread.join(timeout=2)


@pytest.mark.parametrize(
    ("kind", "stage", "stream"),
    [
        ("omlx", "headers", True),
        ("omlx", "partial", True),
        ("omlx", "json", False),
        ("omlx", "error", True),
        ("ollama", "headers", False),
        ("ollama", "line", True),
        ("openai", "line", True),
        ("anthropic", "line", True),
    ],
)
def test_stop_disconnects_a_silent_peer_before_it_replies(kind, stage, stream):
    with stalled_peer(stage) as (url, started, disconnected, release, seen):
        factory = {
            "omlx": OmlxLocalModel,
            "ollama": providers.OllamaModel,
            "openai": providers.OpenAICompatModel,
            "anthropic": providers.AnthropicModel,
        }[kind]
        model = factory("test", base_url=url, timeout_s=5)
        fallback_calls = []

        def fallback(*args):
            fallback_calls.append(True)
            return {"content": "must never run"}

        routed = StickyFallbackModel(model, (CallableModel("backup", fallback),))
        stop = threading.Event()
        deltas = []

        def call():
            with providers.bind_stream_sink(
                (lambda *args: deltas.append(args)) if stream else None
            ):
                return complete_model(
                    routed, [{"role": "user", "content": "stop"}], cancel_event=stop
                )

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(call)
            try:
                assert started.wait(2)
                if kind == "omlx":
                    other = complete_model(
                        model,
                        [{"role": "user", "content": "healthy"}],
                        cancel_event=threading.Event(),
                    )
                    assert other["content"] == "healthy"
                stop.set()
                assert disconnected.wait(1), "provider socket remained open after Stop"
                with pytest.raises(RuntimeError, match="cancelled"):
                    future.result(timeout=1)
                assert seen.count("stop") == 1 and not fallback_calls
            finally:
                release.set()


@pytest.mark.parametrize(
    ("stage", "error"),
    [
        ("malformed", ValueError),
        ("bad_tool", RuntimeError),
    ],
)
def test_failed_stream_closes_even_while_router_keeps_traceback(stage, error):
    before = {t for t in threading.enumerate() if t.name == "jaeger-http-stop"}
    with stalled_peer(stage) as (url, _, disconnected, _, _):
        model = OmlxLocalModel("test", base_url=url, timeout_s=3)
        with (
            providers.bind_stream_sink(lambda *_: None),
            pytest.raises(error) as caught,
        ):
            complete_model(
                model,
                [{"role": "user", "content": "broken"}],
                cancel_event=threading.Event(),
            )
        assert caught.value.__traceback__ is not None
        assert disconnected.wait(1), "retained traceback kept a failed request open"
        assert {
            t for t in threading.enumerate() if t.name == "jaeger-http-stop"
        } <= before


def test_stop_before_dispatch_cannot_start_a_fallback():
    calls = []
    stop = threading.Event()
    stop.set()
    model = CallableModel(
        "unused", lambda *_: calls.append("called") or {"content": "unexpected"}
    )
    with pytest.raises(RuntimeError, match="cancelled"):
        complete_model(model, [], cancel_event=stop)
    assert not calls


def test_cancelled_retry_sleep_does_not_submit_again(monkeypatch):
    calls = []
    failed = threading.Event()

    def fail(*args, **kwargs):
        failed.set()
        calls.append(True)
        raise ConnectionError("fixture disconnected")

    monkeypatch.setattr(providers.OllamaModel, "_complete_once", fail)
    model = providers.OllamaModel("test")
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(complete_model, model, [], cancel_event=stop)
        assert failed.wait(1)
        time.sleep(0.02)
        stop.set()
        with pytest.raises(RuntimeError, match="cancelled"):
            future.result(timeout=0.4)
    assert len(calls) == 1

"""Per-request HTTP cancellation for synchronous model providers."""

from __future__ import annotations

import http.client
import json
import logging
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)


class ModelCallCancelled(RuntimeError):
    """The caller stopped this invocation. It must not be retried or rerouted."""


def check_cancelled(event: threading.Event | None) -> None:
    if event is not None and event.is_set():
        raise ModelCallCancelled("Model call cancelled")


class _RequestSocket:
    """Interrupt a blocked header or body read without closing another turn's socket."""

    def __init__(self, stop: threading.Event) -> None:
        self.stop = stop
        self.done = threading.Event()
        self.connection: socket.socket | None = None
        self.watcher: threading.Thread | None = None

    def connected(self, sock: socket.socket) -> None:
        self.connection = sock
        check_cancelled(self.stop)
        if self.watcher is None:
            watcher = threading.Thread(
                target=self._watch, name="jaeger-http-stop", daemon=True
            )
            watcher.start()
            self.watcher = watcher

    def _watch(self) -> None:
        # The request owner closes the response. Calling response.close() here
        # would wait on the same buffered-reader lock that we need to wake.
        while not self.done.wait(0.05):
            if self.stop.is_set():
                sock = self.connection
                if sock is not None:
                    try:
                        socket.socket.shutdown(sock, socket.SHUT_RDWR)
                    except OSError as exc:
                        logger.debug(
                            "HTTP socket already closed (%s)", type(exc).__name__
                        )
                return

    def finish(self) -> None:
        self.done.set()
        if self.watcher is not None:
            self.watcher.join()

    def opener(self, url: str) -> urllib.request.OpenerDirector:
        owner = self

        class HTTPConnection(http.client.HTTPConnection):
            def connect(self):
                super().connect()
                owner.connected(self.sock)

        class HTTPSConnection(http.client.HTTPSConnection):
            def connect(self):
                super().connect()
                owner.connected(self.sock)

        class HTTPHandler(urllib.request.HTTPHandler):
            def http_open(self, req):
                return self.do_open(HTTPConnection, req)

        class HTTPSHandler(urllib.request.HTTPSHandler):
            def https_open(self, req):
                return self.do_open(HTTPSConnection, req)

        # Keep the proxy policy of the regular transport, scoped to this call.
        handlers = [HTTPHandler(), HTTPSHandler()]
        if is_loopback(url):
            handlers.append(urllib.request.ProxyHandler({}))
        return urllib.request.build_opener(*handlers)


def is_loopback(url: str) -> bool:
    return (urllib.parse.urlsplit(url).hostname or "").strip().lower() in {
        "127.0.0.1",
        "localhost",
        "::1",
    }


@contextmanager
def post_response(
    url: str,
    payload: Mapping[str, Any],
    headers: Mapping[str, str] | None,
    timeout_s: float,
    cancel_event: threading.Event | None,
    open_http: Callable[..., Any],
) -> Iterator[Any]:
    """Keep the socket interruptible through the full read, including HTTP errors."""
    check_cancelled(cancel_event)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", **dict(headers or {})}
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    monitor = _RequestSocket(cancel_event) if cancel_event is not None else None
    if monitor is not None:
        open_http = monitor.opener(url).open
    try:
        try:
            with open_http(req, timeout=timeout_s) as response:
                check_cancelled(cancel_event)
                yield response
                check_cancelled(cancel_event)
        except urllib.error.HTTPError as exc:
            with exc:
                check_cancelled(cancel_event)
                body = exc.read(500).decode("utf-8", errors="replace")
            check_cancelled(cancel_event)
            model = payload.get("model")
            if exc.code == 410 and isinstance(model, str) and model:
                raise RuntimeError(
                    f"{model} is no longer available. Choose another model and try again."
                ) from exc
            raise RuntimeError(f"HTTP {exc.code} from {url}: {body}") from exc
    except (OSError, http.client.HTTPException, ValueError):
        check_cancelled(cancel_event)
        raise
    finally:
        if monitor is not None:
            monitor.finish()

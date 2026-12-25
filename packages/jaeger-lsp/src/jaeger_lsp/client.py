"""Persistent stdio JSON-RPC 2.0 Language Server client for `jaeger-lsp`.

Supports both LSP 3.17 pull diagnostics (`textDocument/diagnostic`, e.g., `ruff server`
and `pyright`) and classic push diagnostics (`textDocument/publishDiagnostics`, e.g.,
`typescript-language-server`, `sourcekit-lsp`, `rust-analyzer`, `gopls`), with
automatic server-request acknowledgement and clean process-group teardown.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .protocol import (
    ERROR_CONTENT_MODIFIED,
    ERROR_METHOD_NOT_FOUND,
    LSPProtocolError,
    LSPRequestError,
    encode_message,
    make_notification,
    make_request,
    make_response,
    read_message,
)

logger = logging.getLogger(__name__)


def path_to_uri(path: Path | str) -> str:
    return Path(path).expanduser().resolve().as_uri()


class PersistentLSPClient:
    """Async JSON-RPC 2.0 client maintaining one warm language server subprocess."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        root_dir: Path | str,
        server_id: str = "lsp",
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.command = tuple(str(c) for c in command)
        self.root_dir = Path(root_dir).expanduser().resolve()
        self.server_id = server_id
        self._env = dict(env) if env is not None else None
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._req_id = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._doc_versions: dict[str, int] = {}
        self._doc_texts: dict[str, str] = {}
        self._published: dict[str, tuple[int, list[dict[str, Any]]]] = {}
        self._pub_seq = 0
        self._pub_waiters: dict[str, list[asyncio.Event]] = {}
        self._capabilities: dict[str, Any] = {}
        self._supports_pull = False
        self._started = False
        self._closed = False
        self.last_used = time.monotonic()

    @property
    def alive(self) -> bool:
        return (
            self._started
            and not self._closed
            and self._proc is not None
            and self._proc.returncode is None
        )

    @property
    def supports_pull(self) -> bool:
        return self._supports_pull

    def document_text(self, abs_path: str) -> str | None:
        return self._doc_texts.get(path_to_uri(abs_path))

    async def start(self, *, timeout_s: float = 15.0) -> None:
        if self.alive:
            return
        self._closed = False
        env = dict(os.environ)
        env.setdefault("NO_COLOR", "1")
        if self._env:
            env.update(self._env)
        self._proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.root_dir),
            env=env,
            start_new_session=(os.name == "posix"),
        )
        self._reader_task = asyncio.create_task(self._read_loop(), name=f"lsp-read-{self.server_id}")
        self._stderr_task = asyncio.create_task(self._drain_stderr(), name=f"lsp-err-{self.server_id}")
        root_uri = path_to_uri(self.root_dir)
        init_params = {
            "processId": os.getpid(),
            "rootUri": root_uri,
            "workspaceFolders": [{"uri": root_uri, "name": self.root_dir.name}],
            "clientInfo": {"name": "jaeger-lsp", "version": "0.1.0"},
            "capabilities": {
                "textDocument": {
                    "synchronization": {"didSave": True, "dynamicRegistration": False},
                    "publishDiagnostics": {"relatedInformation": False},
                    "diagnostic": {"dynamicRegistration": False},
                },
                "workspace": {"workspaceFolders": True, "configuration": True},
            },
        }
        res = await self.request("initialize", init_params, timeout_s=timeout_s)
        caps = res.get("capabilities") if isinstance(res, Mapping) else {}
        self._capabilities = dict(caps) if isinstance(caps, Mapping) else {}
        self._supports_pull = bool(self._capabilities.get("diagnosticProvider"))
        await self.notify("initialized", {})
        self._started = True
        self.last_used = time.monotonic()

    async def _drain_stderr(self) -> None:
        proc = self._proc
        stderr = proc.stderr if proc is not None else None
        if stderr is None:
            return
        try:
            while not self._closed:
                line = await stderr.readline()
                if not line:
                    break
        except asyncio.CancelledError:
            raise
        except OSError:
            logger.debug("LSP stderr stream closed for %s", self.server_id, exc_info=True)
            return

    async def _send_raw(self, payload: Mapping[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None or self._proc.returncode is not None:
            raise LSPProtocolError(f"LSP server {self.server_id} stdin is closed")
        self._proc.stdin.write(encode_message(payload))
        await self._proc.stdin.drain()

    async def notify(self, method: str, params: Any = None) -> None:
        await self._send_raw(make_notification(method, params))

    async def request(self, method: str, params: Any = None, *, timeout_s: float = 10.0) -> Any:
        self._req_id += 1
        req_id = self._req_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await self._send_raw(make_request(req_id, method, params))
            return await asyncio.wait_for(fut, timeout=timeout_s)
        finally:
            self._pending.pop(req_id, None)

    async def _read_loop(self) -> None:
        proc = self._proc
        stdout = proc.stdout if proc is not None else None
        if stdout is None:
            return
        try:
            while not self._closed:
                msg = await read_message(stdout)
                if msg is None:
                    break
                await self._dispatch_message(msg)
        except asyncio.CancelledError:
            raise
        except (LSPProtocolError, LSPRequestError, OSError, TimeoutError, RuntimeError) as exc:
            logger.debug("LSP read loop terminated for %s: %s", self.server_id, exc)
            self._fail_all_pending(exc)
        else:
            self._fail_all_pending(LSPProtocolError(f"LSP server {self.server_id} exited"))

    def _fail_all_pending(self, exc: Exception) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def _dispatch_message(self, msg: dict[str, Any]) -> None:
        if "id" in msg and "method" not in msg:
            req_id = msg.get("id")
            fut = self._pending.pop(req_id, None) if isinstance(req_id, int) else None
            if fut is not None and not fut.done():
                if "error" in msg and isinstance(msg["error"], Mapping):
                    err = msg["error"]
                    fut.set_exception(
                        LSPRequestError(
                            int(err.get("code") or -32000),
                            str(err.get("message") or "LSP request error"),
                            err.get("data"),
                        )
                    )
                else:
                    fut.set_result(msg.get("result"))
            return

        method = str(msg.get("method") or "")
        params = msg.get("params")
        if "id" in msg:
            # Respond cleanly to server-initiated requests so real servers never stall.
            reply: Any = None
            if method == "workspace/configuration" and isinstance(params, Mapping):
                items = params.get("items")
                reply = [{} for _ in items] if isinstance(items, list) else []
            with contextlib.suppress(LSPProtocolError, OSError):
                await self._send_raw(make_response(msg["id"], reply))
            return

        if method == "textDocument/publishDiagnostics" and isinstance(params, Mapping):
            uri = str(params.get("uri") or "")
            raw_diags = params.get("diagnostics")
            diags = [dict(d) for d in raw_diags if isinstance(d, Mapping)] if isinstance(raw_diags, list) else []
            if uri:
                self._pub_seq += 1
                self._published[uri] = (self._pub_seq, diags)
                for ev in self._pub_waiters.get(uri, ()):
                    ev.set()

    async def sync_document(self, abs_path: str, text: str, *, language_id: str) -> tuple[str, int, int]:
        """Send didOpen/didChange + didSave; return ``(uri, version, publish_seq_before)``."""
        uri = path_to_uri(abs_path)
        seq_before = self._pub_seq
        prev_ver = self._doc_versions.get(uri)
        if prev_ver is None:
            ver = 1
            self._doc_versions[uri] = ver
            self._doc_texts[uri] = text
            await self.notify(
                "textDocument/didOpen",
                {"textDocument": {"uri": uri, "languageId": language_id, "version": ver, "text": text}},
            )
        else:
            ver = prev_ver + 1
            self._doc_versions[uri] = ver
            self._doc_texts[uri] = text
            await self.notify(
                "textDocument/didChange",
                {
                    "textDocument": {"uri": uri, "version": ver},
                    "contentChanges": [{"text": text}],
                },
            )
        await self.notify("textDocument/didSave", {"textDocument": {"uri": uri}, "text": text})
        self.last_used = time.monotonic()
        return uri, ver, seq_before

    async def diagnose_synced(
        self,
        uri: str,
        *,
        seq_before: int,
        wait_budget_s: float = 2.0,
    ) -> list[dict[str, Any]] | None:
        """Fetch fresh diagnostics after syncing ``uri`` via pull or push."""
        if self._supports_pull:
            try:
                res = await self.request(
                    "textDocument/diagnostic",
                    {"textDocument": {"uri": uri}},
                    timeout_s=wait_budget_s,
                )
                if isinstance(res, Mapping) and isinstance(res.get("items"), list):
                    return [dict(d) for d in res["items"] if isinstance(d, Mapping)]
                return []
            except LSPRequestError as exc:
                if exc.code == ERROR_METHOD_NOT_FOUND:
                    self._supports_pull = False
                elif exc.code == ERROR_CONTENT_MODIFIED:
                    return None
                else:
                    logger.debug("LSP pull diagnostic error on %s: %s", self.server_id, exc)
                    return None
            except TimeoutError:
                logger.debug("LSP pull diagnostic timed out for %s", self.server_id)
                return None

        # Push diagnostics path: wait for a publishDiagnostics event newer than seq_before.
        existing = self._published.get(uri)
        if existing is not None and existing[0] > seq_before:
            return list(existing[1])
        waiter = asyncio.Event()
        self._pub_waiters.setdefault(uri, []).append(waiter)
        try:
            deadline = time.monotonic() + max(0.02, float(wait_budget_s))
            while True:
                existing = self._published.get(uri)
                if existing is not None and existing[0] > seq_before:
                    return list(existing[1])
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return None
                waiter.clear()
                try:
                    await asyncio.wait_for(waiter.wait(), timeout=rem)
                except TimeoutError:
                    existing = self._published.get(uri)
                    if existing is not None and existing[0] > seq_before:
                        return list(existing[1])
                    return None
        finally:
            lst = self._pub_waiters.get(uri)
            if lst and waiter in lst:
                lst.remove(waiter)
                if not lst:
                    self._pub_waiters.pop(uri, None)

    async def close(self) -> None:
        if self._closed or getattr(self, "_closing", False):
            return
        self._closing = True
        self._started = False
        proc = self._proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.request("shutdown", None, timeout_s=1.0), timeout=1.0)
            with contextlib.suppress(Exception):
                await self.notify("exit", None)
        self._closed = True
        self._proc = None
        if proc is not None and proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except TimeoutError:
                with contextlib.suppress(OSError):
                    if os.name == "posix" and proc.pid and (pgid := os.getpgid(proc.pid)) != os.getpgrp():
                        os.killpg(pgid, signal.SIGTERM)
                    else:
                        proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
                except TimeoutError:
                    with contextlib.suppress(OSError):
                        if os.name == "posix" and proc.pid and (pgid := os.getpgid(proc.pid)) != os.getpgrp():
                            os.killpg(pgid, signal.SIGKILL)
                        else:
                            proc.kill()
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(proc.wait(), timeout=1.0)
        for task in (self._reader_task, self._stderr_task):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self._reader_task = None
        self._stderr_task = None
        self._fail_all_pending(LSPProtocolError("LSP client closed"))


__all__ = ["PersistentLSPClient", "path_to_uri"]

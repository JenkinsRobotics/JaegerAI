"""Supervised bidirectional JSON-RPC 2.0 over stdio ACP client with bounded stderr drain & process-group cleanup."""

from __future__ import annotations

from collections import deque
import contextlib
import json
import logging
import os
from pathlib import Path
import queue
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from .protocol import (
    ACP_AUTH_REQUIRED_CODE,
    PRE_EXECUTION_REFUSAL_RE,
    extract_chunk_text,
    fs_read_text_file,
    fs_write_text_file,
    invoke_permission_cb,
    model_selection_request,
    validate_permission_outcome,
)
from .registry import build_provider_subprocess_env, probe_acp_flag_support

__all__ = ["AcpClientError", "AcpSession"]

logger = logging.getLogger(__name__)

_STDERR_MAX_LINES = 80
_STDERR_LINE_CAP = 512


class AcpClientError(RuntimeError):
    """Typed ACP transport/protocol error tracking whether a coding turn was dispatched and whether replay is safe."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "acp_error",
        dispatched: bool = False,
        replay_safe: bool = False,
        stderr_tail: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.dispatched = bool(dispatched)
        self.replay_safe = bool(replay_safe)
        self.stderr_tail = stderr_tail


class AcpSession:
    """Manages one supervised bidirectional stdio JSON-RPC 2.0 ACP subprocess in an isolated POSIX process group."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: Path | str | None = None,
        env: Mapping[str, str] | None = None,
        startup_timeout_s: float = 15.0,
        on_permission_request: Callable[..., Any] | None = None,
        allow_file_requests: bool = True,
        probe_acp_flag: bool = True,
        cancel_grace_s: float = 3.0,
    ) -> None:
        if not command:
            raise AcpClientError("ACP command cannot be empty.", code="bad_command", dispatched=False, replay_safe=True)
        self._command = [str(c) for c in command]
        self._cwd = str(Path(cwd).expanduser().resolve()) if cwd else str(Path.cwd().resolve())
        # Strict allowlisted environment ONLY — never copy the full Gateway os.environ by default.
        self._env = dict(env) if env is not None else build_provider_subprocess_env(())
        self._startup_timeout_s = max(1.0, float(startup_timeout_s))
        self._on_permission_request = on_permission_request
        self._allow_file_requests = bool(allow_file_requests)
        self._probe_acp_flag = bool(probe_acp_flag)
        self._cancel_grace_s = max(0.25, float(cancel_grace_s))

        self._proc: subprocess.Popen[str] | None = None
        self._stdin_lock = threading.Lock()
        self._inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=_STDERR_MAX_LINES)
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._req_id = 0
        self.session_id: str = ""
        self.server_info: dict[str, Any] = {}
        self.session_info: dict[str, Any] = {}

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def stderr_tail(self) -> str:
        return "\n".join(self._stderr_tail).strip()

    def _pump_stdout(self, stream: Any) -> None:
        try:
            for raw in stream:
                line = raw.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    self._inbox.put(parsed)
        except (OSError, ValueError) as exc:
            logger.debug("ACP stdout pump ended: %s", exc)
        finally:
            self._inbox.put(None)

    def _pump_stderr(self, stream: Any) -> None:
        try:
            for raw in stream:
                line = raw.rstrip("\r\n")
                if line:
                    self._stderr_tail.append(line[:_STDERR_LINE_CAP])
        except (OSError, ValueError) as exc:
            logger.debug("ACP stderr pump ended: %s", exc)

    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if self._probe_acp_flag and len(self._command) > 1 and "--acp" in self._command[1:]:
            supported = probe_acp_flag_support(self._command[0], self._command[1:], env=self._env)
            if supported is False:
                raise AcpClientError(
                    f"ACP transport not supported by '{self._command[0]}': `--acp` is not advertised by `--help`.",
                    code="acp_unsupported",
                    dispatched=False,
                    replay_safe=True,
                )
        self._inbox = queue.Queue()
        self._stderr_tail.clear()
        try:
            self._proc = subprocess.Popen(
                self._command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                cwd=self._cwd,
                env=self._env,
                start_new_session=True,
            )
        except OSError as exc:
            raise AcpClientError(
                f"Failed to start ACP process '{self._command[0]}': {exc}",
                code="not_starting",
                dispatched=False,
                replay_safe=True,
            ) from exc
        if self._proc.stdin is None or self._proc.stdout is None or self._proc.stderr is None:
            self.close()
            raise AcpClientError(
                "ACP subprocess did not expose stdin/stdout/stderr pipes.",
                code="not_starting",
                dispatched=False,
                replay_safe=True,
            )
        self._stdout_thread = threading.Thread(
            target=self._pump_stdout,
            args=(self._proc.stdout,),
            name="jaeger-acp-stdout",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=self._pump_stderr,
            args=(self._proc.stderr,),
            name="jaeger-acp-stderr",
            daemon=True,
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _send_obj(self, payload: Mapping[str, Any], *, dispatched: bool = False) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise AcpClientError(
                "ACP process is not running.",
                code="not_running",
                dispatched=dispatched,
                replay_safe=not dispatched,
                stderr_tail=self.stderr_tail,
            )
        raw = json.dumps(payload, ensure_ascii=False) + "\n"
        try:
            with self._stdin_lock:
                proc.stdin.write(raw)
                proc.stdin.flush()
        except OSError as exc:
            if self._stderr_thread is not None:
                self._stderr_thread.join(timeout=0.5)
            raise AcpClientError(
                f"ACP write failed ({exc}): {self.stderr_tail or 'broken pipe'}",
                code="broken_pipe",
                dispatched=dispatched,
                replay_safe=not dispatched,
                stderr_tail=self.stderr_tail,
            ) from exc

    def _reply_server_request(self, message_id: Any, *, result: Any = None, error: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": message_id}
        if error is not None:
            payload["error"] = error
        else:
            payload["result"] = result
        try:
            self._send_obj(payload, dispatched=True)
        except AcpClientError as exc:
            logger.debug("Failed sending ACP callback reply: %s", exc)

    def _handle_server_request(
        self,
        msg: Mapping[str, Any],
        *,
        allow_file_requests: bool,
        cancel_event: threading.Event | None,
        stats: dict[str, int],
    ) -> None:
        message_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), Mapping) else {}
        stats["callbacks_handled"] += 1

        if method == "session/request_permission":
            offered = params.get("options") if isinstance(params.get("options"), list) else []
            if cancel_event is not None and cancel_event.is_set():
                self._reply_server_request(message_id, result={"outcome": {"outcome": "cancelled"}})
                return
            if self._on_permission_request is None:
                # Fail closed: never hang and never silently auto-approve without an approval handler.
                self._reply_server_request(message_id, result={"outcome": {"outcome": "cancelled"}})
                return
            try:
                raw_outcome = invoke_permission_cb(self._on_permission_request, params, cancel_event)
                validated = validate_permission_outcome(raw_outcome, offered)
                self._reply_server_request(message_id, result=validated)
            except Exception as exc:  # noqa: BLE001
                logger.warning("ACP permission handler failed; failing closed: %s", exc, exc_info=True)
                self._reply_server_request(message_id, result={"outcome": {"outcome": "cancelled"}})
            return

        if method in ("fs/read_text_file", "fs/readTextFile"):
            if not allow_file_requests:
                self._reply_server_request(
                    message_id,
                    error={"code": -32601, "message": "File read access is disabled for this ACP request."},
                )
                return
            try:
                res = fs_read_text_file(params, self._cwd)
                self._reply_server_request(message_id, result=res)
            except (PermissionError, OSError, ValueError) as exc:
                self._reply_server_request(message_id, error={"code": -32602, "message": str(exc)})
            return

        if method in ("fs/write_text_file", "fs/writeTextFile"):
            if not allow_file_requests:
                self._reply_server_request(
                    message_id,
                    error={"code": -32601, "message": "File write access is disabled for this ACP request."},
                )
                return
            try:
                fs_write_text_file(params, self._cwd)
                stats["fs_writes"] += 1
                self._reply_server_request(message_id, result=None)
            except (PermissionError, OSError, ValueError) as exc:
                self._reply_server_request(message_id, error={"code": -32602, "message": str(exc)})
            return

        self._reply_server_request(
            message_id,
            error={"code": -32601, "message": f"ACP client method '{method}' is not supported by jaeger-acp."},
        )

    def _collect_early_exit(self, *, method: str, dispatched: bool) -> AcpClientError:
        if self._stderr_thread is not None:
            self._stderr_thread.join(timeout=1.0)
        tail = self.stderr_tail
        rc = self._proc.poll() if self._proc is not None else None
        detail = tail or (f"exit code {rc}" if rc is not None else "EOF")
        return AcpClientError(
            f"ACP subprocess exited before replying to {method} ({detail}).",
            code="exited_before_reply",
            dispatched=dispatched,
            replay_safe=not dispatched,
            stderr_tail=tail,
        )

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float = 30.0,
        on_notification: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
        allow_file_requests: bool | None = None,
        is_prompt_turn: bool = False,
        stats: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        self._req_id += 1
        rid = self._req_id
        effective_fs = self._allow_file_requests if allow_file_requests is None else bool(allow_file_requests)
        run_stats = stats if stats is not None else {"answer_chunks": 0, "tool_updates": 0, "callbacks_handled": 0, "fs_writes": 0}
        self._send_obj(
            {"jsonrpc": "2.0", "id": rid, "method": method, "params": dict(params or {})},
            dispatched=is_prompt_turn,
        )
        deadline = time.monotonic() + max(0.5, float(timeout_s))
        cancel_sent = False
        cancel_deadline: float | None = None

        while True:
            now = time.monotonic()
            if cancel_event is not None and cancel_event.is_set():
                if is_prompt_turn:
                    if not cancel_sent:
                        cancel_sent = True
                        cancel_deadline = now + self._cancel_grace_s
                        self.cancel()
                    elif cancel_deadline is not None and now >= cancel_deadline:
                        self.close()
                        return {"stopReason": "cancelled", "_jaeger_cancelled": True}
                else:
                    self.close()
                    raise AcpClientError(
                        f"ACP request '{method}' cancelled before prompt dispatch.",
                        code="cancelled",
                        dispatched=False,
                        replay_safe=False,
                        stderr_tail=self.stderr_tail,
                    )

            active_deadline = min(deadline, cancel_deadline) if cancel_deadline is not None else deadline
            remaining = active_deadline - now
            if remaining <= 0:
                if cancel_sent:
                    self.close()
                    return {"stopReason": "cancelled", "_jaeger_cancelled": True}
                raise AcpClientError(
                    f"ACP request '{method}' timed out after {timeout_s:.1f}s.",
                    code="timeout",
                    dispatched=is_prompt_turn,
                    replay_safe=not is_prompt_turn,
                    stderr_tail=self.stderr_tail,
                )

            try:
                msg = self._inbox.get(timeout=min(0.05, remaining))
            except queue.Empty:
                if self._proc is not None and self._proc.poll() is not None and self._inbox.empty():
                    if cancel_sent:
                        return {"stopReason": "cancelled", "_jaeger_cancelled": True}
                    raise self._collect_early_exit(method=method, dispatched=is_prompt_turn) from None
                continue

            if msg is None:
                if cancel_sent:
                    return {"stopReason": "cancelled", "_jaeger_cancelled": True}
                raise self._collect_early_exit(method=method, dispatched=is_prompt_turn)

            has_method = isinstance(msg.get("method"), str) and bool(msg.get("method"))
            has_id = "id" in msg and msg.get("id") is not None

            # Notification (no id)
            if has_method and not has_id:
                if on_notification is not None:
                    on_notification(msg)
                continue

            # Bidirectional server->client JSON-RPC request (both method and id)
            if has_method and has_id:
                self._handle_server_request(
                    msg,
                    allow_file_requests=effective_fs,
                    cancel_event=cancel_event,
                    stats=run_stats,
                )
                continue

            # Response to an unrelated request id
            if msg.get("id") != rid:
                continue

            if "error" in msg and msg["error"] is not None:
                err = msg["error"]
                em = str(err.get("message") if isinstance(err, Mapping) else err)
                ec = err.get("code") if isinstance(err, Mapping) else "rpc_error"
                if cancel_sent:
                    return {"stopReason": "cancelled", "_jaeger_cancelled": True}
                zero_side_effects = (
                    run_stats["answer_chunks"] == 0
                    and run_stats["tool_updates"] == 0
                    and run_stats["callbacks_handled"] == 0
                    and run_stats["fs_writes"] == 0
                )
                is_pure_refusal = (
                    (not is_prompt_turn)
                    or (
                        zero_side_effects
                        and (ec == ACP_AUTH_REQUIRED_CODE or bool(PRE_EXECUTION_REFUSAL_RE.search(em)))
                    )
                )
                raise AcpClientError(
                    f"ACP {method} error ({ec}): {em}",
                    code=str(ec),
                    dispatched=is_prompt_turn,
                    replay_safe=is_pure_refusal,
                    stderr_tail=self.stderr_tail,
                )

            res = msg.get("result")
            return dict(res) if isinstance(res, Mapping) else {"value": res}

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        self._send_obj({"jsonrpc": "2.0", "method": method, "params": dict(params or {})})

    def initialize(self, *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        self.start()
        res = self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": self._allow_file_requests, "writeTextFile": self._allow_file_requests},
                },
                "clientInfo": {"name": "jaeger-acp", "version": "0.2.0"},
            },
            timeout_s=self._startup_timeout_s,
            cancel_event=cancel_event,
            allow_file_requests=False,
        )
        self.server_info = dict(res)
        return res

    def new_session(
        self,
        cwd: Path | str | None = None,
        *,
        cancel_event: threading.Event | None = None,
    ) -> str:
        target_cwd = str(Path(cwd).expanduser().resolve()) if cwd else self._cwd
        self._cwd = target_cwd
        res = self.request(
            "session/new",
            {"cwd": target_cwd, "mcpServers": []},
            timeout_s=self._startup_timeout_s,
            cancel_event=cancel_event,
            allow_file_requests=False,
        )
        sid = str(res.get("sessionId") or res.get("session_id") or "").strip()
        if not sid:
            raise AcpClientError(
                "ACP session/new returned no sessionId.",
                code="bad_session",
                dispatched=False,
                replay_safe=True,
            )
        self.session_id = sid
        self.session_info = dict(res)
        return sid

    def load_session(
        self,
        session_id: str,
        cwd: Path | str | None = None,
        *,
        cancel_event: threading.Event | None = None,
    ) -> str:
        target_cwd = str(Path(cwd).expanduser().resolve()) if cwd else self._cwd
        self._cwd = target_cwd
        res = self.request(
            "session/load",
            {"sessionId": str(session_id), "cwd": target_cwd, "mcpServers": []},
            timeout_s=self._startup_timeout_s,
            cancel_event=cancel_event,
            allow_file_requests=False,
        )
        self.session_id = str(res.get("sessionId") or session_id)
        self.session_info = dict(res)
        return self.session_id

    def select_model(self, model_id: str) -> bool:
        selection = model_selection_request(self.session_info, model_id)
        if selection is None:
            return False
        method, params = selection
        try:
            self.request(method, params, timeout_s=self._startup_timeout_s, allow_file_requests=False)
            return True
        except AcpClientError as exc:
            logger.warning("ACP model selection (%s=%s) declined; keeping session default: %s", method, model_id, exc)
            return False

    def prompt(
        self,
        text: str,
        *,
        timeout_s: float = 120.0,
        on_delta: Callable[[str, str], None] | None = None,
        on_tool_update: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        if cancel_event is not None and cancel_event.is_set():
            return {
                "ok": False,
                "verdict": "cancelled",
                "session_id": self.session_id,
                "content": "",
                "thoughts": "",
                "stop_reason": "cancelled",
                "updates": [],
            }
        if not self.session_id:
            self.new_session()

        answer_chunks: list[str] = []
        thought_chunks: list[str] = []
        updates: list[dict[str, Any]] = []
        stats = {"answer_chunks": 0, "tool_updates": 0, "callbacks_handled": 0, "fs_writes": 0}

        def _on_note(msg: dict[str, Any]) -> None:
            if msg.get("method") != "session/update":
                return
            params = msg.get("params") if isinstance(msg.get("params"), Mapping) else {}
            upd = params.get("update")
            if not isinstance(upd, Mapping):
                return
            upd_dict = dict(upd)
            updates.append(upd_dict)
            kind = str(upd_dict.get("sessionUpdate") or "").strip()

            if kind == "agent_thought_chunk":
                chunk = extract_chunk_text(upd_dict)
                if chunk:
                    thought_chunks.append(chunk)
                    if on_delta is not None:
                        on_delta(chunk, "reasoning")
                return

            if kind == "agent_message_chunk":
                chunk = extract_chunk_text(upd_dict)
                if chunk:
                    answer_chunks.append(chunk)
                    stats["answer_chunks"] += 1
                    if on_delta is not None:
                        on_delta(chunk, "answer")
                return

            if kind in ("tool_call", "tool_call_update"):
                stats["tool_updates"] += 1
                if on_tool_update is not None:
                    on_tool_update(upd_dict)
                return

            # Legacy minimal ACP mocks omit `sessionUpdate` entirely while sending `content.text` or `text`.
            # Any explicit non-answer sessionUpdate (plan, usage_update, user_message_chunk, etc.) NEVER enters answers.
            if not kind:
                chunk = extract_chunk_text(upd_dict)
                if chunk:
                    answer_chunks.append(chunk)
                    stats["answer_chunks"] += 1
                    if on_delta is not None:
                        on_delta(chunk, "answer")

        res = self.request(
            "session/prompt",
            {
                "sessionId": self.session_id,
                "prompt": [{"type": "text", "text": str(text or "")}],
            },
            timeout_s=timeout_s,
            on_notification=_on_note,
            cancel_event=cancel_event,
            is_prompt_turn=True,
            stats=stats,
        )
        stop_reason = str(res.get("stopReason") or res.get("stop_reason") or "end_turn")
        cancelled = bool(res.get("_jaeger_cancelled")) or stop_reason == "cancelled" or (
            cancel_event is not None and cancel_event.is_set()
        )
        answer_text = "".join(answer_chunks).strip()
        if not answer_text and not cancelled:
            answer_text = str(res.get("content") or res.get("text") or "").strip()
        thoughts_text = "".join(thought_chunks).strip()
        return {
            "ok": not cancelled,
            "verdict": "cancelled" if cancelled else "complete",
            "session_id": self.session_id,
            "content": answer_text,
            "thoughts": thoughts_text,
            "stop_reason": "cancelled" if cancelled else stop_reason,
            "updates": updates,
            "stats": stats,
        }

    def cancel(self) -> None:
        if self.session_id:
            with contextlib.suppress(AcpClientError, OSError):
                self._send_obj(
                    {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": self.session_id}},
                    dispatched=True,
                )

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.poll() is None and self.session_id and proc.stdin is not None:
            with contextlib.suppress(OSError, ValueError):
                with self._stdin_lock:
                    proc.stdin.write(
                        json.dumps({"jsonrpc": "2.0", "method": "session/close", "params": {"sessionId": self.session_id}})
                        + "\n"
                    )
                    proc.stdin.flush()
        if proc.stdin is not None:
            with contextlib.suppress(OSError):
                proc.stdin.close()
        if proc.poll() is None:
            try:
                pgid = os.getpgid(proc.pid)
                if pgid != os.getpgrp():
                    os.killpg(pgid, signal.SIGTERM)
                else:
                    proc.terminate()
            except OSError:
                with contextlib.suppress(OSError):
                    proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    pgid = os.getpgid(proc.pid)
                    if pgid != os.getpgrp():
                        os.killpg(pgid, signal.SIGKILL)
                    else:
                        proc.kill()
                except OSError:
                    with contextlib.suppress(OSError):
                        proc.kill()
                with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                    proc.wait(timeout=2.0)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()

    def __enter__(self) -> "AcpSession":
        self.initialize()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

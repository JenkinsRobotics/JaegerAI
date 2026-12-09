"""JSON-RPC 2.0 over stdio Agent Client Protocol (ACP) subprocess session with process-group cleanup."""

from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

__all__ = ["AcpClientError", "AcpSession"]


class AcpClientError(RuntimeError):
    def __init__(self, message: str, *, code: str = "acp_error") -> None:
        super().__init__(message)
        self.code = code


class AcpSession:
    """Manages one stdio JSON-RPC 2.0 ACP subprocess in an isolated POSIX process group."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: Path | str | None = None,
        env: Mapping[str, str] | None = None,
        startup_timeout_s: float = 10.0,
    ) -> None:
        if not command:
            raise AcpClientError("ACP command cannot be empty.", code="bad_command")
        self._command = [str(c) for c in command]
        self._cwd = str(Path(cwd).expanduser().resolve()) if cwd else None
        merged_env = dict(os.environ)
        if env:
            merged_env.update({str(k): str(v) for k, v in env.items()})
        self._env = merged_env
        self._startup_timeout_s = float(startup_timeout_s)
        self._proc: subprocess.Popen[bytes] | None = None
        self._buf = bytearray()
        self._req_id = 0
        self.session_id: str = ""
        self.server_info: dict[str, Any] = {}

    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._buf.clear()
        try:
            self._proc = subprocess.Popen(
                self._command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                cwd=self._cwd,
                env=self._env,
                start_new_session=True,
            )
        except OSError as exc:
            raise AcpClientError(f"Failed to start ACP process: {exc}", code="not_starting") from exc

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def _send_obj(self, payload: Mapping[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None or self._proc.poll() is not None:
            raise AcpClientError("ACP process is not running.", code="not_running")
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self._proc.stdin.write(raw)
        self._proc.stdin.flush()

    def _pop_buffered_line(self) -> str | None:
        nl = self._buf.find(b"\n")
        if nl == -1:
            return None
        line = bytes(self._buf[: nl + 1])
        del self._buf[: nl + 1]
        return line.decode("utf-8", errors="replace")

    def _read_line(self, *, deadline: float) -> str:
        cached = self._pop_buffered_line()
        if cached is not None:
            return cached
        if self._proc is None or self._proc.stdout is None:
            raise AcpClientError("ACP stdout unavailable.", code="not_running")
        fd = self._proc.stdout.fileno()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AcpClientError("ACP request timed out waiting for response.", code="timeout")
            ready, _, _ = select.select([fd], [], [], min(0.25, remaining))
            if ready:
                chunk = os.read(fd, 8192)
                if not chunk:
                    if self._buf:
                        tail = bytes(self._buf).decode("utf-8", errors="replace")
                        self._buf.clear()
                        return tail
                    err_tail = ""
                    if self._proc.stderr is not None:
                        try:
                            err_tail = self._proc.stderr.read(400).decode("utf-8", errors="replace").strip()
                        except Exception:  # noqa: BLE001
                            pass
                    raise AcpClientError(
                        f"ACP subprocess exited before replying ({err_tail or 'EOF'}).",
                        code="exited_before_reply",
                    )
                self._buf.extend(chunk)
                line = self._pop_buffered_line()
                if line is not None:
                    return line
            elif self._proc.poll() is not None:
                if self._buf:
                    tail = bytes(self._buf).decode("utf-8", errors="replace")
                    self._buf.clear()
                    return tail
                raise AcpClientError(f"ACP subprocess exited with code {self._proc.returncode}.", code="not_starting")

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float = 30.0,
        on_notification: Any = None,
    ) -> dict[str, Any]:
        self._req_id += 1
        rid = self._req_id
        self._send_obj({"jsonrpc": "2.0", "id": rid, "method": method, "params": dict(params or {})})
        deadline = time.monotonic() + max(0.5, float(timeout_s))
        while True:
            raw = self._read_line(deadline=deadline).strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            if "id" not in msg:
                if on_notification is not None:
                    on_notification(msg)
                continue
            if msg.get("id") != rid:
                continue
            if "error" in msg and msg["error"] is not None:
                err = msg["error"]
                em = err.get("message") if isinstance(err, dict) else str(err)
                ec = err.get("code") if isinstance(err, dict) else "rpc_error"
                raise AcpClientError(f"ACP {method} error ({ec}): {em}", code=str(ec))
            res = msg.get("result")
            return res if isinstance(res, dict) else {"value": res}

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        self._send_obj({"jsonrpc": "2.0", "method": method, "params": dict(params or {})})

    def initialize(self) -> dict[str, Any]:
        self.start()
        res = self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientInfo": {"name": "jaeger-acp", "version": "0.1.0"},
                "capabilities": {"fs": {"readTextFile": True, "writeTextFile": True}},
            },
            timeout_s=self._startup_timeout_s,
        )
        self.server_info = dict(res)
        return res

    def new_session(self, cwd: Path | str | None = None) -> str:
        target_cwd = str(Path(cwd).expanduser().resolve()) if cwd else (self._cwd or os.getcwd())
        res = self.request("session/new", {"cwd": target_cwd, "mcpServers": []}, timeout_s=self._startup_timeout_s)
        sid = str(res.get("sessionId") or res.get("session_id") or "").strip()
        if not sid:
            raise AcpClientError("ACP session/new returned no sessionId.", code="bad_session")
        self.session_id = sid
        return sid

    def load_session(self, session_id: str, cwd: Path | str | None = None) -> str:
        target_cwd = str(Path(cwd).expanduser().resolve()) if cwd else (self._cwd or os.getcwd())
        res = self.request(
            "session/load",
            {"sessionId": str(session_id), "cwd": target_cwd, "mcpServers": []},
            timeout_s=self._startup_timeout_s,
        )
        self.session_id = str(res.get("sessionId") or session_id)
        return self.session_id

    def prompt(self, text: str, *, timeout_s: float = 120.0) -> dict[str, Any]:
        if not self.session_id:
            self.new_session()
        chunks: list[str] = []
        updates: list[dict[str, Any]] = []

        def _on_note(msg: dict[str, Any]) -> None:
            if msg.get("method") != "session/update":
                return
            params = msg.get("params") or {}
            upd = params.get("update") if isinstance(params, dict) else None
            if isinstance(upd, dict):
                updates.append(upd)
                content = upd.get("content")
                if isinstance(content, dict) and isinstance(content.get("text"), str):
                    chunks.append(content["text"])
                elif isinstance(upd.get("text"), str):
                    chunks.append(upd["text"])

        res = self.request(
            "session/prompt",
            {
                "sessionId": self.session_id,
                "prompt": [{"type": "text", "text": str(text or "")}],
            },
            timeout_s=timeout_s,
            on_notification=_on_note,
        )
        final_text = "".join(chunks).strip() or str(res.get("content") or res.get("text") or "").strip()
        return {
            "ok": True,
            "session_id": self.session_id,
            "content": final_text,
            "stop_reason": str(res.get("stopReason") or res.get("stop_reason") or "end_turn"),
            "updates": updates,
        }

    def cancel(self) -> None:
        if self.session_id:
            try:
                self.notify("session/cancel", {"sessionId": self.session_id})
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.poll() is None and self.session_id:
            try:
                raw = (json.dumps({"jsonrpc": "2.0", "method": "session/close", "params": {"sessionId": self.session_id}}) + "\n").encode("utf-8")
                if proc.stdin is not None:
                    proc.stdin.write(raw)
                    proc.stdin.flush()
            except Exception:  # noqa: BLE001
                pass
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        if proc.poll() is None:
            try:
                pgid = os.getpgid(proc.pid)
                os.killpg(pgid, signal.SIGTERM)
            except Exception:  # noqa: BLE001
                try:
                    proc.terminate()
                except Exception:  # noqa: BLE001
                    pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:  # noqa: BLE001
                    proc.kill()
                proc.wait(timeout=2.0)
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self) -> "AcpSession":
        self.initialize()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

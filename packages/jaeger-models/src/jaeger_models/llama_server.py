"""Warm resident llama.cpp server (text + multimodal vision) implementing ModelPort.

Keeps one local GGUF + mmproj checkpoint warm in Apple Silicon Metal memory so
voice conversation AND fresh-frame gimbal camera questions share the exact same
resident model slot (zero competing heavy models, zero cold-start reload per turn).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from jaeger_contracts import ModelProfile
from .providers import _emit_delta
import logging

logger = logging.getLogger(__name__)


def default_llama_server_bin(assets_dir: Path | None = None) -> Path | None:
    """Locate the Metal llama-server binary (Jaeger assets first, then PATH)."""
    base = Path(assets_dir).expanduser() if assets_dir else (Path.home() / ".jaeger")
    cand = base / "bin/video-inference/llama-server"
    if cand.is_file() and os.access(cand, os.X_OK):
        return cand
    found = shutil.which("llama-server")
    return Path(found) if found else None


def default_local_gguf_paths(assets_dir: Path | None = None) -> tuple[Path | None, Path | None]:
    """Discover the first installed ``(model_gguf, mmproj_gguf)`` pair under ``assets_dir/models``."""
    base = Path(assets_dir).expanduser() if assets_dir else (Path.home() / ".jaeger")
    models_root = base / "models"
    if not models_root.is_dir():
        return (None, None)
    for subdir in sorted(models_root.iterdir()):
        if not subdir.is_dir():
            continue
        ggufs = sorted(subdir.glob("*.gguf"))
        mmproj = next((p for p in ggufs if p.name.lower().startswith("mmproj")), None)
        model = next((p for p in ggufs if not p.name.lower().startswith("mmproj")), None)
        if model is not None:
            return (model, mmproj)
    return (None, None)


def _process_rss_mb(pid: int | None) -> float | None:
    if not pid or pid <= 0:
        return None
    try:
        out = subprocess.check_output(
            ["ps", "-p", str(pid), "-o", "rss="],
            text=True,
            timeout=2.0,
        ).strip()
        if out:
            return round(int(out) / 1024.0, 1)
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return None


class WarmLlamaServer:
    """Lifecycle supervisor for a single warm local loopback llama-server process."""

    def __init__(
        self,
        *,
        model_path: Path,
        mmproj_path: Path | None = None,
        binary: Path | None = None,
        host: str = "127.0.0.1",
        port: int = 8091,
        ctx_size: int = 8192,
        n_gpu_layers: int = 99,
        parallel: int = 1,
        reasoning: str = "off",
        log_path: Path | None = None,
    ) -> None:
        self.model_path = Path(model_path).expanduser().resolve()
        self.mmproj_path = Path(mmproj_path).expanduser().resolve() if mmproj_path else None
        self.binary = Path(binary).expanduser().resolve() if binary else default_llama_server_bin()
        self.host = host
        self.port = int(port)
        self.ctx_size = max(2048, int(ctx_size))
        self.n_gpu_layers = int(n_gpu_layers)
        self.parallel = max(1, int(parallel))
        self.reasoning = str(reasoning or "off")
        self.log_path = Path(log_path) if log_path else None
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_fh: Any = None
        self._lock = threading.Lock()
        self.started_at: float = 0.0

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def pid(self) -> int | None:
        proc = self._proc
        return proc.pid if proc is not None and proc.poll() is None else None

    def start(self, *, wait_timeout_s: float = 60.0) -> dict[str, Any]:
        if self.binary is None or not self.binary.is_file():
            raise FileNotFoundError("llama-server binary not found")
        if not self.model_path.is_file():
            raise FileNotFoundError(f"GGUF model not found: {self.model_path}")
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self.health()
            cmd = [
                str(self.binary),
                "-m", str(self.model_path),
                "--host", self.host,
                "--port", str(self.port),
                "-c", str(self.ctx_size),
                "-ngl", str(self.n_gpu_layers),
                "-np", str(self.parallel),
                "-fa", "on",
                "--jinja",
                "--reasoning", self.reasoning,
            ]
            if self.mmproj_path is not None and self.mmproj_path.is_file():
                cmd += ["--mmproj", str(self.mmproj_path)]
            stderr_target: Any = subprocess.DEVNULL
            if self.log_path is not None:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                self._log_fh = self.log_path.open("ab")
                stderr_target = self._log_fh
            self.started_at = time.monotonic()
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=stderr_target,
                stderr=stderr_target,
            )
        return self.wait_ready(timeout_s=wait_timeout_s)

    def health(self) -> dict[str, Any]:
        proc = self._proc
        if proc is not None and proc.poll() is not None:
            return {"ok": False, "status": "exited", "returncode": proc.returncode}
        try:
            with urlopen(self.base_url + "/health", timeout=2.0) as resp:  # noqa: S310 - loopback
                payload = json.loads(resp.read() or b"{}")
                st = str(payload.get("status") or "ok")
                return {
                    "ok": st == "ok",
                    "status": st,
                    "pid": self.pid,
                    "rss_mb": _process_rss_mb(self.pid),
                    "base_url": self.base_url,
                    "multimodal": bool(self.mmproj_path and self.mmproj_path.is_file()),
                }
        except (HTTPError, URLError, OSError, ValueError) as exc:
            return {"ok": False, "status": "loading", "error": str(exc), "pid": self.pid}

    def wait_ready(self, *, timeout_s: float = 60.0) -> dict[str, Any]:
        deadline = time.monotonic() + max(1.0, float(timeout_s))
        last: dict[str, Any] = {"ok": False, "status": "timeout"}
        while time.monotonic() < deadline:
            last = self.health()
            if last.get("ok"):
                last["startup_s"] = round(time.monotonic() - self.started_at, 2)
                return last
            if last.get("status") == "exited":
                raise RuntimeError(f"llama-server exited early (rc={last.get('returncode')})")
            time.sleep(0.25)
        raise TimeoutError(f"llama-server did not become ready within {timeout_s}s: {last}")

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            fh = self._log_fh
            self._log_fh = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5.0)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
        if fh is not None:
            try:
                fh.close()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)


def _to_openai_messages(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        role = str(m.get("role") or "user")
        content = m.get("content")
        images = m.get("images")
        row: dict[str, Any] = {"role": role}
        if isinstance(images, list) and images and role == "user":
            parts: list[dict[str, Any]] = []
            if content:
                parts.append({"type": "text", "text": str(content)})
            for img in images[:4]:
                raw = str(img)
                url = raw if raw.startswith("data:") else f"data:image/jpeg;base64,{raw}"
                parts.append({"type": "image_url", "image_url": {"url": url}})
            row["content"] = parts
        else:
            row["content"] = "" if content is None else content
        if m.get("tool_calls"):
            oa_tcs: list[dict[str, Any]] = []
            for idx, tc in enumerate(m["tool_calls"]):
                if not isinstance(tc, Mapping):
                    continue
                if tc.get("type") == "function" and isinstance(tc.get("function"), Mapping):
                    fn = dict(tc["function"])
                    if not isinstance(fn.get("arguments"), str):
                        fn["arguments"] = json.dumps(fn.get("arguments") or {}, ensure_ascii=False)
                    oa_tcs.append({
                        "id": str(tc.get("id") or f"call_{idx}"),
                        "type": "function",
                        "function": fn,
                    })
                else:
                    args = tc.get("arguments")
                    args_str = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)
                    oa_tcs.append({
                        "id": str(tc.get("id") or f"call_{idx}"),
                        "type": "function",
                        "function": {
                            "name": str(tc.get("name") or ""),
                            "arguments": args_str,
                        },
                    })
            if oa_tcs:
                row["tool_calls"] = oa_tcs
        if m.get("tool_call_id"):
            row["tool_call_id"] = str(m["tool_call_id"])
        if m.get("name"):
            row["name"] = str(m["name"])
        out.append(row)
    return out


def _to_openai_tools(tools: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not tools:
        return None
    out: list[dict[str, Any]] = []
    for t in tools:
        if t.get("type") == "function" and isinstance(t.get("function"), Mapping):
            out.append(dict(t))
        else:
            params = t.get("parameters") or t.get("input_schema") or t.get("schema") or {"type": "object", "properties": {}}
            out.append({
                "type": "function",
                "function": {
                    "name": str(t.get("name") or ""),
                    "description": str(t.get("description") or ""),
                    "parameters": dict(params) if isinstance(params, Mapping) else {"type": "object", "properties": {}},
                },
            })
    return out


class WarmLlamaServerModel:
    """OpenAI-compatible loopback client for one warm resident llama-server (text + vision)."""

    def __init__(
        self,
        *,
        base_url: str,
        model_id: str = "local-gguf",
        context_window: int = 8192,
        timeout_s: float = 90.0,
        chat_slot: int | None = None,
        vision_slot: int | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._model_id = model_id
        self._ctx = int(context_window)
        self._timeout_s = float(timeout_s)
        self._chat_slot = chat_slot
        self._vision_slot = vision_slot

    @property
    def name(self) -> str:
        return self._model_id

    @property
    def model_id(self) -> str:
        return self._model_id

    def profile(self, model_id: str | None = None) -> ModelProfile:
        return ModelProfile(
            model_id=model_id or self._model_id,
            provider="llama_server",
            context_window=self._ctx,
        )

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 512,
        on_delta: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._model_id,
            "messages": _to_openai_messages(messages),
            "temperature": max(0.0, float(temperature)),
            "max_tokens": max(32, int(max_tokens)),
            "stream": True,
        }
        if self._chat_slot is not None:
            payload["id_slot"] = self._chat_slot
        oa_tools = _to_openai_tools(tools)
        if oa_tools:
            payload["tools"] = oa_tools
            payload["tool_choice"] = "auto"

        req = Request(
            self.base_url + "/v1/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        first_token_ms: float | None = None
        content_parts: list[str] = []
        tc_acc: dict[int, dict[str, Any]] = {}
        usage: dict[str, Any] = {}
        cancelled = False

        with urlopen(req, timeout=self._timeout_s) as resp:  # noqa: S310 - local loopback
            for raw in resp:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except ValueError:
                    continue
                if isinstance(chunk.get("usage"), dict):
                    usage = dict(chunk["usage"])
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                tok = delta.get("content")
                if isinstance(tok, str) and tok:
                    if first_token_ms is None:
                        first_token_ms = round((time.monotonic() - t0) * 1000.0, 1)
                    content_parts.append(tok)
                    _emit_delta("text", tok)
                    if on_delta is not None:
                        on_delta(tok)
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    slot = tc_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc.get("id"):
                        slot["id"] = str(tc["id"])
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += str(fn["name"])
                    if fn.get("arguments"):
                        slot["arguments"] += str(fn["arguments"])

        tool_calls: list[dict[str, Any]] = []
        for idx in sorted(tc_acc):
            slot = tc_acc[idx]
            raw_args = slot["arguments"].strip() or "{}"
            try:
                parsed_args = json.loads(raw_args)
            except ValueError:
                parsed_args = {}
            tool_calls.append({
                "id": slot["id"] or f"call_{idx}",
                "name": slot["name"],
                "arguments": parsed_args if isinstance(parsed_args, dict) else {},
            })

        total_ms = round((time.monotonic() - t0) * 1000.0, 1)
        return {
            "content": "".join(content_parts),
            "tool_calls": tool_calls,
            "usage": usage,
            "model": self._model_id,
            "streamed": True,
            "cancelled": cancelled,
            "timings": {
                "first_token_ms": first_token_ms,
                "total_ms": total_ms,
            },
        }

    def describe_image(
        self,
        *,
        b64_image: str,
        prompt: str,
        max_tokens: int = 180,
    ) -> dict[str, Any]:
        """Run a fresh visual question on the SAME warm resident multimodal server."""
        t0 = time.monotonic()
        url = b64_image if b64_image.startswith("data:") else f"data:image/jpeg;base64,{b64_image}"
        payload = {
            "model": self._model_id,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": url}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
            "temperature": 0.1,
            "max_tokens": max(32, int(max_tokens)),
            "stream": False,
        }
        if self._vision_slot is not None:
            payload["id_slot"] = self._vision_slot
        req = Request(
            self.base_url + "/v1/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=self._timeout_s) as resp:  # noqa: S310 - local loopback
            body = json.loads(resp.read() or b"{}")
        choices = body.get("choices") or []
        msg = (choices[0].get("message") or {}) if choices else {}
        text = str(msg.get("content") or "").strip()
        return {
            "ok": bool(text),
            "model": self._model_id,
            "text": text,
            "vision_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "usage": body.get("usage") or {},
        }


__all__ = [
    "WarmLlamaServer",
    "WarmLlamaServerModel",
    "default_llama_server_bin",
    "default_local_gguf_paths",
]

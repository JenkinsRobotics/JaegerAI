"""Jaeger-backed local-model management and local audio streaming routes for the phone bridge."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import logging
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

from ...local_voice_mlx import (
    KOKORO_SAMPLE_RATE,
    active_stt_provider,
    kokoro_mlx_available,
    pcm16_to_mp3,
    pcm16_to_wav,
    synthesize_audio,
    synthesize_pcm_stream,
)
from ...voice_bridge import (
    ensure_voice_bridge_registry,
    resolve_voice_bridge_responder,
)
from ...voice_session_hub import VOICE_SESSION_HUB_KEY
from .phone_api_state import (
    PhoneBridgeState,
    json_error,
    no_store_json,
    read_json_object,
)

logger = logging.getLogger(__name__)

_LOCAL_MODEL_JOBS: dict[str, dict[str, Any]] = {}


def _local_models_list(models_provider: Callable[[], dict[str, Any]] | None) -> list[dict[str, Any]]:
    data = models_provider() if models_provider else {}
    return [
        m for m in (data.get("models") or ())
        if isinstance(m, dict) and m.get("is_cloud") is False
    ]


def _cookbook_entries(cookbook_provider: Callable[..., dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not cookbook_provider:
        return []
    try:
        raw = cookbook_provider()
    except TypeError:
        raw = cookbook_provider(modality=None)
    if not isinstance(raw, dict):
        return []
    for key in ("models", "entries", "catalog", "items", "recommended"):
        val = raw.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    return []


def _resident_snapshot(governor: Any) -> dict[str, Any]:
    if governor is None or not hasattr(governor, "list_resident_models"):
        return {"available": False, "resident": []}
    try:
        res = governor.list_resident_models()
    except Exception as exc:
        logger.exception("Failed to inspect resident models")
        return {"available": False, "resident": [], "error": str(exc)}
    return {"available": True, "resident": res}


def register_phone_local_models_and_audio_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    models_provider: Callable[[], dict[str, Any]] | None = None,
    model_selector: Callable[[str], dict[str, Any]] | None = None,
    cookbook_provider: Callable[..., dict[str, Any]] | None = None,
    model_puller: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    governor: Any = None,
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None = None,
    synthesize_fn: Callable[..., bytes] | None = None,
    state: PhoneBridgeState | None = None,
    workspace_root: Path | None = None,
) -> None:
    """Register Jaeger-backed /api/local-models/* and /api/audio/*-stream routes."""

    async def local_catalog(request: web.Request) -> web.Response:
        await require_auth(request)
        installed = await asyncio.to_thread(_local_models_list, models_provider)
        cookbook = await asyncio.to_thread(_cookbook_entries, cookbook_provider)
        return no_store_json({
            "models": installed,
            "installed": installed,
            "catalog": cookbook,
            "count": len(installed) + len(cookbook),
            "backend": "jaeger",
        })

    async def local_activate(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        model_id = str(body.get("model_id") or body.get("model") or body.get("id") or "").strip()
        if not model_id:
            return json_error(400, "model_id is required.")
        if model_selector is None:
            return no_store_json(
                {"detail": "Jaeger model selector is unavailable.", "reason": "not_supported", "backend": "jaeger"},
                status=501,
            )
        try:
            res = await asyncio.to_thread(model_selector, model_id)
        except Exception as exc:
            logger.exception("Failed to activate model %s", model_id)
            return json_error(400, f"Failed to activate model '{model_id}': {exc}")
        return no_store_json({"ok": True, "activated": True, "model": model_id, "result": res, "backend": "jaeger"})

    async def local_eject(request: web.Request) -> web.Response:
        await require_auth(request)
        if governor is None or not hasattr(governor, "evict_all_resident"):
            return no_store_json(
                {"ok": True, "ejected": True, "evicted": [], "detail": "No resident local models active.", "backend": "jaeger"}
            )
        try:
            evicted = await asyncio.to_thread(governor.evict_all_resident, keep_model_id=None, reason="phone_eject")
        except TypeError:
            evicted = await asyncio.to_thread(governor.evict_all_resident)
        return no_store_json({"ok": True, "ejected": True, "evicted": evicted, "backend": "jaeger"})

    async def local_download(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        model_id = str(body.get("model_id") or body.get("model") or body.get("repo_id") or "").strip()
        if not model_id:
            return json_error(400, "model_id is required.")
        if model_puller is None:
            return no_store_json(
                {"detail": "Jaeger local model puller is unavailable.", "reason": "not_supported", "backend": "jaeger"},
                status=501,
            )
        job_id = f"lmpull_{uuid.uuid4().hex[:10]}"
        job: dict[str, Any] = {
            "id": job_id,
            "job_id": job_id,
            "model_id": model_id,
            "status": "running",
            "created_at": time.time(),
            "backend": "jaeger",
        }
        _LOCAL_MODEL_JOBS[job_id] = job
        try:
            res = await asyncio.to_thread(model_puller, {"model": model_id, **body})
            job["status"] = "completed"
            job["result"] = res
            job["finished_at"] = time.time()
        except Exception as exc:
            logger.exception("Local model pull failed for %s", model_id)
            job["status"] = "failed"
            job["error"] = str(exc)
            job["finished_at"] = time.time()
            return no_store_json({"ok": False, "job": job, "detail": str(exc)}, status=502)
        return no_store_json({"ok": True, "job_id": job_id, "job": job, "backend": "jaeger"})

    async def local_jobs(request: web.Request) -> web.Response:
        await require_auth(request)
        jobs = sorted(_LOCAL_MODEL_JOBS.values(), key=lambda j: j.get("created_at", 0), reverse=True)
        return no_store_json({"jobs": jobs, "count": len(jobs), "backend": "jaeger"})

    async def local_job_detail(request: web.Request) -> web.Response:
        await require_auth(request)
        job = _LOCAL_MODEL_JOBS.get(request.match_info["job_id"])
        if not job:
            return json_error(404, "Local model job not found.")
        return no_store_json({"job": job, **job})

    async def local_search(request: web.Request) -> web.Response:
        await require_auth(request)
        q = (request.query.get("q") or request.query.get("query") or "").strip().lower()
        installed = await asyncio.to_thread(_local_models_list, models_provider)
        cookbook = await asyncio.to_thread(_cookbook_entries, cookbook_provider)
        combined = installed + cookbook
        if q:
            combined = [
                m for m in combined
                if q in str(m.get("id") or m.get("name") or m.get("model_id") or "").lower()
                or q in str(m.get("description") or "").lower()
            ]
        return no_store_json({"results": combined, "models": combined, "count": len(combined), "source": "jaeger_local"})

    async def local_server_get(request: web.Request) -> web.Response:
        await require_auth(request)
        snap = await asyncio.to_thread(_resident_snapshot, governor)
        installed = await asyncio.to_thread(_local_models_list, models_provider)
        return no_store_json({
            "running": True,
            "backend": "jaeger",
            "installed_count": len(installed),
            **snap,
        })

    async def local_server_post(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        action = str(body.get("action") or "status").strip().lower()
        if action in ("status", "refresh", "reload", "health", "start"):
            return await local_server_get(request)
        if action in ("eject", "unload"):
            return await local_eject(request)
        return json_error(400, f"Unsupported local-model server action '{action}'. Use status, refresh, start, or eject.")

    async def local_runtime_install(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        target = str(body.get("runtime") or "omlx").strip().lower()
        runtimes = {
            "omlx": bool(shutil.which("omlx")),
            "ollama": bool(shutil.which("ollama")),
            "mlx_lm": importlib.util.find_spec("mlx_lm") is not None,
            "llama_server": bool(shutil.which("llama-server")),
        }
        already = bool(runtimes.get(target) or any(runtimes.values()))
        install_cmds = {
            "omlx": "brew install omlx",
            "ollama": "brew install ollama",
            "mlx_lm": "uv pip install mlx-lm",
            "llama_server": "brew install llama.cpp",
        }
        return no_store_json({
            "ok": True,
            "runtime": target,
            "installed": already,
            "runtimes": runtimes,
            "install_command": install_cmds.get(target, "brew install ollama"),
            "backend": "jaeger",
        })

    async def local_sideload(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        rel = str(body.get("path") or body.get("file") or "").strip()
        if not rel:
            return json_error(400, "Workspace-relative model file path is required.")
        base = (workspace_root or Path.cwd()).resolve()
        target = (base / rel).resolve()
        if target != base and base not in target.parents:
            return json_error(403, "Sideload path outside workspace root is forbidden.")
        if not target.exists():
            return json_error(404, f"Model file '{rel}' not found in workspace.")
        mid = str(body.get("model_id") or body.get("name") or f"sideload:{target.name}")
        entry = {"id": mid, "name": target.name, "path": str(target), "is_cloud": False, "provider": "sideload", "registered_at": time.time()}
        if state is not None:
            sec = dict(state.get_section("sideloaded_models"))
            sec[mid] = entry
            state.set_section("sideloaded_models", sec)
        return no_store_json({"ok": True, "model": entry, "backend": "jaeger"}, status=201)

    app.router.add_get("/api/local-models/catalog", local_catalog)
    app.router.add_post("/api/local-models/activate", local_activate)
    app.router.add_post("/api/local-models/eject", local_eject)
    app.router.add_post("/api/local-models/download", local_download)
    app.router.add_post("/api/local-models/download-browsed", local_download)
    app.router.add_get("/api/local-models/jobs", local_jobs)
    app.router.add_get("/api/local-models/jobs/{job_id}", local_job_detail)
    app.router.add_get("/api/local-models/search", local_search)
    app.router.add_get("/api/local-models/server", local_server_get)
    app.router.add_post("/api/local-models/server", local_server_post)

    async def local_download_pause_resume(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        jid = str(body.get("job_id") or body.get("id") or "").strip()
        if not jid:
            return json_error(400, "job_id is required.")
        job = _LOCAL_MODEL_JOBS.get(jid)
        if not job:
            return json_error(404, f"Local model job '{jid}' not found.")
        want = "paused" if request.path.endswith("/pause") else "running"
        job["status"] = want
        job["updated_at"] = time.time()
        return no_store_json({"ok": True, "job_id": jid, "status": want, "job": job, "backend": "jaeger"})

    async def local_search_files(request: web.Request) -> web.Response:
        await require_auth(request)
        q = (request.query.get("model_id") or request.query.get("repo_id") or request.query.get("q") or "").strip().lower()
        installed = await asyncio.to_thread(_local_models_list, models_provider)
        files = [
            {"model_id": m.get("id") or m.get("name"), "filename": str(m.get("id") or m.get("name") or ""), "provider": m.get("provider", "local")}
            for m in installed
            if not q or q in str(m.get("id") or m.get("name") or "").lower()
        ]
        return no_store_json({"files": files, "count": len(files), "source": "jaeger_local"})

    async def local_quickstart(request: web.Request) -> web.Response:
        await require_auth(request)
        installed = await asyncio.to_thread(_local_models_list, models_provider)
        if not installed:
            return json_error(404, "No local Jaeger models are installed for quickstart.")
        chosen = str(installed[0].get("id") or installed[0].get("name") or "")
        if model_selector is None:
            return no_store_json({"detail": "Jaeger model selector is unavailable.", "reason": "not_supported", "backend": "jaeger"}, status=501)
        res = await asyncio.to_thread(model_selector, chosen)
        return no_store_json({"ok": True, "model": chosen, "activated": True, "result": res, "backend": "jaeger"})

    app.router.add_post("/api/local-models/download/pause", local_download_pause_resume)
    app.router.add_post("/api/local-models/download/resume", local_download_pause_resume)
    app.router.add_get("/api/local-models/search/files", local_search_files)
    app.router.add_post("/api/local-models/quickstart", local_quickstart)
    app.router.add_post("/api/local-models/runtime/install", local_runtime_install)
    app.router.add_post("/api/local-models/sideload", local_sideload)

    _register_audio_stream_routes(app, require_auth=require_auth, custom_synth=synthesize_fn, transcribe_clip_fn=transcribe_clip_fn)



def _with_request_id(frame: dict[str, Any], req_id: str | None) -> dict[str, Any]:
    if req_id:
        frame["request_id"] = req_id
    return frame


async def _stream_kokoro_pcm_frames(
    *,
    ws: web.WebSocketResponse,
    send_json: Callable[[dict[str, Any]], Any],
    send_bytes: Callable[[bytes], Any],
    text: str,
    voice: str,
    cancel_ev: threading.Event,
    req_id: str | None = None,
) -> tuple[int, int, str]:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[bytes, int, str] | BaseException | None] = asyncio.Queue()

    def _produce() -> None:
        try:
            for item in synthesize_pcm_stream(text, voice=voice, cancel_event=cancel_ev):
                if cancel_ev.is_set():
                    break
                loop.call_soon_threadsafe(queue.put_nowait, item)
        except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            loop.call_soon_threadsafe(queue.put_nowait, exc)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    worker = loop.run_in_executor(None, _produce)
    total_bytes = 0
    sr = KOKORO_SAMPLE_RATE
    provider = "kokoro_mlx"
    meta_sent = False
    finished = False
    try:
        while True:
            if cancel_ev.is_set() or ws.closed:
                break
            item = await queue.get()
            if item is None:
                break
            if isinstance(item, BaseException):
                raise item
            pcm_chunk, chunk_sr, chunk_provider = item
            sr = chunk_sr
            provider = chunk_provider
            if not meta_sent:
                meta_sent = True
                await send_json(_with_request_id({
                    "type": "meta",
                    "mime_type": "audio/pcm",
                    "sample_rate": sr,
                    "provider": provider,
                }, req_id))
            for i in range(0, len(pcm_chunk), 32768):
                if cancel_ev.is_set() or ws.closed:
                    return total_bytes, sr, provider
                part = pcm_chunk[i : i + 32768]
                await send_bytes(part)
                total_bytes += len(part)
        finished = True
        return total_bytes, sr, provider
    finally:
        if not finished:
            cancel_ev.set()
        with contextlib.suppress(asyncio.CancelledError):
            await worker


async def _synthesize_speak_buffer(
    *,
    custom_synth: Callable[..., bytes] | None,
    text: str,
    voice: str,
    fmt: str,
    cancel_ev: threading.Event,
    ws: web.WebSocketResponse,
) -> tuple[bytes, str, str, int]:
    if custom_synth is not None:
        audio = await asyncio.to_thread(custom_synth, text, voice=voice)
        return audio, "audio/mpeg", "custom", KOKORO_SAMPLE_RATE
    if kokoro_mlx_available():
        def _synth_mlx_encoded() -> tuple[bytes, str, str, int]:
            parts: list[bytes] = []
            rate = KOKORO_SAMPLE_RATE
            for chunk, chunk_sr, _prov in synthesize_pcm_stream(text, voice=voice, cancel_event=cancel_ev):
                if cancel_ev.is_set():
                    return b"", "audio/mpeg", "kokoro_mlx", rate
                parts.append(chunk)
                rate = chunk_sr
            pcm = b"".join(parts)
            if not pcm or cancel_ev.is_set():
                return b"", "audio/mpeg", "kokoro_mlx", rate
            if fmt == "wav":
                return pcm16_to_wav(pcm, rate), "audio/wav", "kokoro_mlx", rate
            return pcm16_to_mp3(pcm, rate), "audio/mpeg", "kokoro_mlx", rate

        try:
            return await asyncio.to_thread(_synth_mlx_encoded)
        except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            if cancel_ev.is_set() or ws.closed:
                return b"", "audio/mpeg", "kokoro_mlx", KOKORO_SAMPLE_RATE
            logger.warning("Kokoro MLX stream failed, falling back to macOS say: %s", exc)
    return await asyncio.to_thread(synthesize_audio, text, voice=voice, fmt=fmt)


def _make_speak_stream_handler(
    *,
    require_auth: Callable[[web.Request], Any],
    custom_synth: Callable[..., bytes] | None,
) -> Callable[[web.Request], Any]:
    async def speak_stream_ws(request: web.Request) -> web.StreamResponse:
        await require_auth(request)
        ws = web.WebSocketResponse(max_msg_size=4 * 1024 * 1024)
        await ws.prepare(request)
        send_lock = asyncio.Lock()
        registry = ensure_voice_bridge_registry(request.app)
        voice_hub = request.app.get(VOICE_SESSION_HUB_KEY)
        session_id = str(request.query.get("session_id") or "default").strip() or "default"
        bridge_session = registry.get_or_create(session_id)
        active_task: asyncio.Task[None] | None = None
        active_cancel: threading.Event | None = None
        active_request_id: str | None = None
        last_request_id: str | None = None

        async def _send_json_safe(data: dict[str, Any]) -> None:
            async with send_lock:
                if not ws.closed:
                    await ws.send_json(data)

        async def _send_bytes_safe(data: bytes) -> None:
            async with send_lock:
                if not ws.closed:
                    await ws.send_bytes(data)

        async def _cancel_active(reason: str = "barge_in") -> dict[str, Any]:
            nonlocal active_task, active_cancel, active_request_id
            if active_cancel is not None:
                active_cancel.set()
            task = active_task
            active_task = None
            active_cancel = None
            active_request_id = None
            if voice_hub is not None:
                voice_hub.barge_in()
            info = await bridge_session.cancel_active(reason)
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                info["tts_cancelled"] = True
                info["cancelled"] = True
            return info

        async def _run_speak(
            text: str, voice: str, fmt: str, cancel_ev: threading.Event, req_id: str | None = None,
        ) -> None:
            current_task = asyncio.current_task()
            try:
                if custom_synth is None and fmt == "pcm" and kokoro_mlx_available():
                    try:
                        total, sr, provider = await _stream_kokoro_pcm_frames(
                            ws=ws, send_json=_send_json_safe, send_bytes=_send_bytes_safe,
                            text=text, voice=voice, cancel_ev=cancel_ev, req_id=req_id,
                        )
                        if not cancel_ev.is_set() and not ws.closed:
                            await _send_json_safe(_with_request_id({
                                "type": "done", "bytes": total, "mime_type": "audio/pcm",
                                "sample_rate": sr, "provider": provider,
                            }, req_id))
                        return
                    except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                        if cancel_ev.is_set() or ws.closed:
                            return
                        logger.warning("Kokoro MLX PCM stream failed, falling back: %s", exc)

                audio, mime_type, provider, sr = await _synthesize_speak_buffer(
                    custom_synth=custom_synth, text=text, voice=voice, fmt=fmt,
                    cancel_ev=cancel_ev, ws=ws,
                )
                if cancel_ev.is_set() or ws.closed:
                    return
                await _send_json_safe(_with_request_id({
                    "type": "meta", "mime_type": mime_type, "sample_rate": sr, "provider": provider,
                }, req_id))
                for i in range(0, len(audio), 32768):
                    if cancel_ev.is_set() or ws.closed:
                        return
                    await _send_bytes_safe(audio[i : i + 32768])
                if not cancel_ev.is_set() and not ws.closed:
                    await _send_json_safe(_with_request_id({
                        "type": "done", "bytes": len(audio), "mime_type": mime_type,
                        "sample_rate": sr, "provider": provider,
                    }, req_id))
            except asyncio.CancelledError:
                cancel_ev.set()
                raise
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                logger.exception("Local TTS stream failed")
                if not cancel_ev.is_set() and not ws.closed:
                    await _send_json_safe(_with_request_id({"type": "error", "detail": f"Local TTS failed: {exc}"}, req_id))
            finally:
                if current_task is not None:
                    bridge_session.clear_tts(current_task, cancel_ev)

        async def _run_utterance(
            text: str, voice: str, fmt: str, req_id: str | None, in_active_dialog: bool,
        ) -> None:
            current_task = asyncio.current_task()
            responder = resolve_voice_bridge_responder(request.app, session_id)
            if not callable(responder):
                await _send_json_safe(_with_request_id({
                    "type": "error", "detail": "Voice bridge responder is not configured.",
                }, req_id))
                return

            async def _on_delta(piece: str) -> None:
                if not ws.closed:
                    await _send_json_safe(_with_request_id({"type": "llm_delta", "delta": piece}, req_id))

            async def _tts_bridge(reply_text: str, tts_cancel_ev: threading.Event) -> None:
                await _run_speak(reply_text, voice, fmt, tts_cancel_ev, req_id)

            try:
                result = await bridge_session.bridge.handle_utterance_async(
                    text, in_active_dialog=in_active_dialog, responder=responder,
                    tts_fn=_tts_bridge, on_llm_delta=_on_delta,
                )
                if not ws.closed:
                    await _send_json_safe(_with_request_id({
                        "type": "turn", "action": result.get("action"),
                        "reply": result.get("reply", ""), "cancelled": bool(result.get("cancelled", False)),
                    }, req_id))
            finally:
                if current_task is not None:
                    bridge_session.clear_utterance(current_task)

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    payload = json.loads(msg.data)
                except ValueError:
                    await _send_json_safe({"type": "error", "detail": "Invalid JSON payload."})
                    continue
                msg_type = str(payload.get("type") or "").strip().lower()
                req_id = str(payload.get("request_id") or "").strip() or None
                if msg_type in ("cancel", "stop", "barge_in"):
                    # Fall back to the most recent request id so an idle barge_in
                    # after the active request finished is still tagged, and a
                    # client can drop it as stale instead of ending the next sentence.
                    cancelled_req_id = req_id or active_request_id or last_request_id
                    cancel_info = await _cancel_active(msg_type)
                    cancel_frame: dict[str, Any] = {"type": "cancelled"}
                    if cancelled_req_id:
                        cancel_frame["request_id"] = cancelled_req_id
                        cancel_frame["llm_cancelled"] = bool(cancel_info["llm_cancelled"])
                        cancel_frame["tts_cancelled"] = bool(cancel_info["tts_cancelled"])
                    await _send_json_safe(cancel_frame)
                    continue
                text = str(payload.get("text") or "").strip()
                voice = str(payload.get("voice") or "").strip()
                fmt = str(payload.get("format") or "mp3").strip().lower()
                if fmt not in ("pcm", "wav", "mp3"):
                    fmt = "mp3"
                if not text:
                    await _send_json_safe(_with_request_id({"type": "error", "detail": "text is required."}, req_id))
                    continue
                if msg_type == "utterance":
                    await _cancel_active("new_utterance")
                    active_request_id = req_id
                    if req_id:
                        last_request_id = req_id
                    in_dialog = bool(payload.get("in_active_dialog", True))
                    active_task = asyncio.create_task(_run_utterance(text, voice, fmt, req_id, in_dialog))
                    bridge_session.register_utterance(active_task)
                    continue
                await _cancel_active("new_speak")
                active_cancel = threading.Event()
                active_request_id = req_id
                if req_id:
                    last_request_id = req_id
                active_task = asyncio.create_task(_run_speak(text, voice, fmt, active_cancel, req_id))
                bridge_session.register_tts(active_task, active_cancel, text)
        finally:
            await _cancel_active("ws_close")
        return ws

    return speak_stream_ws

def _make_transcribe_stream_handler(
    *,
    require_auth: Callable[[web.Request], Any],
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None,
) -> Callable[[web.Request], Any]:
    async def transcribe_stream_ws(request: web.Request) -> web.StreamResponse:
        await require_auth(request)
        from ...routes_perception_controls import capture_enabled

        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        max_stream_bytes = 16 * 1024 * 1024
        ws = web.WebSocketResponse(max_msg_size=max_stream_bytes)
        await ws.prepare(request)
        registry = ensure_voice_bridge_registry(request.app)
        session_id = str(request.query.get("session_id") or "default").strip() or "default"
        bridge_session = registry.get_or_create(session_id)
        buf = bytearray()
        cancelled = False
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                if len(buf) + len(msg.data) > max_stream_bytes:
                    await ws.send_json({"type": "error", "detail": "Audio stream exceeds 16 MB limit."})
                    await ws.close()
                    return ws
                buf.extend(msg.data)
            elif msg.type == WSMsgType.TEXT:
                try:
                    payload = json.loads(msg.data)
                except ValueError:
                    logger.debug("Ignoring invalid JSON frame on transcribe-stream")
                    continue
                msg_type = str(payload.get("type") or "").strip().lower()
                if msg_type in ("cancel", "barge_in"):
                    buf.clear()
                    cancelled = True
                    await bridge_session.cancel_active(msg_type)
                    await ws.send_json({"type": "cancelled"})
                    break
                if msg_type in ("end", "commit", "stop"):
                    break
        if cancelled:
            if not ws.closed:
                await ws.close()
            return ws
        if ws.closed:
            return ws
        if not buf:
            await ws.send_json({"type": "transcript", "text": "", "final": True, "provider": active_stt_provider()})
            await ws.close()
            return ws
        if transcribe_clip_fn is None:
            await ws.send_json({"type": "error", "detail": "Local transcription is unavailable."})
            await ws.close()
            return ws
        try:
            res = await asyncio.to_thread(transcribe_clip_fn, bytes(buf), require_speaker_gate=False)
            text = (
                str((res or {}).get("transcript") or (res or {}).get("text") or "").strip()
                if isinstance(res, dict)
                else str(res or "").strip()
            )
            provider = (
                str((res or {}).get("provider") or active_stt_provider())
                if isinstance(res, dict)
                else active_stt_provider()
            )
            barge_in = await bridge_session.maybe_barge_in_from_transcript(text)
            frame: dict[str, Any] = {"type": "transcript", "text": text, "final": True, "provider": provider}
            if barge_in:
                frame["barge_in"] = True
            await ws.send_json(frame)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            logger.exception("Local transcription stream failed")
            await ws.send_json({"type": "error", "detail": f"Local transcription failed: {exc}"})
        await ws.close()
        return ws

    return transcribe_stream_ws


def _register_audio_stream_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    custom_synth: Callable[..., bytes] | None = None,
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None,
) -> None:
    ensure_voice_bridge_registry(app)
    app.router.add_get(
        "/api/audio/speak-stream",
        _make_speak_stream_handler(require_auth=require_auth, custom_synth=custom_synth),
    )
    app.router.add_get(
        "/api/audio/transcribe-stream",
        _make_transcribe_stream_handler(require_auth=require_auth, transcribe_clip_fn=transcribe_clip_fn),
    )

"""Jaeger-backed local-model management and local audio streaming routes for the phone bridge."""

from __future__ import annotations

import asyncio
import importlib.util
import shutil
from pathlib import Path
import json
import logging
import time
import uuid
from typing import Any, Callable

from aiohttp import WSMsgType, web

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object
from ...routes_chat_audio import _synthesize_mp3_local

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
    synth = synthesize_fn or _synthesize_mp3_local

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

    _register_audio_stream_routes(app, require_auth=require_auth, synth=synth, transcribe_clip_fn=transcribe_clip_fn)


def _register_audio_stream_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    synth: Callable[..., bytes],
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None,
) -> None:
    async def speak_stream_ws(request: web.Request) -> web.StreamResponse:
        await require_auth(request)
        ws = web.WebSocketResponse(max_msg_size=4 * 1024 * 1024)
        await ws.prepare(request)
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                payload = json.loads(msg.data)
            except ValueError:
                await ws.send_json({"type": "error", "detail": "Invalid JSON payload."})
                continue
            msg_type = str(payload.get("type") or "").strip().lower()
            if msg_type in ("cancel", "stop", "barge_in"):
                await ws.send_json({"type": "cancelled"})
                continue
            text = str(payload.get("text") or "").strip()
            voice = str(payload.get("voice") or "").strip()
            if not text:
                await ws.send_json({"type": "error", "detail": "text is required."})
                continue
            try:
                audio = await asyncio.to_thread(synth, text, voice=voice)
            except Exception as exc:
                logger.exception("Local TTS stream failed")
                if not ws.closed:
                    await ws.send_json({"type": "error", "detail": f"Local TTS failed: {exc}"})
                continue
            chunk_size = 32768
            for i in range(0, len(audio), chunk_size):
                if ws.closed:
                    break
                await ws.send_bytes(audio[i : i + chunk_size])
            if not ws.closed:
                await ws.send_json({"type": "done", "bytes": len(audio), "mime_type": "audio/mpeg", "provider": "macos_say"})
        return ws

    async def transcribe_stream_ws(request: web.Request) -> web.StreamResponse:
        await require_auth(request)
        from ...routes_perception_controls import capture_enabled

        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        max_stream_bytes = 16 * 1024 * 1024
        ws = web.WebSocketResponse(max_msg_size=max_stream_bytes)
        await ws.prepare(request)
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
            await ws.send_json({"type": "transcript", "text": "", "final": True, "provider": "local_whisper"})
            await ws.close()
            return ws
        if transcribe_clip_fn is None:
            await ws.send_json({"type": "error", "detail": "Local Whisper transcription is unavailable."})
            await ws.close()
            return ws
        try:
            res = await asyncio.to_thread(transcribe_clip_fn, bytes(buf), require_speaker_gate=False)
            text = (
                str((res or {}).get("transcript") or (res or {}).get("text") or "").strip()
                if isinstance(res, dict)
                else str(res or "").strip()
            )
            await ws.send_json({"type": "transcript", "text": text, "final": True, "provider": "local_whisper"})
        except Exception as exc:
            logger.exception("Local transcription stream failed")
            await ws.send_json({"type": "error", "detail": f"Local transcription failed: {exc}"})
        await ws.close()
        return ws

    app.router.add_get("/api/audio/speak-stream", speak_stream_ws)
    app.router.add_get("/api/audio/transcribe-stream", transcribe_stream_ws)

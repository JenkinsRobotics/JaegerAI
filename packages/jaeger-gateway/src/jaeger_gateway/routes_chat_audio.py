"""Local on-device /api/audio/* routes powering Chat composer dictation, wake-stream, and shared voice."""

from __future__ import annotations

import asyncio
import base64
import logging
import subprocess
from collections.abc import Callable
from typing import Any

from aiohttp import WSMsgType, web
from jaeger_realtime.presence import SelfSpeechFilter, is_hallucination

from .auth import GatewayAuthPolicy
from .compat.hermes.phone_ws_rpc_dispatch import PHONE_REQUIRE_AUTH_KEY
from .routes_avatar_loop import register_avatar_loop_routes
from .routes_helpers import ACTOR_KEY, SCOPES_KEY, is_authenticated_owner_session, optional_json_body
from .routes_perception_controls import capture_enabled
from .routes_voice_session import register_voice_session_routes
from .voice_bridge import ensure_voice_bridge_registry
from .voice_session_hub import ensure_voice_session_hub
from .wake_service import ensure_wake_service

logger = logging.getLogger(__name__)

_MAX_TRANSCRIBE_BYTES = 16 * 1024 * 1024
_DEFAULT_TTS_SAMPLE_RATE = 24000


def _decode_data_url(data_url: str) -> bytes:
    raw = str(data_url or "").strip()
    if "," in raw and raw.startswith("data:"):
        raw = raw.split(",", 1)[1]
    return base64.b64decode(raw)


def synthesize_macos_say_mp3(text: str, *, voice: str = "") -> bytes:
    """Compatibility helper delegating to local_voice_mlx.synthesize_macos_say_mp3."""
    from .local_voice_mlx import synthesize_macos_say_mp3 as _say_mp3

    return _say_mp3(text, voice=voice)


def register_chat_audio_routes(
    app: web.Application,
    *,
    policy: GatewayAuthPolicy,
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None = None,
    synthesize_fn: Callable[..., bytes] | None = None,
    global_bus: Any = None,
    initiative_engine: Any = None,
) -> None:
    """Register /api/audio/* and /v1/voice/session/* routes on the Gateway app."""
    bridge_registry = ensure_voice_bridge_registry(app)
    voice_hub = ensure_voice_session_hub(app)
    wake_service = ensure_wake_service(app, hub=voice_hub)
    self_speech_filter = SelfSpeechFilter()
    register_voice_session_routes(app, policy=policy)
    register_avatar_loop_routes(
        app,
        policy=policy,
        global_bus=global_bus,
        initiative_engine=initiative_engine,
    )

    async def _auth(request: web.Request) -> web.Response | None:
        if is_authenticated_owner_session(request):
            return None
        dec = policy.verify_http(request.headers, remote_addr=request.remote or "")
        if dec.allowed:
            request[ACTOR_KEY] = dec.actor
            request[SCOPES_KEY] = dec.scopes
            return None
        phone_auth = request.app.get(PHONE_REQUIRE_AUTH_KEY)
        if callable(phone_auth):
            try:
                dev_id = await phone_auth(request)
                request[ACTOR_KEY] = f"owner:phone:{dev_id}"
                request[SCOPES_KEY] = frozenset({"chat", "audio"})
                return None
            except web.HTTPException:
                logger.debug("Phone bearer auth fallback rejected for %s", request.path, exc_info=True)
        return web.json_response({"ok": False, "error": dec.reason}, status=401)

    async def voice_config(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        dec = voice_hub.duplex_decision()
        reg_status = voice_hub.registry.status()
        stt_engines = [e["name"] for e in reg_status.get("stt", []) if e.get("available")]
        tts_engines = [e["name"] for e in reg_status.get("tts", []) if e.get("available")]
        tts_provider = "custom" if synthesize_fn is not None else (tts_engines[0] if tts_engines else "unavailable")
        stt_provider = stt_engines[0] if stt_engines else ("local_whisper" if transcribe_clip_fn is not None else "unavailable")
        return web.json_response({
            "ok": True,
            "mode": dec.mode,
            "voice_chat_mode": dec.mode,
            "full_duplex": dec.mode == "full_duplex",
            "duplex_reason": dec.reason,
            "duplex_certified": dec.certified,
            "gpt_live_available": False,
            "speak_stream_ws": "/api/audio/speak-stream",
            "transcribe_stream_ws": "/api/audio/transcribe-stream",
            "wake_stream_ws": "/api/audio/wake-stream",
            "voice_session_open": "/v1/voice/session/open",
            "stt": {"enabled": bool(stt_engines or transcribe_clip_fn is not None), "provider": stt_provider},
            "tts": {"enabled": bool(tts_engines or synthesize_fn is not None), "provider": tts_provider, "sample_rate": _DEFAULT_TTS_SAMPLE_RATE},
            "wake": wake_service.status(),
            "voice_session": voice_hub.snapshot(),
            "voice_bridge": bridge_registry.snapshot(),
        })

    async def wake_status(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        return web.json_response(wake_service.status())

    async def wake_stream_ws(request: web.Request) -> web.StreamResponse:
        if (err := await _auth(request)) is not None:
            return err
        ws = web.WebSocketResponse(max_msg_size=2 * 1024 * 1024)
        await ws.prepare(request)
        sample_rate = int(request.query.get("sample_rate") or 16000)
        await ws.send_json({"type": "ready", **wake_service.status()})
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY and msg.data:
                    hit = await asyncio.to_thread(wake_service.process_pcm16, bytes(msg.data), sample_rate=sample_rate)
                    if hit is not None and not ws.closed:
                        await ws.send_json({"type": "wake_detected", **hit})
                elif msg.type == WSMsgType.TEXT:
                    raw = (msg.data or "").strip().lower()
                    if raw == "reset":
                        wake_service.reset()
                        if not ws.closed:
                            await ws.send_json({"type": "reset_ok"})
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
        finally:
            if not ws.closed:
                await ws.close()
        return ws

    async def transcribe(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        ctype = (request.content_type or "").lower()
        if "json" in ctype:
            body = await optional_json_body(request)
            data_url = str(body.get("data_url") or body.get("audio") or "")
            if not data_url:
                return web.json_response({"ok": False, "error": "Missing data_url audio payload."}, status=400)
            try:
                raw_audio = _decode_data_url(data_url)
            except (ValueError, TypeError) as exc:
                logger.debug("chat audio data URL decode failed", exc_info=True)
                return web.json_response({"ok": False, "error": f"Invalid base64 audio: {exc}"}, status=400)
        else:
            raw_audio = await request.read()
        if not raw_audio:
            return web.json_response({"ok": False, "error": "Empty audio payload."}, status=400)
        if len(raw_audio) > _MAX_TRANSCRIBE_BYTES:
            return web.json_response({"ok": False, "error": "Audio clip too large (max 16 MB)."}, status=413)
        try:
            if transcribe_clip_fn is not None:
                res = await asyncio.to_thread(transcribe_clip_fn, raw_audio, require_speaker_gate=False)
            else:
                res = await asyncio.to_thread(voice_hub.transcribe_audio, raw_audio)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("chat audio transcription failed", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=422)
        text = str((res or {}).get("transcript") or (res or {}).get("text") or "").strip()
        provider = str((res or {}).get("provider") or "whisper")
        if text and is_hallucination(text):
            return web.json_response({"ok": True, "provider": provider, "transcript": "", "text": "", "filtered": "hallucination"})
        if text and self_speech_filter.check(text).is_echo:
            return web.json_response({"ok": True, "provider": provider, "transcript": "", "text": "", "filtered": "echo"})
        session_id = str(request.query.get("session_id") or "default").strip() or "default"
        barge_in = await bridge_registry.get_or_create(session_id).maybe_barge_in_from_transcript(text)
        if barge_in:
            voice_hub.barge_in()
        teammate_id, _cleaned = voice_hub.apply_spoken_directive(text)
        payload: dict[str, Any] = {"ok": True, "provider": provider, "transcript": text, "text": text}
        if barge_in:
            payload["barge_in"] = True
        if teammate_id:
            payload["teammate_id"] = teammate_id
        return web.json_response(payload)

    async def speak(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        body = await optional_json_body(request)
        text = str(body.get("text") or "").strip()
        if not text:
            return web.json_response({"ok": False, "error": "Missing text to speak."}, status=400)
        self_speech_filter.record_assistant_reply(text)
        voice = str(body.get("voice") or "").strip()
        fmt = str(body.get("format") or "mp3").strip().lower()
        try:
            if synthesize_fn is not None:
                audio_bytes = await asyncio.to_thread(synthesize_fn, text, voice=voice)
                mime_type, provider, sample_rate = "audio/mpeg", "custom", _DEFAULT_TTS_SAMPLE_RATE
            else:
                audio_bytes, mime_type, provider, sample_rate = await asyncio.to_thread(
                    voice_hub.synthesize_speech, text, voice=voice, fmt=fmt,
                )
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            logger.warning("chat audio speech synthesis failed", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=500)
        session_id = str(body.get("session_id") or request.query.get("session_id") or "default").strip() or "default"
        bridge_registry.get_or_create(session_id).record_assistant_speech(text)
        b64 = base64.b64encode(audio_bytes).decode("ascii")
        resp: dict[str, Any] = {
            "ok": True,
            "provider": provider,
            "mime_type": mime_type,
            "sample_rate": sample_rate,
            "data_url": f"data:{mime_type};base64,{b64}",
            "audio": b64,
        }
        if mime_type == "audio/pcm":
            resp["pcm"] = b64
            resp["rate"] = sample_rate
        return web.json_response(resp)

    async def lease_ack(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        body = await optional_json_body(request)
        return web.json_response({
            "ok": True,
            "active": bool(body.get("active", True)),
            "lease": str(body.get("lease") or ""),
        })

    app.router.add_get("/api/audio/voice-config", voice_config)
    app.router.add_get("/api/audio/voice-live/status", voice_config)
    app.router.add_get("/api/audio/wake/status", wake_status)
    app.router.add_get("/api/audio/wake-stream", wake_stream_ws)
    app.router.add_post("/api/audio/transcribe", transcribe)
    app.router.add_post("/api/audio/speak", speak)
    app.router.add_post("/api/audio/stt-lease", lease_ack)
    app.router.add_post("/api/audio/tts-lease", lease_ack)


__all__ = ["register_chat_audio_routes", "synthesize_macos_say_mp3"]

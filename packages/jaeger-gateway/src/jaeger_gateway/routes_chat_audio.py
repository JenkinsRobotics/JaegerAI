"""Local on-device /api/audio/* routes powering Chat composer dictation and full-duplex voice mode."""

from __future__ import annotations

import asyncio
import base64
import logging
import subprocess
from collections.abc import Callable
from typing import Any

from aiohttp import web

from .auth import GatewayAuthPolicy
from .compat.hermes.phone_ws_rpc_dispatch import PHONE_REQUIRE_AUTH_KEY
from .local_voice_mlx import (
    KOKORO_SAMPLE_RATE,
    active_stt_provider,
    active_tts_provider,
    synthesize_audio,
    synthesize_macos_say_mp3,
    synthesize_mp3_default,
)
from .routes_helpers import ACTOR_KEY, SCOPES_KEY, optional_json_body
from .routes_perception_controls import capture_enabled
from .voice_bridge import ensure_voice_bridge_registry

logger = logging.getLogger(__name__)

_MAX_TRANSCRIBE_BYTES = 16 * 1024 * 1024


def _decode_data_url(data_url: str) -> bytes:
    raw = str(data_url or "").strip()
    if "," in raw and raw.startswith("data:"):
        raw = raw.split(",", 1)[1]
    return base64.b64decode(raw)


def _synthesize_mp3_local(text: str, *, voice: str = "") -> bytes:
    """Synthesize speech locally using Kokoro MLX (preferred) with macOS say fallback."""
    return synthesize_mp3_default(text, voice=voice)


def register_chat_audio_routes(
    app: web.Application,
    *,
    policy: GatewayAuthPolicy,
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None = None,
    synthesize_fn: Callable[..., bytes] | None = None,
) -> None:
    """Register /api/audio/{voice-config,transcribe,speak,stt-lease,tts-lease} on the Gateway app."""
    bridge_registry = ensure_voice_bridge_registry(app)

    async def _auth(request: web.Request) -> web.Response | None:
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
        tts_provider = "custom" if synthesize_fn is not None else active_tts_provider()
        stt_provider = active_stt_provider()
        return web.json_response({
            "ok": True,
            "mode": "full_duplex",
            "voice_chat_mode": "full_duplex",
            "full_duplex": True,
            "gpt_live_available": False,
            "speak_stream_ws": "/api/audio/speak-stream",
            "transcribe_stream_ws": "/api/audio/transcribe-stream",
            "stt": {"enabled": transcribe_clip_fn is not None, "provider": stt_provider},
            "tts": {"enabled": True, "provider": tts_provider, "sample_rate": KOKORO_SAMPLE_RATE},
            "voice_bridge": bridge_registry.snapshot(),
        })

    async def transcribe(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        if transcribe_clip_fn is None:
            return web.json_response({"ok": False, "error": "Local transcription unavailable."}, status=501)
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
            return web.json_response({"ok": False, "error": "Audio payload exceeds 16 MB limit."}, status=413)
        try:
            res = await asyncio.to_thread(transcribe_clip_fn, raw_audio, require_speaker_gate=False)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("chat audio transcription failed", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=422)
        text = str((res or {}).get("transcript") or "").strip()
        provider = str((res or {}).get("provider") or active_stt_provider())
        session_id = str(request.query.get("session_id") or "default").strip() or "default"
        barge_in = await bridge_registry.get_or_create(session_id).maybe_barge_in_from_transcript(text)
        payload: dict[str, Any] = {"ok": True, "provider": provider, "transcript": text, "text": text}
        if barge_in:
            payload["barge_in"] = True
        return web.json_response(payload)

    async def speak(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        body = await optional_json_body(request)
        text = str(body.get("text") or "").strip()
        if not text:
            return web.json_response({"ok": False, "error": "Missing text to speak."}, status=400)
        voice = str(body.get("voice") or "").strip()
        fmt = str(body.get("format") or "mp3").strip().lower()
        try:
            if synthesize_fn is not None:
                audio_bytes = await asyncio.to_thread(synthesize_fn, text, voice=voice)
                mime_type, provider, sample_rate = "audio/mpeg", "custom", KOKORO_SAMPLE_RATE
            else:
                audio_bytes, mime_type, provider, sample_rate = await asyncio.to_thread(
                    synthesize_audio, text, voice=voice, fmt=fmt,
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
    app.router.add_post("/api/audio/transcribe", transcribe)
    app.router.add_post("/api/audio/speak", speak)
    app.router.add_post("/api/audio/stt-lease", lease_ack)
    app.router.add_post("/api/audio/tts-lease", lease_ack)


__all__ = ["register_chat_audio_routes", "synthesize_macos_say_mp3"]

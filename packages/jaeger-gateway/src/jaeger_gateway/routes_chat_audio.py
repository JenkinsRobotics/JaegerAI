"""Local on-device `/api/audio/*` routes powering Chat composer dictation and voice conversation mode."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import asyncio
import base64
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .auth import GatewayAuthPolicy
from .compat.hermes.phone_ws_rpc_dispatch import PHONE_REQUIRE_AUTH_KEY
from .routes_helpers import ACTOR_KEY, SCOPES_KEY, optional_json_body
from .routes_perception_controls import capture_enabled


_MAX_TRANSCRIBE_BYTES = 16 * 1024 * 1024


def _decode_data_url(data_url: str) -> bytes:
    raw = str(data_url or "").strip()
    if "," in raw and raw.startswith("data:"):
        raw = raw.split(",", 1)[1]
    return base64.b64decode(raw)


def _synthesize_mp3_local(text: str, *, voice: str = "") -> bytes:
    """Synthesize speech 100% locally via macOS `say` + `ffmpeg` into MP3 bytes."""
    clean = str(text or "").strip()
    if not clean:
        return b""
    say_bin = shutil.which("say")
    ffmpeg_bin = shutil.which("ffmpeg")
    if not say_bin or not ffmpeg_bin:
        raise RuntimeError("Local speech synthesis requires macOS `say` and `ffmpeg`.")
    chosen_voice = (voice or os.environ.get("JAEGER_VOICE_TTS_VOICE") or "Tom").strip()
    if not chosen_voice or chosen_voice.startswith("-") or any(c in chosen_voice for c in "\r\n\x00"):
        raise ValueError("Invalid speech synthesis voice.")
    with tempfile.TemporaryDirectory(prefix="jaeger-chat-tts-") as folder:
        aiff = Path(folder) / "out.aiff"
        mp3 = Path(folder) / "out.mp3"
        subprocess.run(
            [say_bin, "-v", chosen_voice, "-o", str(aiff), "-f", "-"],
            input=clean.encode("utf-8"),
            capture_output=True, check=True, timeout=45,
        )
        subprocess.run(
            [ffmpeg_bin, "-nostdin", "-v", "error", "-y", "-i", str(aiff), "-codec:a", "libmp3lame", "-q:a", "4", str(mp3)],
            capture_output=True, check=True, timeout=45,
        )
        return mp3.read_bytes()


def register_chat_audio_routes(
    app: web.Application,
    *,
    policy: GatewayAuthPolicy,
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None = None,
    synthesize_fn: Callable[..., bytes] | None = None,
) -> None:
    """Register `/api/audio/{voice-config,transcribe,speak,stt-lease,tts-lease}` on the Gateway app."""
    synth = synthesize_fn or _synthesize_mp3_local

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
        return web.json_response({
            "ok": True,
            "mode": "chained",
            "voice_chat_mode": "chained",
            "gpt_live_available": False,
            "stt": {"enabled": transcribe_clip_fn is not None, "provider": "local_whisper"},
            "tts": {"enabled": True, "provider": "macos_say"},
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
            except Exception as exc:  # noqa: BLE001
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
        except Exception as exc:  # noqa: BLE001
            logger.warning("chat audio transcription failed", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=422)
        text = str((res or {}).get("transcript") or "").strip()
        return web.json_response({"ok": True, "provider": "local_whisper", "transcript": text, "text": text})

    async def speak(request: web.Request) -> web.Response:
        if (err := await _auth(request)) is not None:
            return err
        body = await optional_json_body(request)
        text = str(body.get("text") or "").strip()
        if not text:
            return web.json_response({"ok": False, "error": "Missing text to speak."}, status=400)
        voice = str(body.get("voice") or "").strip()
        try:
            mp3_bytes = await asyncio.to_thread(synth, text, voice=voice)
        except Exception as exc:  # noqa: BLE001
            logger.warning("chat audio speech synthesis failed", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=500)
        b64 = base64.b64encode(mp3_bytes).decode("ascii")
        return web.json_response({
            "ok": True,
            "provider": "macos_say",
            "mime_type": "audio/mpeg",
            "data_url": f"data:audio/mpeg;base64,{b64}",
            "audio": b64,
        })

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


__all__ = ["register_chat_audio_routes"]

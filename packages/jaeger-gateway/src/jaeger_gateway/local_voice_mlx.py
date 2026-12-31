"""In-process Apple Silicon MLX voice helpers (Kokoro TTS + Whisper STT) with graceful fallback."""

from __future__ import annotations

import importlib.util
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

KOKORO_SAMPLE_RATE = 24000
DEFAULT_WHISPER_STT_MODEL = "openai/whisper-base.en"
_KOKORO_VOICE_ID_RE = re.compile(r"^[a-z]{2}_[a-z0-9_]+$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n{2,}")

_kokoro_lock = threading.Lock()
_kokoro_engine: Any = None
_kokoro_failed = False

_whisper_mlx_lock = threading.Lock()
_whisper_mlx_model: Any = None
_whisper_mlx_model_id: str = ""
_whisper_mlx_failed = False


def _hf_model_cached(repo_id: str) -> bool:
    cache_dir = Path(os.environ.get("HF_HUB_CACHE") or (Path.home() / ".cache" / "huggingface" / "hub")).expanduser()
    snap_dir = cache_dir / f"models--{repo_id.replace('/', '--')}" / "snapshots"
    return snap_dir.is_dir() and any(snap_dir.iterdir())


def kokoro_mlx_available() -> bool:
    """Return True when Kokoro MLX can be used without blocking on model load."""
    pref = os.environ.get("JAEGER_TTS_ENGINE", "auto").strip().lower()
    if pref in ("macos_say", "say", "off", "disabled"):
        return False
    if _kokoro_failed:
        return False
    return (
        importlib.util.find_spec("jaeger_kokoro_tts") is not None
        and importlib.util.find_spec("mlx_audio") is not None
    )


def active_tts_provider() -> str:
    """Return the active default TTS provider identifier."""
    return "kokoro_mlx" if kokoro_mlx_available() else "macos_say"


def _local_whisper_mlx_dir(model_id: str) -> Path | None:
    direct = Path(model_id).expanduser()
    if direct.is_dir() and (direct / "config.json").is_file():
        return direct
    local_converted = Path.home() / ".jaeger" / "models" / "mlx" / model_id.split("/")[-1]
    if local_converted.is_dir() and (local_converted / "config.json").is_file():
        return local_converted
    return None


def whisper_mlx_available() -> bool:
    """Return True when in-process Whisper MLX STT is installed and locally cached."""
    pref = os.environ.get("JAEGER_STT_ENGINE", "auto").strip().lower()
    if pref in ("whisper_cli", "off", "disabled"):
        return False
    if _whisper_mlx_failed:
        return False
    if importlib.util.find_spec("mlx_audio") is None:
        return False
    model_id = os.environ.get("JAEGER_MLX_STT_MODEL", DEFAULT_WHISPER_STT_MODEL).strip() or DEFAULT_WHISPER_STT_MODEL
    # Only a locally converted MLX directory counts. Do not treat an HF repo id
    # as available, because that can fetch an unlicensed conversion.
    return _local_whisper_mlx_dir(model_id) is not None


def active_stt_provider() -> str:
    """Return the active default STT provider identifier."""
    return "mlx_whisper" if whisper_mlx_available() else "local_whisper"


def split_speech_sentences(text: str, *, max_chars: int = 240) -> list[str]:
    """Split text into natural sentence chunks for low-latency incremental TTS streaming."""
    clean = str(text or "").strip()
    if not clean:
        return []
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(clean) if p.strip()]
    if not parts:
        return [clean]
    merged: list[str] = []
    buf = ""
    for part in parts:
        if buf and len(buf) < 24 and len(buf) + 1 + len(part) <= max_chars:
            buf = f"{buf} {part}"
        elif buf:
            merged.append(buf)
            buf = part
        else:
            buf = part
    if buf:
        merged.append(buf)
    return merged


def _resolve_kokoro_voice(voice: str, default_voice: str) -> str:
    candidate = str(voice or "").strip()
    if candidate and _KOKORO_VOICE_ID_RE.match(candidate):
        return candidate
    env_voice = os.environ.get("JAEGER_KOKORO_VOICE", "").strip()
    if env_voice and _KOKORO_VOICE_ID_RE.match(env_voice):
        return env_voice
    return default_voice


def _get_kokoro_engine() -> Any:
    global _kokoro_engine, _kokoro_failed
    if _kokoro_engine is not None:
        return _kokoro_engine
    with _kokoro_lock:
        if _kokoro_engine is not None:
            return _kokoro_engine
        try:
            from jaeger_kokoro_tts.engine import KokoroTTS
            eng = KokoroTTS()
            eng._ensure_pipeline()
            _kokoro_engine = eng
            logger.info("Loaded KokoroTTS backend=%s sample_rate=%s", eng.compute, eng.sample_rate)
            return _kokoro_engine
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            _kokoro_failed = True
            logger.warning("Kokoro MLX TTS unavailable, will fall back to macOS say: %s", exc)
            raise RuntimeError(f"Kokoro MLX TTS unavailable: {exc}") from exc


def _build_visemes_frame(res: Any, pcm16: bytes, sample_rate: int, offset_ms: float) -> dict[str, Any]:
    """Build a visemes frame ahead of a PCM chunk from Kokoro pred_dur/marks or wLipSync fallback."""
    from jaeger_realtime.avatar_loop.tts_visemes import (
        visemes_from_pcm16_wlipsync,
        visemes_from_pred_dur,
    )

    phonemes = str(getattr(res, "phonemes", "") or "")
    pred_dur = getattr(res, "pred_dur", None)
    if phonemes and pred_dur is not None:
        durs = pred_dur.tolist() if hasattr(pred_dur, "tolist") else list(pred_dur)
        frames = visemes_from_pred_dur(phonemes, durs, start_offset_ms=offset_ms)
        source = "pred_dur"
    else:
        marks = getattr(res, "marks", None)
        if marks:
            frames_data = [
                {
                    "t_ms": round(offset_ms + float(a) * 1000.0, 2),
                    "viseme": "pp" if str(kind) == "p" else ("ff" if str(kind) == "f" else "aa"),
                    "weight": 0.95,
                }
                for a, _b, kind in marks
            ]
            return {
                "type": "visemes",
                "sample_rate": sample_rate,
                "provider": "kokoro_mlx",
                "source": "lip_marks",
                "visemes": frames_data,
            }
        frames = visemes_from_pcm16_wlipsync(pcm16, sample_rate, start_offset_ms=offset_ms)
        source = "wlipsync"
    return {
        "type": "visemes",
        "sample_rate": sample_rate,
        "provider": "kokoro_mlx",
        "source": source,
        "visemes": [{"t_ms": f.t_ms, "viseme": f.viseme, "weight": f.weight} for f in frames],
    }


def synthesize_pcm_stream(
    text: str,
    *,
    voice: str = "",
    cancel_event: threading.Event | None = None,
    include_visemes: bool = False,
    on_visemes: Callable[[dict[str, Any]], None] | None = None,
) -> Iterator[Any]:
    """Yield incremental 24 kHz mono PCM16 chunks from Kokoro MLX, stopping immediately on cancel.

    When include_visemes=True, emits a ``{"type": "visemes", ...}`` dict immediately before each
    ``(pcm16, sample_rate, "kokoro_mlx")`` tuple. When on_visemes is provided, calls it with the
    visemes frame before yielding each PCM tuple while keeping the yielded tuple shape backward-compatible.
    """
    import numpy as np

    sentences = split_speech_sentences(text)
    if not sentences:
        return
    eng = _get_kokoro_engine()
    chosen_voice = _resolve_kokoro_voice(voice, eng.voice)
    sr = int(getattr(eng, "sample_rate", KOKORO_SAMPLE_RATE) or KOKORO_SAMPLE_RATE)
    offset_ms = 0.0
    for sentence in sentences:
        if cancel_event is not None and cancel_event.is_set():
            return
        _kokoro_lock.acquire()
        try:
            for res in eng._pipeline(sentence, voice=chosen_voice, speed=1.0):
                if cancel_event is not None and cancel_event.is_set():
                    return
                audio = getattr(res, "audio", None)
                if audio is None:
                    continue
                arr = np.asarray(audio, dtype=np.float32).reshape(-1)
                if arr.size == 0:
                    continue
                pcm16 = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                if pcm16:
                    if include_visemes or on_visemes is not None:
                        vframe = _build_visemes_frame(res, pcm16, sr, offset_ms)
                        if on_visemes is not None:
                            on_visemes(vframe)
                        if include_visemes:
                            yield vframe
                    yield pcm16, sr, "kokoro_mlx"
                    offset_ms += (len(pcm16) / 2.0) / max(1, sr) * 1000.0
        finally:
            _kokoro_lock.release()


def pcm16_to_wav(pcm: bytes, sample_rate: int = KOKORO_SAMPLE_RATE) -> bytes:
    """Wrap raw mono 16-bit little-endian PCM bytes in a standard RIFF WAV header."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def pcm16_to_mp3(pcm: bytes, sample_rate: int = KOKORO_SAMPLE_RATE) -> bytes:
    """Encode raw mono 16-bit little-endian PCM bytes into MP3 via ffmpeg."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("MP3 encoding requires ffmpeg.")
    proc = subprocess.run(
        [
            ffmpeg_bin, "-nostdin", "-v", "error",
            "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
            "-codec:a", "libmp3lame", "-q:a", "4", "-f", "mp3", "pipe:1",
        ],
        input=pcm,
        capture_output=True,
        check=True,
        timeout=45,
    )
    return proc.stdout


def synthesize_macos_say_mp3(text: str, *, voice: str = "") -> bytes:
    """Graceful fallback: synthesize speech locally via macOS say + ffmpeg into MP3 bytes."""
    clean = str(text or "").strip()
    if not clean:
        return b""
    say_bin = shutil.which("say")
    ffmpeg_bin = shutil.which("ffmpeg")
    if not say_bin or not ffmpeg_bin:
        raise RuntimeError("Local speech synthesis requires macOS say and ffmpeg.")
    requested = str(voice or "").strip()
    kokoro_voice = bool(requested and _KOKORO_VOICE_ID_RE.match(requested))
    if kokoro_voice:
        requested = ""
    env_voice = os.environ.get("JAEGER_VOICE_TTS_VOICE", "").strip()
    if env_voice and _KOKORO_VOICE_ID_RE.match(env_voice):
        env_voice = ""
    if kokoro_voice:
        # Kokoro IDs are not macOS say voices; omit -v unless a macOS voice is configured.
        chosen_voice = env_voice
    else:
        chosen_voice = (requested or env_voice or "Tom").strip()
    if chosen_voice and (chosen_voice.startswith("-") or any(c in chosen_voice for c in "\r\n\x00")):
        raise ValueError("Invalid speech synthesis voice.")
    with tempfile.TemporaryDirectory(prefix="jaeger-chat-tts-") as folder:
        aiff = Path(folder) / "out.aiff"
        mp3 = Path(folder) / "out.mp3"
        subprocess.run(
            [say_bin, *(["-v", chosen_voice] if chosen_voice else []), "-o", str(aiff), "-f", "-"],
            input=clean.encode("utf-8"),
            capture_output=True, check=True, timeout=45,
        )
        subprocess.run(
            [ffmpeg_bin, "-nostdin", "-v", "error", "-y", "-i", str(aiff), "-codec:a", "libmp3lame", "-q:a", "4", str(mp3)],
            capture_output=True, check=True, timeout=45,
        )
        return mp3.read_bytes()


def synthesize_macos_say_pcm(text: str, *, voice: str = "", sample_rate: int = KOKORO_SAMPLE_RATE) -> bytes:
    """Graceful fallback: synthesize 24 kHz mono PCM16 via macOS say + ffmpeg."""
    mp3 = synthesize_macos_say_mp3(text, voice=voice)
    if not mp3:
        return b""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("PCM conversion requires ffmpeg.")
    proc = subprocess.run(
        [
            ffmpeg_bin, "-nostdin", "-v", "error", "-i", "pipe:0",
            "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "pipe:1",
        ],
        input=mp3,
        capture_output=True,
        check=True,
        timeout=45,
    )
    return proc.stdout


def synthesize_audio(
    text: str,
    *,
    voice: str = "",
    fmt: str = "mp3",
) -> tuple[bytes, str, str, int]:
    """Synthesize speech using Kokoro MLX (preferred) with automatic fallback to macOS say.

    Returns (audio_bytes, mime_type, provider, sample_rate).
    """
    clean = str(text or "").strip()
    norm_fmt = (fmt or "mp3").strip().lower()
    if norm_fmt not in ("mp3", "wav", "pcm"):
        norm_fmt = "mp3"
    if not clean:
        mime = {"mp3": "audio/mpeg", "wav": "audio/wav", "pcm": "audio/pcm"}[norm_fmt]
        return b"", mime, active_tts_provider(), KOKORO_SAMPLE_RATE

    if kokoro_mlx_available():
        try:
            chunks: list[bytes] = []
            sr = KOKORO_SAMPLE_RATE
            for pcm_chunk, chunk_sr, _provider in synthesize_pcm_stream(clean, voice=voice):
                chunks.append(pcm_chunk)
                sr = chunk_sr
            pcm = b"".join(chunks)
            if pcm:
                if norm_fmt == "pcm":
                    return pcm, "audio/pcm", "kokoro_mlx", sr
                if norm_fmt == "wav":
                    return pcm16_to_wav(pcm, sr), "audio/wav", "kokoro_mlx", sr
                return pcm16_to_mp3(pcm, sr), "audio/mpeg", "kokoro_mlx", sr
        except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            logger.warning("Kokoro MLX synthesis failed, falling back to macOS say: %s", exc)

    if norm_fmt == "pcm":
        return synthesize_macos_say_pcm(clean, voice=voice), "audio/pcm", "macos_say", KOKORO_SAMPLE_RATE
    if norm_fmt == "wav":
        pcm = synthesize_macos_say_pcm(clean, voice=voice)
        return pcm16_to_wav(pcm, KOKORO_SAMPLE_RATE), "audio/wav", "macos_say", KOKORO_SAMPLE_RATE
    return synthesize_macos_say_mp3(clean, voice=voice), "audio/mpeg", "macos_say", KOKORO_SAMPLE_RATE


def synthesize_mp3_default(text: str, *, voice: str = "") -> bytes:
    """Default MP3 synthesizer using Kokoro MLX with macOS say fallback."""
    audio, _mime, _provider, _sr = synthesize_audio(text, voice=voice, fmt="mp3")
    return audio


def _get_whisper_mlx_model() -> Any:
    global _whisper_mlx_model, _whisper_mlx_model_id, _whisper_mlx_failed
    model_id = os.environ.get("JAEGER_MLX_STT_MODEL", DEFAULT_WHISPER_STT_MODEL).strip() or DEFAULT_WHISPER_STT_MODEL
    local_dir = _local_whisper_mlx_dir(model_id)
    if local_dir is None:
        _whisper_mlx_failed = True
        raise RuntimeError(f"MLX Whisper STT unavailable: converted model not found for {model_id}")
    target = str(local_dir)
    if _whisper_mlx_model is not None and _whisper_mlx_model_id == target:
        return _whisper_mlx_model
    with _whisper_mlx_lock:
        if _whisper_mlx_model is not None and _whisper_mlx_model_id == target:
            return _whisper_mlx_model
        prev_offline = os.environ.get("HF_HUB_OFFLINE")
        if (local_dir is not None or _hf_model_cached(model_id)) and not prev_offline:
            os.environ["HF_HUB_OFFLINE"] = "1"
        try:
            from mlx_audio.stt.utils import load_model
            model = load_model(target)
            _whisper_mlx_model = model
            _whisper_mlx_model_id = target
            logger.info("Loaded MLX Whisper STT model=%s", target)
            return _whisper_mlx_model
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            _whisper_mlx_failed = True
            logger.warning("MLX Whisper STT unavailable, will fall back to whisper-cli: %s", exc)
            raise RuntimeError(f"MLX Whisper STT unavailable: {exc}") from exc
        finally:
            if prev_offline is None:
                os.environ.pop("HF_HUB_OFFLINE", None)


def transcribe_wav_mlx(wav_path: Path) -> str:
    """Transcribe a 16 kHz mono WAV file in-process via Apple Silicon MLX Whisper."""
    model = _get_whisper_mlx_model()
    with _whisper_mlx_lock:
        result = model.generate(str(wav_path))
    text = getattr(result, "text", None)
    if text is None:
        text = str(result or "")
    return str(text).strip()


__all__ = [
    "DEFAULT_WHISPER_STT_MODEL",
    "KOKORO_SAMPLE_RATE",
    "active_stt_provider",
    "active_tts_provider",
    "kokoro_mlx_available",
    "pcm16_to_mp3",
    "pcm16_to_wav",
    "split_speech_sentences",
    "synthesize_audio",
    "synthesize_macos_say_mp3",
    "synthesize_macos_say_pcm",
    "synthesize_mp3_default",
    "synthesize_pcm_stream",
    "transcribe_wav_mlx",
    "whisper_mlx_available",
]

"""Standalone synthesis, cache, audio, and SSML helpers for KokoroTTS."""

from __future__ import annotations

import logging as _logging
import os
import threading
import platform
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np

_LOGGER = _logging.getLogger("jaeger_kokoro_tts")


def log(component: str, message: str, *, level: str = "info") -> None:
    fn = getattr(
        _LOGGER,
        level if level in ("debug", "info", "warning", "error") else ("warning" if level == "warn" else "info"),
    )
    fn("[%s] %s", component, message)


KOKORO_VOICE = "af_heart"
KOKORO_LANG = "a"
KOKORO_SAMPLE_RATE = 24000

# ---------------------------------------------------------------------------
# HF Hub offline-first boot (0.8.1 field bug #1: "boot never blocks on
# network"). Kokoro's own loader (kokoro/model.py, kokoro/pipeline.py) calls
# huggingface_hub.hf_hub_download() with no local_files_only= — EVERY call
# does an unauthenticated HEAD request against the Hub to check for a newer
# revision before trusting the local cache, even when every required file
# is already on disk (verified: a 37GB-cached instance still stalled boot
# minutes on rate-limited HEADs). Principle: install/update time is when
# the network happens; runtime is offline. If the assets this pipeline
# needs are already cached, force huggingface_hub into offline mode BEFORE
# constructing KPipeline — automatic, no operator config. If something
# required is genuinely missing, leave the Hub reachable (first-run
# download) but log loudly so a slow boot has an obvious cause on the
# console; item 2 (voice warm off the boot critical path) keeps that
# download from wedging the app either way.
#: The same Kokoro weights converted for Apple's MLX, which runs them on
#: the GPU. Measured on an M1 Max, 8.6 s of speech: 0.39 s on MLX against
#: 1.3-2.3 s for PyTorch on the CPU (PyTorch does not pick the Apple GPU
#: by itself, and when told to, its first sentence takes 11 s).
KOKORO_MLX_REPO = "mlx-community/Kokoro-82M-bf16"
_APPLE_SILICON = sys.platform == "darwin" and platform.machine() == "arm64"
_KOKORO_MODEL_FILENAMES = {
    KOKORO_MLX_REPO: "kokoro-v1_0.safetensors",
    "hexgrad/Kokoro-82M": "kokoro-v1_0.pth",
    "hexgrad/Kokoro-82M-v1.1-zh": "kokoro-v1_1-zh.pth",
}
_HF_TRUE_VALUES = {"1", "true", "yes", "on"}


def _env_true(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _HF_TRUE_VALUES


def ensure_hf_offline_if_cached(
    repo_id: str = "hexgrad/Kokoro-82M", voice: str = KOKORO_VOICE,
) -> bool:
    """Force ``HF_HUB_OFFLINE`` on for this process when every file Kokoro
    needs for ``repo_id``/``voice`` is already in the local HF cache.
    Cache-index lookups only (``huggingface_hub.try_to_load_from_cache``)
    — no network, cheap enough to call on every pipeline init. Returns
    True when offline mode is (already, or newly) in effect.

    An operator-set ``HF_HUB_OFFLINE`` env var always wins either
    direction — this never overrides an explicit choice.
    """
    if "HF_HUB_OFFLINE" in os.environ:
        return _env_true("HF_HUB_OFFLINE")

    from huggingface_hub import _CACHED_NO_EXIST, try_to_load_from_cache

    required = [
        "config.json",
        _KOKORO_MODEL_FILENAMES.get(repo_id, _KOKORO_MODEL_FILENAMES["hexgrad/Kokoro-82M"]),
        f"voices/{voice}.{'safetensors' if repo_id == KOKORO_MLX_REPO else 'pt'}",
    ]
    missing = [
        f for f in required
        if (hit := try_to_load_from_cache(repo_id=repo_id, filename=f)) is None
        or hit is _CACHED_NO_EXIST
    ]
    if missing:
        log("kokoro",
            f"NOT fully cached ({', '.join(missing)} missing for "
            f"{repo_id!r}) — boot will fetch from Hugging Face Hub "
            "(network required; one-time download).", level="warn")
        return False

    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        # constants.HF_HUB_OFFLINE is a module-level global read live by
        # is_offline_mode() — patch it directly too, in case some other
        # import path already pulled in huggingface_hub.constants earlier
        # in this process (env var alone only affects a FIRST import).
        import huggingface_hub.constants as _hf_constants
        _hf_constants.HF_HUB_OFFLINE = True
    except Exception:  # noqa: BLE001 — env var alone still helps
        _LOGGER.debug("Suppressed exception", exc_info=True)
    # `info`, not `debug`: "is the network on my boot critical path?" is
    # a once-per-boot fact an operator needs on a robot that may have no
    # network at all. Its counterpart below (NOT fully cached) warns, so
    # the two together always say which path boot took.
    log("kokoro", f"{repo_id!r} fully cached — forcing HF_HUB_OFFLINE "
        "(no Hub freshness checks at boot).")
    return True


class _DisabledEspeakModule:
    """Stub module that prevents Kokoro/mlx-audio from loading GPL espeak-ng."""

    class EspeakFallback:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("espeak fallback disabled by license policy")

    class EspeakG2P:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("espeak G2P disabled by license policy")


def skip_unknown_word(_token: Any = None) -> tuple[None, None]:
    """Explicit OOV fallback callable for misaki.en.G2P (skips unknown words without espeak)."""
    return None, None


def _neutralize_espeak_in_loaded_modules() -> None:
    """Prevent mlx-audio / kokoro from constructing an EspeakFallback."""
    import sys

    disabled = _DisabledEspeakModule()
    mlx_kp = sys.modules.get("mlx_audio.tts.models.kokoro.pipeline")
    if mlx_kp is not None and hasattr(mlx_kp, "_get_misaki_espeak"):
        mlx_kp._get_misaki_espeak = lambda: disabled
    kokoro_kp = sys.modules.get("kokoro.pipeline")
    if kokoro_kp is not None and hasattr(kokoro_kp, "espeak"):
        kokoro_kp.espeak = disabled


def configure_no_espeak_g2p(pipe: Any) -> Any:
    """Ensure a Kokoro pipeline uses bare misaki with no espeak fallback."""
    g2p = getattr(pipe, "g2p", None)
    if g2p is not None and hasattr(g2p, "fallback"):
        g2p.fallback = skip_unknown_word
    return pipe


# Sample rate the AEC reference buffer is expected to run at. AEC math
# requires near (mic) and far (TTS playback) at the same sample rate;
# the mic captures at 16 kHz, so Kokoro's 24 kHz output gets resampled
# down before being pushed to the reference buffer.
REFERENCE_SAMPLE_RATE = 16000


# ---------------------------------------------------------------------------
# Markdown stripping for TTS — agents emit asterisks, code fences, link
# syntax, etc., and Kokoro reads them literally otherwise.
# ---------------------------------------------------------------------------
class _MlxResult:
    """One synthesised chunk, shaped like kokoro's: ``.audio`` is float32.
    ``marks`` are its lip marks (see :func:`lip_marks`)."""
    __slots__ = ("audio", "marks")

    def __init__(self, audio: Any, marks: list | None = None) -> None:
        self.audio = audio
        self.marks = marks or []


# Sounds the lips make that audio alone cannot tell from n/t/s: m/b/p press
# the lips shut ("p"), f/v tuck the lower lip under the teeth ("f").
_LIPS = {"p": "p", "b": "p", "m": "p", "f": "f", "v": "f"}
_FRAME_S = 0.025     # one Kokoro duration frame


def lip_marks(phonemes: str, frames: list, vocab: dict) -> list:
    """``[start, end, kind]`` in seconds from the chunk's start for each lip
    closure, from Kokoro's own phoneme lengths (``frames``: <bos> first, one
    per phoneme, <eos> last).

    Moved here from Jaeger Avatar, where it was checked by ear and level on
    "Mom bought a big puppy": each b/p's silent closure falls inside its
    mark. The model skips phonemes it has no id for, so they are skipped
    here too, keeping each length on its own sound.
    """
    marks = []
    t = max(0, frames[0] - 3) * _FRAME_S   # the sound runs 3 frames ahead of <bos>
    for ph, n in zip([p for p in phonemes if p in vocab], frames[1:-1]):
        if ph in _LIPS:
            marks.append([round(t, 3), round(t + n * _FRAME_S, 3), _LIPS[ph]])
        t += n * _FRAME_S
    return marks


def _marks_of(result: Any, vocab: dict | None) -> list:
    """A result's lip marks: its own, or made from its phoneme timings."""
    marks = getattr(result, "marks", None)
    if marks is not None:
        return list(marks)
    lengths = getattr(result, "pred_dur", None)
    phonemes = getattr(result, "phonemes", None)
    if lengths is None or not phonemes or not vocab:
        return []
    return lip_marks(phonemes, [int(n) for n in lengths.tolist()], vocab)


# Kokoro pads every clip with dead air (measured 2026-11-11 in Jaeger Avatar:
# 0.28-0.43 s before the voice, 0.49 s after). Seconds of it kept before and
# after the voice — the values Jaeger Avatar's own voice code was tuned to by
# ear. A speaker that swallows its first milliseconds wants more lead: set
# ``KokoroTTS.trim`` on that robot; ``None`` leaves Kokoro's padding alone.
TRIM = (0.012, 0.09)
_FADE_S = 0.006      # a cut edge ramps over this long, so it does not click


def _trimmed(audio: Any, marks: list, trim: tuple | None) -> tuple[Any, list]:
    """``audio`` without the dead air around the voice, and ``marks`` moved
    to match. Sound that is voice from edge to edge, or has no voice at
    all, comes back as it was."""
    if trim is None or not len(audio):
        return audio, marks
    level = np.abs(audio)
    loud = np.nonzero(level > max(0.012, float(level.max()) * 0.03))[0]
    if not len(loud):
        return audio, marks
    rate = KOKORO_SAMPLE_RATE
    start = max(0, int(loud[0]) - int(rate * trim[0]))
    end = min(len(audio), int(loud[-1]) + 1 + int(rate * trim[1]))
    if start == 0 and end == len(audio):
        return audio, marks
    audio = np.array(audio[start:end], dtype=np.float32)
    fade = min(int(rate * _FADE_S), len(audio) // 2)
    if fade and start:
        audio[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
    if fade and end < len(level):
        audio[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    cut = start / rate
    return audio, [[round(max(0.0, a - cut), 3), round(b - cut, 3), kind]
                   for a, b, kind in marks if b - cut > 0]


class SpeechChunk(np.ndarray):
    """One chunk of speech: float32 mono sound, plus ``marks`` — its lip
    marks, ``[start, end, "p" | "f"]`` in seconds from the chunk's start.

    ponytail: an ndarray with one extra field, so every caller that only
    wants sound keeps working unchanged. A copy or a slice has no marks
    (they were timed for the whole chunk). A plain (sound, marks) pair if
    a caller ever needs to serialise chunks.
    """
    marks: list = []

    @classmethod
    def of(cls, audio: Any, marks: list | None = None) -> "SpeechChunk":
        chunk = np.asarray(audio, dtype=np.float32).reshape(-1).view(cls)
        chunk.marks = list(marks or [])
        return chunk


class _MlxPipeline:
    """Kokoro on the Apple GPU, called exactly like kokoro's ``KPipeline``
    so the rest of the engine cannot tell which one it has."""

    def __init__(self, lang: str) -> None:
        import mlx.core as mx
        from mlx_audio.tts.utils import load_model
        # A small buffer cache roughly halves the time per line (measured
        # in Jaeger Avatar, which runs the same model the same way).
        mx.set_cache_limit(128 * 1024 * 1024)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):   # it print()s on load
            self._model = load_model(KOKORO_MLX_REPO)
            _neutralize_espeak_in_loaded_modules()
            self._pipe = configure_no_espeak_g2p(self._model._get_pipeline(lang))
        self._lang, self._vocab = lang, self._model.vocab
        # ponytail: one render at a time. Two threads rendering at once
        # worked when tried, but MLX does not promise it; drop the lock
        # only if overlapping voices are ever wanted.
        self._lock = threading.Lock()

    def _pipe_for(self, voice: str):
        # A Kokoro voice's first letter is its language. A British voice asked
        # for on an American pipeline is read with British rules (the model
        # keeps one pipeline per language).
        # ponytail: American and British only, the two Jaeger Avatar offers;
        # any other voice is read with the language the engine was opened in.
        lang = voice[:1]
        if lang == self._lang or lang not in ("a", "b"):
            return self._pipe
        _neutralize_espeak_in_loaded_modules()
        return configure_no_espeak_g2p(self._model._get_pipeline(lang))

    def __call__(self, text: str, *, voice: str, speed: float = 1.0):
        with self._lock:
            for r in self._pipe_for(voice)(text, voice=voice, speed=speed):
                if r.audio is not None:
                    yield _MlxResult(
                        np.array(r.audio, dtype=np.float32).reshape(-1),
                        _marks_of(r, self._vocab))


def clean_for_tts(text: str) -> str:
    """Strip markdown the agent might emit so TTS doesn't read it literally.
    Removes code fences, inline code backticks, bold/italic asterisks,
    leading list markers, and markdown link syntax (keeping the link text)."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\*+", "", text)
    text = re.sub(r"^[\-\*\d\.\)]+\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # Keep paragraph boundaries. KPipeline uses newlines as phrase breaks;
    # flattening all whitespace made multi-line onboarding copy sound like a
    # single run-on sentence with no natural reset between ideas.
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _resample_to_reference_rate(audio_f32):
    """Resample Kokoro's 24 kHz output to the AEC reference sample rate
    (16 kHz). This is an echo reference rather than output audio, so linear
    interpolation is sufficient and avoids making SciPy a hidden runtime
    dependency."""
    import numpy as np

    if audio_f32.size == 0:
        return np.zeros(0, dtype=np.float32)
    if KOKORO_SAMPLE_RATE == REFERENCE_SAMPLE_RATE:
        return audio_f32.astype(np.float32, copy=False)
    n = int(round(audio_f32.size * REFERENCE_SAMPLE_RATE / KOKORO_SAMPLE_RATE))
    positions = np.linspace(0, audio_f32.size - 1, n, dtype=np.float64)
    return np.interp(
        positions, np.arange(audio_f32.size), audio_f32,
    ).astype(np.float32)


# ---------------------------------------------------------------------------
# SSML parsing for paced narration
# ---------------------------------------------------------------------------
_SSML_SPEAK_TAG = re.compile(r"</?speak\s*>", re.IGNORECASE)
_SSML_TAG = re.compile(
    r'<break\s+time=["\'](\d+(?:\.\d+)?)\s*(ms|s)["\']\s*/?>|<breath\s*/?>',
    re.IGNORECASE,
)
_BREATH_GAP_MS = 220


def _ssml_segments(text: str):
    """Yield ('text', str) | ('silence_ms', int) chunks."""
    cleaned = _SSML_SPEAK_TAG.sub("", text)
    pos = 0
    for match in _SSML_TAG.finditer(cleaned):
        before = cleaned[pos:match.start()]
        if before.strip():
            yield ("text", before.strip())
        tag = match.group(0).lower()
        if tag.startswith("<break"):
            value = float(match.group(1))
            unit = match.group(2).lower()
            ms = int(value * 1000) if unit == "s" else int(value)
            yield ("silence_ms", ms)
        else:
            yield ("silence_ms", _BREATH_GAP_MS)
        pos = match.end()
    tail = cleaned[pos:]
    if tail.strip():
        yield ("text", tail.strip())



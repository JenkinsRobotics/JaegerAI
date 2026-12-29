"""Kokoro speech synthesis for the JaegerOS ``tts`` slot.

In an application this engine publishes 24 kHz mono PCM to JaegerOS's
audio driver; the driver is the only component that opens the speaker.
The standalone CLI may instead use the direct persistent player. Both
paths share the same synthesis, cancellation, and drain behavior.

Public surface (consumed by ``node.py``'s ``Synthesizer`` protocol):
  • KokoroTTS()              — lazy-loaded singleton in practice
  • .warm()                  — pre-load weights so the first speak() is fast
  • .speak(text)             — synthesize + play, returns result dict
  • Module constants         — KOKORO_VOICE, KOKORO_LANG, KOKORO_SAMPLE_RATE
"""

from __future__ import annotations

import os
import platform
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

import logging as _logging

logger = _logging.getLogger(__name__)

_LOGGER = _logging.getLogger("jaeger_kokoro_tts")


def log(component: str, message: str, *, level: str = "info") -> None:
    fn = getattr(_LOGGER, level if level in ("debug", "info", "warning", "error") else ("warning" if level == "warn" else "info"))
    fn("[%s] %s", component, message)


FarEndReference = Any


from ._engine_helpers import (
    KOKORO_VOICE,
    KOKORO_LANG,
    KOKORO_SAMPLE_RATE,
    KOKORO_MLX_REPO,
    _APPLE_SILICON,
    _KOKORO_MODEL_FILENAMES,
    _HF_TRUE_VALUES,
    _env_true,
    ensure_hf_offline_if_cached,
    _ESPEAK_SAFE_PATH_LEN,
    _ESPEAK_SHORT_MIRROR_ROOT,
    ensure_short_espeak_paths,
    REFERENCE_SAMPLE_RATE,
    _MlxResult,
    _LIPS,
    _FRAME_S,
    lip_marks,
    _marks_of,
    TRIM,
    _FADE_S,
    _trimmed,
    SpeechChunk,
    _MlxPipeline,
    clean_for_tts,
    _resample_to_reference_rate,
    _SSML_SPEAK_TAG,
    _SSML_TAG,
    _BREATH_GAP_MS,
    _ssml_segments,
)

class KokoroTTS:
    """Lazy-loaded Kokoro pipeline with interruptible playback.

    The node serializes speech requests. Warm-up may still overlap the first
    request, so model and player initialization each have their own lock.
    ``stop()`` is intentionally lock-free: a bus callback must be able to
    interrupt the active utterance while ``speak()`` is blocked.
    """

    def __init__(
        self,
        *,
        voice: str = KOKORO_VOICE,
        lang: str = KOKORO_LANG,
        bus: Any = None,
        reference_buffer: FarEndReference | None = None,
        audio_backend: str = "sounddevice",
    ) -> None:
        self.voice = voice
        self.lang = lang
        bundled = os.environ.get("JAEGER_KOKORO_ASSETS", "").strip()
        self._bundled_assets = Path(bundled).expanduser().resolve() if bundled else None
        if self._bundled_assets is not None:
            required = (
                self._bundled_assets / "config.json",
                self._bundled_assets / "kokoro-v1_0.pth",
                self._bundled_assets / "voices",
            )
            if not all(path.exists() for path in required):
                raise FileNotFoundError(
                    f"Incomplete bundled Kokoro assets at {self._bundled_assets}"
                )
        self.trim: tuple[float, float] | None = TRIM   # dead air kept around the voice; see TRIM
        self._pipeline: Any = None
        #: What Kokoro runs on, once loaded: "mlx" (Apple GPU), "cuda" or
        #: "cpu". Not called ``backend``: on the players that word means
        #: the audio output.
        self.compute = ""
        self.sample_rate = KOKORO_SAMPLE_RATE
        self._pipeline_lock = threading.Lock()
        self.bus = bus
        # Only used on the no-bus path. With a bus, the audio_io driver
        # writes its own AEC reference from what it actually plays,
        # which is both simpler and more accurate than us guessing.
        self.reference_buffer = reference_buffer
        # With a bus: publish to /act/speaker/pcm and let the audio_io
        # driver own the device. Without one: open the device directly,
        # which is what dev tools and benches do.
        if bus is not None:
            from .bus_player import BusPlayer
            self._PlayerCls = BusPlayer
        else:
            from .persistent_player import PersistentKokoroPlayer
            self._PlayerCls = PersistentKokoroPlayer
        self._player: Any = None
        # Same reason ``_pipeline_lock`` exists, for the other half of
        # warm(): background warm and a real-time speak() both call
        # ``_ensure_player``, and unguarded they open TWO output
        # streams — the loser stays subscribed to /act/speaker/state
        # forever (and on the no-bus path holds a second device).
        self._player_lock = threading.Lock()
        # Operator can override the config-default backend at runtime
        # via ``JAEGER_AUDIO_BACKEND`` for quick A/B testing without
        # editing config.yaml.  Falls through to the config / "sounddevice"
        # default in :meth:`_resolve_backend`.
        self._backend_override = os.environ.get("JAEGER_AUDIO_BACKEND")
        self._cancel = threading.Event()
        self._shutdown = threading.Event()
        self.audio_backend = audio_backend

    @property
    def amplitude(self) -> float:
        """RMS of the current output, or silence before the player opens."""
        return self._player.amplitude if self._player is not None else 0.0

    def _resolve_backend(self) -> str:
        """Pick the audio backend for the persistent player.

        Resolution order: env override → instance config → default
        "sounddevice".  Validated against the supported set; an
        unknown name falls back to "sounddevice" with a warning."""
        candidate = self._backend_override or self.audio_backend or "sounddevice"
        from .persistent_player import PersistentKokoroPlayer
        if candidate not in PersistentKokoroPlayer.SUPPORTED_BACKENDS:
            log("kokoro", f"unknown audio_backend {candidate!r}; "
                f"falling back to 'sounddevice'", level="warn")
            return "sounddevice"
        return candidate

    # ── persistent player lifecycle ───────────────────────────────────
    def _ensure_player(self) -> Any:
        """Open the persistent output stream if it isn't already.
        Idempotent; safe to call from warm() AND from the first speak()
        — including concurrently, which background warm makes routine.
        Double-checked like ``_ensure_pipeline``: the second caller
        waits for the first's open instead of racing it."""
        if self._shutdown.is_set():
            raise RuntimeError("Kokoro engine is shutting down")
        if self._player is not None and self._player.is_open():
            return self._player
        with self._player_lock:
            if self._shutdown.is_set():
                raise RuntimeError("Kokoro engine is shutting down")
            if self._player is not None and self._player.is_open():
                return self._player
            if self.bus is not None:
                # A chassis/app-injected bus is an architectural boundary:
                # this engine publishes PCM and must never resolve or open a
                # local hardware backend. AudioIONode is the sole device
                # owner for the application.
                backend = "bus"
                kwargs = dict(
                    bus=self.bus,
                    backend=backend,
                    samplerate=KOKORO_SAMPLE_RATE,
                    channels=1,
                )
            else:
                # Standalone render/dev use only. Production node factories
                # always inject their app bus above.
                backend = self._resolve_backend()
                kwargs = dict(
                    backend=backend,
                    samplerate=KOKORO_SAMPLE_RATE,
                    channels=1,
                )
            player = self._PlayerCls(**kwargs)
            player.start()
            self._player = player
            log("kokoro", f"persistent output stream open → "
                f"backend={backend!r} device={player.device_index} "
                f"name={player.device_name!r}", level="ok")
            return player

    def shutdown(self) -> None:
        """Release the persistent player.  Called from the TUI's
        ``_shutdown`` so the sounddevice stream closes deterministically
        BEFORE Python's interpreter shutdown starts tearing things
        down (avoids the PortAudio-at-Pa_Terminate segfault that bit
        plain 0.2.6).  Idempotent."""
        self._shutdown.set()
        self._cancel.set()
        with self._player_lock:
            player, self._player = self._player, None
        if player is not None:
            try:
                player.close()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

    # ── pipeline lifecycle ────────────────────────────────────────────
    def _ensure_pipeline(self) -> Any:
        if self._pipeline is not None:
            return self._pipeline
        # Double-checked locking: background warm (main.py's
        # warm_plugins_async) and a real-time speak() call can both reach
        # here before either has loaded anything. The lock makes the
        # SECOND caller wait for the first's load instead of racing it —
        # never a wedge (the first caller always makes progress), never a
        # duplicate load.
        with self._pipeline_lock:
            if self._pipeline is None:
                import warnings

                # The Apple GPU first, on Apple Silicon only: anywhere else
                # MLX is not installable and PyTorch (CUDA, else the CPU)
                # is the fast path. JAEGER_KOKORO_BACKEND=torch forces
                # the PyTorch path (to compare voices, or if MLX misbehaves);
                # =mlx makes a failed MLX load an error instead of a fallback.
                want = os.environ.get("JAEGER_KOKORO_BACKEND", "auto").lower()
                if want == "mlx" or (want == "auto" and _APPLE_SILICON):
                    set_offline = "HF_HUB_OFFLINE" not in os.environ
                    try:
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            import mlx_audio  # noqa: F401 — absent off Apple Silicon
                            ensure_hf_offline_if_cached(KOKORO_MLX_REPO, self.voice)
                            # Same espeak path fix as below, and the same
                            # ordering: after misaki.espeak is imported.
                            import misaki.espeak  # noqa: F401
                            ensure_short_espeak_paths()
                            self._pipeline = _MlxPipeline(self.lang)
                        self.compute = "mlx"
                        log("kokoro", "Kokoro on the Apple GPU (MLX).")
                        return self._pipeline
                    except Exception as exc:  # noqa: BLE001
                        if want == "mlx":
                            raise
                        if set_offline:   # do not leave PyTorch unable to download
                            os.environ.pop("HF_HUB_OFFLINE", None)
                            try:
                                import huggingface_hub.constants as _c
                                _c.HF_HUB_OFFLINE = False
                            except Exception:  # noqa: BLE001
                                logger.debug("Suppressed exception", exc_info=True)
                        log("kokoro", f"MLX not usable ({type(exc).__name__}: "
                            f"{exc}); using PyTorch, which is 3-4x slower on "
                            "a Mac. `pip install mlx-audio` restores the GPU "
                            "path.", level="warn")

                # Boot-never-blocks-on-network: decide offline vs. online
                # BEFORE touching kokoro/huggingface_hub at all. See
                # ensure_hf_offline_if_cached()'s docstring.
                if self._bundled_assets is None:
                    ensure_hf_offline_if_cached("hexgrad/Kokoro-82M", self.voice)

                # Kokoro's model build emits noisy torch UserWarnings
                # (LSTM dropout) and FutureWarnings (weight_norm deprecation).
                # They are harmless and not actionable by the user — silence
                # them so a `speak` call doesn't spew a wall of stack-frame
                # text into the TUI.
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", category=UserWarning)
                    warnings.simplefilter("ignore", category=FutureWarning)
                    # Fresh-venv-only native crash fix: espeak-ng's
                    # fixed-size C path buffer breaks on long install
                    # paths. `import kokoro` is what FIRST imports
                    # misaki.espeak (not our own top-level import), and
                    # misaki.espeak's own module-level code re-applies
                    # EspeakWrapper.set_library/set_data_path with the
                    # raw (possibly-too-long) site-packages path — so our
                    # override must run AFTER this import, not before, or
                    # misaki's own call clobbers it. See
                    # ensure_short_espeak_paths()'s docstring for the
                    # full root-cause writeup.
                    from kokoro import KPipeline
                    ensure_short_espeak_paths()
                    if self._bundled_assets is not None:
                        from kokoro import KModel
                        model = KModel(
                            repo_id="hexgrad/Kokoro-82M",
                            config=str(self._bundled_assets / "config.json"),
                            model=str(self._bundled_assets / "kokoro-v1_0.pth"),
                        )
                        self._pipeline = KPipeline(
                            lang_code=self.lang,
                            repo_id="hexgrad/Kokoro-82M",
                            model=model,
                        )
                    else:
                        self._pipeline = KPipeline(
                            lang_code=self.lang, repo_id="hexgrad/Kokoro-82M",
                        )
                    try:
                        self.compute = next(
                            self._pipeline.model.parameters()).device.type
                    except (AttributeError, RuntimeError, StopIteration) as exc:
                        _LOGGER.debug("Compute device probe fell back to cpu: %s", exc)
                        self.compute = "cpu"
        return self._pipeline

    def _pipeline_voice(self) -> str:
        """Resolve a Kokoro voice id to the packaged asset when present."""
        if self._bundled_assets is None or self.voice.endswith(".pt"):
            return self.voice
        bundled = self._bundled_assets / "voices" / f"{self.voice}.pt"
        return str(bundled) if bundled.is_file() else self.voice

    def warm(self) -> dict[str, Any]:
        """Pre-load Kokoro, prime the synthesis pipeline, AND open the
        persistent audio output stream — all at boot, before any user
        activity / agent inference disturbs PortAudio's CoreAudio state.

        Three stages (0.3.0-refactor step 1):

          1. ``_ensure_pipeline()`` — loads weights (~3–5s cold).
          2. ``_ensure_player()`` — opens the persistent sounddevice
             OutputStream NOW, while we're still in the clean
             post-model-load window the working
             ``voice_assistant_persistent.py`` uses (its
             ``PersistentPlayer.start()`` fires immediately after
             loading the LLM and Kokoro, BEFORE entering the
             conversation loop).  Opening lazily on first speak()
             instead reliably hit PortAudio error -9986
             (paInternalError) inside the TUI.
          3. A real synthesis pass over a short primer phrase, audio
             discarded.  Exercises the full inference graph including
             the MPS / Metal kernel pickers on Apple Silicon — without
             it, the FIRST real user utterance pays the JIT cost,
             which manifested as audible distortion + dropped phonemes
             (a known PyTorch-on-MPS first-batch behaviour).  Runs
             AFTER stage 2 so opening the audio device doesn't have
             to fight whatever Metal context PyTorch sets up.

        Idempotent. Audio is built in memory but never played — we
        don't want a phantom "warming up" sound at boot.
        """
        started = time.perf_counter()
        load_s = 0.0
        prime_s = 0.0
        # Stage 1 — load Kokoro weights (lazy, no inference yet).
        try:
            t0 = time.perf_counter()
            pipe = self._ensure_pipeline()
            # Drain ONE chunk so the model object's internal lazy
            # state is touched — still no real inference.
            for _ in pipe(" ", voice=self._pipeline_voice()):
                break
            load_s = time.perf_counter() - t0
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            _LOGGER.warning("Kokoro warmup pipeline load failed: %s", exc)
            return {"warmed": False, "reason": f"pipeline load: {exc}",
                    "load_s": round(load_s, 3),
                    "prime_s": round(prime_s, 3)}

        if self._shutdown.is_set():
            return {"warmed": False, "reason": "shutdown requested",
                    "load_s": round(load_s, 3), "prime_s": 0.0}

        # Stage 2 — open the persistent OutputStream in the clean
        # post-model-load window.  Failure here is non-fatal: speak()
        # will retry on first use (and surface the error in the result
        # dict so the operator sees it).
        player_device: Any = None
        try:
            self._ensure_player()
            player_device = self._player.device_name if self._player else None
        except Exception as exc:  # noqa: BLE001
            log("kokoro", f"persistent player warm failed ({exc}); "
                "will retry on first speak()", level="warn")

        if self._shutdown.is_set():
            return {"warmed": False, "reason": "shutdown requested",
                    "load_s": round(load_s, 3), "prime_s": 0.0}

        # Stage 3 — REAL primer synthesis (PyTorch MPS warm-up).
        try:
            t1 = time.perf_counter()
            primer = "Hello, this is a warm-up pass. One, two, three."
            import numpy as np
            chunks: list[Any] = []
            for r in pipe(primer, voice=self._pipeline_voice()):
                if r.audio is not None:
                    chunks.append(np.asarray(r.audio, dtype=np.float32))
            # Touch the concatenation path too — the synthesis side of
            # ``speak()`` builds the same shape.
            if chunks:
                _ = np.concatenate(chunks)
            prime_s = time.perf_counter() - t1
        except (OSError, RuntimeError, ValueError) as exc:
            _LOGGER.warning("Kokoro warmup primer synthesis failed: %s", exc)
            return {"warmed": False, "reason": f"primer: {exc}",
                    "load_s": round(load_s, 3),
                    "prime_s": round(prime_s, 3),
                    "player_device": player_device}
        total = round(time.perf_counter() - started, 3)
        return {
            "warmed": True, "seconds": total,
            "player_device": player_device,
            "compute": self.compute,
            "load_s": round(load_s, 3),
            "prime_s": round(prime_s, 3),
        }

    # ── synthesis + playback ──────────────────────────────────────────
    def render(self, text: str):
        """Text -> a float32 mono buffer at :data:`KOKORO_SAMPLE_RATE`,
        opening no audio device.  ``None`` for empty input.

        The public face of ``_synthesize``. ``speak`` also plays audio,
        which makes it unsuitable on a machine with no speaker — a build box,
        a container, an SSH session — and unusable for the obvious
        non-talking thing Kokoro is good for: writing a wav.  Markdown
        stripping and SSML are applied exactly as in ``speak``, because
        a rendered file that differed from what you hear would be a
        trap rather than a feature.
        """
        cleaned = clean_for_tts(text)
        if not cleaned:
            return None
        audio, _ = self._synthesize(cleaned)
        return audio

    def synth(self, text: str, *, voice: str | None = None, rate: float = 1.0):
        """Text -> float32 mono chunks at :attr:`sample_rate`, each handed
        over as soon as it is rendered, opening no audio device.

        For a caller that plays (or streams, or lip-syncs) the audio
        itself. Same clean-up and SSML as ``render`` and ``speak``.
        ``voice`` and ``rate`` are for this line only. Each chunk is a
        :class:`SpeechChunk`: its ``marks`` say when the lips close (m/b/p)
        or tuck (f/v), for whoever moves a mouth."""
        cleaned = clean_for_tts(text)
        if cleaned:
            yield from self._chunks(cleaned, voice=voice, rate=rate)

    def _chunks(self, text: str, *, voice: str | None = None, rate: float = 1.0):
        import numpy as np

        pipe = self._ensure_pipeline()
        vocab = getattr(getattr(pipe, "model", None), "vocab", None)
        low = text.lower()
        ssml = "<break" in low or "<breath" in low or "<speak" in low
        for kind, value in (_ssml_segments(text) if ssml else [("text", text)]):
            if kind == "text":
                for r in pipe(value, voice=voice or self._pipeline_voice(), speed=rate):
                    if r.audio is not None:
                        yield SpeechChunk.of(*_trimmed(
                            np.asarray(r.audio, dtype=np.float32).reshape(-1),
                            _marks_of(r, vocab), self.trim))
            else:
                n = int(KOKORO_SAMPLE_RATE * value / 1000)
                if n > 0:
                    yield SpeechChunk.of(np.zeros(n, dtype=np.float32))

    def _synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        rate: float = 1.0,
        cancel_event: threading.Event | None = None,
    ) -> tuple[Any, bool]:
        """Render the text to a single float32 audio buffer. Returns
        (audio, has_ssml). Caller is responsible for playback."""
        import numpy as np

        low = text.lower()
        has_ssml = "<break" in low or "<breath" in low or "<speak" in low
        chunks: list[Any] = []
        for chunk in self._chunks(text, voice=voice, rate=rate):
            if cancel_event is not None and cancel_event.is_set():
                return None, has_ssml
            chunks.append(chunk)
        if not chunks:
            return None, has_ssml
        return np.concatenate(chunks), has_ssml

    def speak(
        self,
        text: str,
        *,
        voice: str | None = None,
        rate: float = 1.0,
        correlation_id: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Synthesize speech with Kokoro and play through the persistent
        sounddevice output.  Supports minimal SSML: <speak>,
        <break time="Xms"/>, <breath/>.

        On the direct-device path, streams chunks through the persistent
        player as Kokoro produces them.  On the JaegerOS bus path, renders
        the complete utterance before publishing it.  The audio driver
        cannot distinguish an inter-chunk synthesis pause from the end of
        an utterance, so publishing generator chunks individually can make
        it close a high-latency device before any sound reaches the
        speakers.  Blocks until playback finishes.  Markdown (``**bold**``,
        code fences, link syntax) is stripped before synthesis.

        ``voice`` and ``rate`` are request-local overrides. The configured
        pipeline language remains fixed, so the voice must be compatible
        with that language. ``cancel_event`` is an optional request-owned
        token; an already-set token prevents player/model startup.
        """
        import numpy as np

        try:
            speed = float(rate)
        except (TypeError, ValueError):
            return {"spoken": False, "reason": "speech rate must be a number"}
        if not 0.5 <= speed <= 2.0:
            return {
                "spoken": False,
                "reason": "speech rate must be between 0.5 and 2.0",
            }

        cleaned = clean_for_tts(text)
        if not cleaned:
            return {"spoken": False, "reason": "empty text"}
        if not 0.5 <= float(rate) <= 2.0:
            return {
                "spoken": False,
                "reason": "rate must be between 0.5 and 2.0",
            }

        # The node creates this token before entering the engine. Adopting it
        # preserves Stop during that handoff; never clear/replace a supplied
        # event. Standalone calls still receive a fresh request-local token.
        cancellation = cancel_event if cancel_event is not None else threading.Event()
        self._cancel = cancellation
        if cancellation.is_set():
            return {"spoken": False, "reason": "interrupted", "text": cleaned, "samples": 0}

        started = time.perf_counter()
        try:
            player = self._ensure_player()
            player.begin(correlation_id)
        except (OSError, RuntimeError) as exc:
            _LOGGER.warning("Kokoro audio player open failed: %s", exc)
            return {
                "spoken": False,
                "reason": f"player open failed: {exc}",
                "text": cleaned,
            }
        if cancellation.is_set():
            return {"spoken": False, "reason": "interrupted", "text": cleaned, "samples": 0}
        try:
            self._ensure_pipeline()
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            _LOGGER.warning("Kokoro pipeline load failed during speak: %s", exc)
            return {
                "spoken": False,
                "reason": f"pipeline load failed: {exc}",
                "text": cleaned,
            }
        has_ssml = (
            "<break" in cleaned.lower()
            or "<breath" in cleaned.lower()
            or "<speak" in cleaned.lower()
        )

        queued_samples = 0

        def _enqueue_chunk(chunk_24k: np.ndarray) -> None:
            """Queue one chunk and mirror it to direct-path AEC."""
            nonlocal queued_samples
            if chunk_24k.size == 0 or cancellation.is_set():
                return
            # On the bus path the driver writes its own reference from
            # what it actually plays; writing one here as well would
            # double-count the far end.
            if self.bus is None and self.reference_buffer is not None:
                try:
                    ref = _resample_to_reference_rate(chunk_24k)
                    self.reference_buffer.write(ref)
                except Exception:  # noqa: BLE001 — best effort
                    logger.debug("Suppressed exception", exc_info=True)
            player.enqueue(chunk_24k)
            queued_samples += int(chunk_24k.size)

        try:
            if self.bus is not None:
                # A bus AudioOutFrame is an independently deliverable unit;
                # there is currently no separate "more chunks are coming"
                # marker in that contract.  Keep the utterance contiguous so
                # audio_io's empty-source state means the real end, rather
                # than a temporary pause while Kokoro generates its next
                # result.  This also matches the proven JP01/CC01 pipeline.
                rendered, has_ssml = self._synthesize(
                    cleaned,
                    voice=voice,
                    rate=rate,
                    cancel_event=cancellation,
                )
                if rendered is not None and not cancellation.is_set():
                    _enqueue_chunk(
                        np.asarray(rendered, dtype=np.float32))
            else:
                # The same chunks ``synth`` and ``render`` give, played as
                # each one is ready: what is heard is what would be written.
                for chunk in self._chunks(cleaned, voice=voice, rate=rate):
                    if cancellation.is_set():
                        break
                    _enqueue_chunk(np.asarray(chunk, dtype=np.float32))
        except (OSError, RuntimeError, ValueError) as exc:
            _LOGGER.warning("Kokoro synthesis failed: %s", exc)
            return {
                "spoken": False,
                "reason": f"synthesis failed: {exc}",
                "text": cleaned,
            }

        if cancellation.is_set():
            return {
                "spoken": False,
                "reason": "interrupted",
                "text": cleaned,
                "samples": queued_samples,
            }

        if queued_samples == 0:
            return {
                "spoken": False,
                "reason": "no audio generated",
                "text": cleaned,
            }

        # Signal end-of-message and block until the audio thread has
        # actually played everything we enqueued.
        player.mark_end()
        drained = player.wait_until_drained()
        # cancel() may unblock drain with True (or False). Drain completion
        # alone is not evidence that an interrupted utterance played fully.
        if cancellation.is_set():
            return {
                "spoken": False,
                "reason": "interrupted",
                "text": cleaned,
                "samples": queued_samples,
            }
        if not drained:
            try:
                player.reset()
            except Exception:  # noqa: BLE001
                try:
                    player.close()
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
                self._player = None
            return {
                "spoken": False,
                "reason": getattr(player, "last_error", None) or "drain timeout",
                "text": cleaned,
                "samples": queued_samples,
            }

        return {
            "spoken": True,
            "text": cleaned,
            "chars": len(cleaned),
            "seconds": round(time.perf_counter() - started, 3),
            "ssml": has_ssml,
            "samples": queued_samples,
            "device": player.device_name,
        }

    def stop(self) -> None:
        """Interrupt synthesis/playback without closing the persistent path.

        Called from the bus delivery thread for barge-in and from node
        shutdown. Setting the event is non-blocking; the active synthesis
        loop observes it between chunks, while the player immediately drops
        audio already queued at the speaker.
        """
        self._cancel.set()
        player = self._player
        if player is not None:
            try:
                player.cancel()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        if self.reference_buffer is not None:
            self.reference_buffer.clear()

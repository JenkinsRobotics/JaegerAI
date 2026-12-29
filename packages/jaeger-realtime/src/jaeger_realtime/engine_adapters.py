"""Concrete local MLX / Metal voice engine adapters (TTS, STT, S2S) for JaegerAI."""

from __future__ import annotations

import importlib.util
import logging
import os
import tempfile
import threading
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from .engines import (
    EngineCapability,
    EngineProbeResult,
    S2sTurnResult,
    SynthesisResult,
    TranscriptionResult,
    VoiceEngineRegistry,
)

logger = logging.getLogger(__name__)


def resolve_hf_snapshot(
    repo_id: str,
    *,
    required_files: Sequence[str] = (),
) -> tuple[Path | None, str]:
    """Locate the newest local HF cache snapshot for repo_id and verify required files."""
    if not repo_id:
        return None, "empty_repo_id"
    direct = Path(repo_id).expanduser()
    if direct.is_dir():
        snap = direct
    else:
        hub_root = Path(
            os.environ.get("HF_HUB_CACHE")
            or (Path(os.environ.get("HF_HOME", str(Path.home() / ".cache/huggingface"))) / "hub")
        ).expanduser()
        model_dir = hub_root / f"models--{repo_id.replace('/', '--')}"
        snaps_dir = model_dir / "snapshots"
        if not model_dir.is_dir():
            return None, f"not_cached:{repo_id}"
        if not snaps_dir.is_dir():
            return None, f"incomplete_cache_no_snapshots:{repo_id}"
        candidates = sorted(
            (p for p in snaps_dir.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            return None, f"empty_snapshots:{repo_id}"
        snap = candidates[0]

    for rel in required_files:
        if not (snap / rel).exists():
            return None, f"missing_required_file:{rel}"
    return snap, f"cached:{snap.name}"


def _with_offline_hf(loader: Any, *args: Any, **kwargs: Any) -> Any:
    prev = os.environ.get("HF_HUB_OFFLINE")
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        return loader(*args, **kwargs)
    finally:
        if prev is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = prev


def _write_temp_wav(audio_or_path: Any, sample_rate: int) -> tuple[str, bool]:
    """Return (wav_path, should_unlink) accepting either a path or float/PCM samples."""
    if isinstance(audio_or_path, (str, Path)):
        return str(audio_or_path), False
    import numpy as np
    import soundfile as sf

    arr = np.asarray(audio_or_path, dtype=np.float32).reshape(-1)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tmp_path = tf.name
    sf.write(tmp_path, arr, int(sample_rate))
    return tmp_path, True


class _BaseMlxTtsAdapter:
    """Shared MLX-Audio TTS adapter base with thread-safe lazy model loading."""

    def __init__(
        self,
        *,
        name: str,
        model_id: str,
        default_voice: str | None = None,
        valid_voices: tuple[str, ...] = (),
        sample_rate: int = 24000,
        notes: str = "",
    ) -> None:
        self.capability = EngineCapability(
            name=name,
            kind="tts",
            model_id=model_id,
            streaming=True,
            local_only=True,
            sample_rate=sample_rate,
            notes=notes,
        )
        self._default_voice = default_voice
        self._valid_voices = valid_voices
        self._lock = threading.Lock()
        self._model: Any = None

    def probe(self) -> EngineProbeResult:
        if importlib.util.find_spec("mlx_audio") is None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="tts",
                model_id=self.capability.model_id,
                available=False,
                reason="mlx_audio_not_installed",
                streaming=True,
                sample_rate=self.capability.sample_rate,
            )
        snap, reason = resolve_hf_snapshot(self.capability.model_id, required_files=("config.json",))
        return EngineProbeResult(
            name=self.capability.name,
            kind="tts",
            model_id=self.capability.model_id,
            available=snap is not None,
            reason=reason,
            streaming=True,
            sample_rate=self.capability.sample_rate,
        )

    def _ensure_model(self) -> Any:
        with self._lock:
            if self._model is None:
                from mlx_audio.tts.utils import load_model

                self._model = _with_offline_hf(load_model, self.capability.model_id)
            return self._model

    def _gen_kwargs(self, *, voice: str | None, speed: float) -> dict[str, Any]:
        kw: dict[str, Any] = {}
        chosen = voice or self._default_voice
        if self._valid_voices and chosen not in self._valid_voices:
            chosen = self._default_voice
        if chosen is not None:
            kw["voice"] = chosen
        if speed != 1.0:
            kw["speed"] = float(speed)
        return kw

    def synthesize_stream(
        self, text: str, *, voice: str | None = None, speed: float = 1.0
    ) -> Iterator[tuple[Any, int]]:
        import numpy as np

        model = self._ensure_model()
        kw = self._gen_kwargs(voice=voice, speed=speed)
        sr = int(getattr(model, "sample_rate", self.capability.sample_rate))
        with self._lock:
            for item in model.generate(text=text, **kw):
                arr = np.asarray(item.audio, dtype=np.float32).reshape(-1)
                if arr.size > 0:
                    yield arr, int(getattr(item, "sample_rate", sr))

    def synthesize(
        self, text: str, *, voice: str | None = None, speed: float = 1.0
    ) -> SynthesisResult:
        import numpy as np

        t0 = time.monotonic()
        chunks: list[Any] = []
        sr = self.capability.sample_rate
        for arr, chunk_sr in self.synthesize_stream(text, voice=voice, speed=speed):
            chunks.append(arr)
            sr = chunk_sr
        if not chunks:
            raise RuntimeError(f"{self.capability.name}_produced_empty_audio")
        pcm = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        return SynthesisResult(
            engine=self.capability.name,
            model_id=self.capability.model_id,
            audio=pcm,
            sample_rate=sr,
            latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
        )


class KokoroTtsAdapter(_BaseMlxTtsAdapter):
    def __init__(self, model_id: str = "mlx-community/Kokoro-82M-bf16", default_voice: str = "af_heart") -> None:
        super().__init__(
            name="kokoro",
            model_id=model_id,
            default_voice=default_voice,
            sample_rate=24000,
            notes="Fast MLX Kokoro-82M bf16 local TTS",
        )


class Qwen3TtsAdapter(_BaseMlxTtsAdapter):
    SPEAKERS: tuple[str, ...] = (
        "serena", "vivian", "uncle_fu", "ryan", "aiden", "ono_anna", "sohee", "eric", "dylan",
    )

    def __init__(
        self,
        model_id: str = "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit",
        default_voice: str = "ryan",
    ) -> None:
        super().__init__(
            name="qwen3_tts",
            model_id=model_id,
            default_voice=default_voice,
            valid_voices=self.SPEAKERS,
            sample_rate=24000,
            notes="MLX Qwen3-TTS 0.6B CustomVoice 8-bit",
        )


class ChatterboxTurboTtsAdapter(_BaseMlxTtsAdapter):
    def __init__(self, model_id: str = "mlx-community/chatterbox-turbo-8bit") -> None:
        super().__init__(
            name="chatterbox_turbo",
            model_id=model_id,
            default_voice=None,
            sample_rate=24000,
            notes="MLX Chatterbox-Turbo 8-bit expressive TTS",
        )

    def _gen_kwargs(self, *, voice: str | None, speed: float) -> dict[str, Any]:
        return {}


class ParakeetSttAdapter:
    """In-process MLX Parakeet TDT 0.6B v2 STT adapter."""

    def __init__(self, model_id: str = "mlx-community/parakeet-tdt-0.6b-v2") -> None:
        self.capability = EngineCapability(
            name="parakeet",
            kind="stt",
            model_id=model_id,
            streaming=False,
            local_only=True,
            sample_rate=16000,
            notes="MLX Parakeet-TDT 0.6B v2 GPU STT",
        )
        self._lock = threading.Lock()
        self._model: Any = None

    def probe(self) -> EngineProbeResult:
        if importlib.util.find_spec("mlx_audio") is None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="stt",
                model_id=self.capability.model_id,
                available=False,
                reason="mlx_audio_not_installed",
                sample_rate=16000,
            )
        snap, reason = resolve_hf_snapshot(self.capability.model_id, required_files=("config.json",))
        return EngineProbeResult(
            name=self.capability.name,
            kind="stt",
            model_id=self.capability.model_id,
            available=snap is not None,
            reason=reason,
            sample_rate=16000,
        )

    def transcribe(self, audio_or_path: Any, *, sample_rate: int = 16000) -> TranscriptionResult:
        t0 = time.monotonic()
        wav_path, cleanup = _write_temp_wav(audio_or_path, sample_rate)
        try:
            with self._lock:
                if self._model is None:
                    from mlx_audio.stt.utils import load_model

                    self._model = _with_offline_hf(load_model, self.capability.model_id)
                res = self._model.generate(wav_path)
            text = str(getattr(res, "text", res) or "").strip()
            return TranscriptionResult(
                engine=self.capability.name,
                model_id=self.capability.model_id,
                text=text,
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )
        finally:
            if cleanup:
                try:
                    os.unlink(wav_path)
                except OSError:
                    logger.debug("Failed to remove temporary STT wav %s", wav_path)


class MoonshineSttAdapter:
    """Local Moonshine STT adapter (MLX config or moonshine_onnx when installed)."""

    def __init__(self, model_id: str = "UsefulSensors/moonshine") -> None:
        self.capability = EngineCapability(
            name="moonshine",
            kind="stt",
            model_id=model_id,
            streaming=False,
            local_only=True,
            sample_rate=16000,
            notes="UsefulSensors Moonshine fast local STT",
        )
        self._lock = threading.Lock()
        self._model: Any = None

    def probe(self) -> EngineProbeResult:
        snap, reason = resolve_hf_snapshot(self.capability.model_id)
        if snap is None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="stt",
                model_id=self.capability.model_id,
                available=False,
                reason=reason,
                sample_rate=16000,
            )
        has_mlx_cfg = (snap / "config.json").exists()
        if has_mlx_cfg and importlib.util.find_spec("mlx_audio") is not None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="stt",
                model_id=self.capability.model_id,
                available=True,
                reason=f"mlx_cached:{snap.name}",
                sample_rate=16000,
            )
        if (snap / "onnx").is_dir() and importlib.util.find_spec("moonshine_onnx") is not None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="stt",
                model_id=self.capability.model_id,
                available=True,
                reason=f"onnx_cached:{snap.name}",
                sample_rate=16000,
            )
        detail = (
            "snapshot_onnx_only_and_moonshine_onnx_not_installed"
            if (snap / "onnx").is_dir()
            else "missing_required_file:config.json"
        )
        return EngineProbeResult(
            name=self.capability.name,
            kind="stt",
            model_id=self.capability.model_id,
            available=False,
            reason=detail,
            sample_rate=16000,
        )

    def transcribe(self, audio_or_path: Any, *, sample_rate: int = 16000) -> TranscriptionResult:
        probe = self.probe()
        if not probe.available:
            raise RuntimeError(f"moonshine_unavailable:{probe.reason}")
        t0 = time.monotonic()
        wav_path, cleanup = _write_temp_wav(audio_or_path, sample_rate)
        try:
            if probe.reason.startswith("mlx_cached"):
                with self._lock:
                    if self._model is None:
                        from mlx_audio.stt.utils import load_model

                        self._model = _with_offline_hf(load_model, self.capability.model_id)
                    res = self._model.generate(wav_path)
                text = str(getattr(res, "text", res) or "").strip()
            else:
                import moonshine_onnx  # type: ignore[import-not-found]

                lines = moonshine_onnx.transcribe(wav_path, "moonshine/base")
                text = " ".join(str(x).strip() for x in lines if x).strip()
            return TranscriptionResult(
                engine=self.capability.name,
                model_id=self.capability.model_id,
                text=text,
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )
        finally:
            if cleanup:
                try:
                    os.unlink(wav_path)
                except OSError:
                    logger.debug("Failed to remove temporary Moonshine wav %s", wav_path)


WHISPER_SAMPLE_RATE = 16000


def _resample_linear(samples: Any, src_rate: int, dst_rate: int) -> Any:
    """Resample mono float32 audio with linear interpolation (numpy only)."""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if int(src_rate) == int(dst_rate) or arr.size == 0:
        return arr
    n_out = max(1, round(arr.size * float(dst_rate) / float(src_rate)))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, arr).astype(np.float32)


def _prepare_whisper_wav(audio_or_path: Any, sample_rate: int) -> tuple[str, bool]:
    """Return (16 kHz wav path, should_unlink) for Whisper, resampling 24 kHz TTS audio etc."""
    import numpy as np
    import soundfile as sf

    if isinstance(audio_or_path, (str, Path)):
        data, file_sr = sf.read(str(audio_or_path), dtype="float32", always_2d=True)
        arr = data.mean(axis=1).astype(np.float32)
        src_sr = int(file_sr)
        if src_sr == WHISPER_SAMPLE_RATE and data.shape[1] == 1:
            return str(audio_or_path), False
    else:
        arr = np.asarray(audio_or_path, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        arr = arr.reshape(-1)
        src_sr = int(sample_rate)
    if src_sr <= 0:
        raise ValueError(f"invalid_sample_rate:{src_sr}")
    arr = _resample_linear(arr, src_sr, WHISPER_SAMPLE_RATE)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tmp_path = tf.name
    sf.write(tmp_path, arr, WHISPER_SAMPLE_RATE)
    return tmp_path, True


class WhisperFallbackSttAdapter:
    """Metal/CPU fallback STT adapter backed by pywhispercpp."""

    def __init__(self, model_name: str = "base.en") -> None:
        self.capability = EngineCapability(
            name="whisper",
            kind="stt",
            model_id=model_name,
            streaming=False,
            local_only=True,
            sample_rate=16000,
            notes="pywhispercpp local Metal/CPU fallback STT",
        )
        self._lock = threading.Lock()
        self._model: Any = None

    def _find_cached_ggml(self) -> Path | None:
        roots = [
            Path.home() / "Library/Application Support/pywhispercpp/models",
            Path.home() / ".cache/whisper",
            Path.home() / ".jaeger/models/whisper",
        ]
        target = f"ggml-{self.capability.model_id}.bin"
        for root in roots:
            if (root / target).is_file():
                return root / target
            if root.is_dir():
                for cand in sorted(root.glob("ggml-*.bin")):
                    if cand.is_file():
                        return cand
        return None

    def probe(self) -> EngineProbeResult:
        if importlib.util.find_spec("pywhispercpp") is None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="stt",
                model_id=self.capability.model_id,
                available=False,
                reason="pywhispercpp_not_installed",
                sample_rate=16000,
            )
        ggml = self._find_cached_ggml()
        if ggml is None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="stt",
                model_id=self.capability.model_id,
                available=False,
                reason=f"ggml_model_not_cached:{self.capability.model_id}",
                sample_rate=16000,
            )
        return EngineProbeResult(
            name=self.capability.name,
            kind="stt",
            model_id=str(ggml.name),
            available=True,
            reason=f"cached:{ggml.name}",
            sample_rate=16000,
        )

    def transcribe(self, audio_or_path: Any, *, sample_rate: int = 16000) -> TranscriptionResult:
        ggml = self._find_cached_ggml()
        if ggml is None:
            raise RuntimeError(f"whisper_model_not_cached:{self.capability.model_id}")
        t0 = time.monotonic()
        wav_path, cleanup = "", False
        try:
            wav_path, cleanup = _prepare_whisper_wav(audio_or_path, sample_rate)
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            logger.warning("Whisper input preparation failed: %s", exc)
            raise RuntimeError(f"whisper_input_prepare_failed:{exc}") from exc
        try:
            try:
                with self._lock:
                    if self._model is None:
                        from pywhispercpp.model import Model as WhisperModel

                        self._model = WhisperModel(str(ggml), print_realtime=False, print_progress=False)
                    segs = self._model.transcribe(wav_path)
            except (OSError, RuntimeError, ValueError, ImportError):
                raise
            except Exception as exc:  # pywhispercpp raises a bare Exception
                logger.warning("Whisper transcription failed: %s", exc)
                raise RuntimeError(f"whisper_transcribe_failed:{exc}") from exc
            text = " ".join(str(getattr(s, "text", "")).strip() for s in segs).strip()
            return TranscriptionResult(
                engine=self.capability.name,
                model_id=ggml.name,
                text=text,
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )
        finally:
            if cleanup:
                try:
                    os.unlink(wav_path)
                except OSError:
                    logger.debug("Failed to remove temporary Whisper wav %s", wav_path)


class MoshikoS2sAdapter:
    """Kyutai Moshiko MLX Q4 full-duplex speech-to-speech adapter."""

    def __init__(self, model_id: str = "kyutai/moshiko-mlx-q4") -> None:
        self.capability = EngineCapability(
            name="moshiko",
            kind="s2s",
            model_id=model_id,
            streaming=True,
            local_only=True,
            sample_rate=24000,
            notes="Kyutai Moshiko MLX Q4 native full-duplex S2S",
        )
        self._lock = threading.Lock()
        self._model: Any = None

    def probe(self) -> EngineProbeResult:
        if importlib.util.find_spec("mlx_audio") is None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="s2s",
                model_id=self.capability.model_id,
                available=False,
                reason="mlx_audio_not_installed",
                streaming=True,
                sample_rate=24000,
            )
        snap, reason = resolve_hf_snapshot(
            self.capability.model_id,
            required_files=("config.json", "tokenizer_spm_32k_3.model"),
        )
        return EngineProbeResult(
            name=self.capability.name,
            kind="s2s",
            model_id=self.capability.model_id,
            available=snap is not None,
            reason=reason,
            streaming=True,
            sample_rate=24000,
        )

    def converse(self, audio_or_path: Any, *, sample_rate: int = 24000) -> S2sTurnResult:
        probe = self.probe()
        if not probe.available:
            raise RuntimeError(f"moshiko_unavailable:{probe.reason}")
        t0 = time.monotonic()
        wav_path, cleanup = _write_temp_wav(audio_or_path, sample_rate)
        try:
            with self._lock:
                if self._model is None:
                    from mlx_audio.sts.utils import load_model

                    self._model = _with_offline_hf(load_model, self.capability.model_id)
                out = self._model.generate(wav_path)
            return S2sTurnResult(
                engine=self.capability.name,
                model_id=self.capability.model_id,
                text=str(getattr(out, "text", "") or ""),
                audio=getattr(out, "audio", None),
                sample_rate=int(getattr(out, "sample_rate", 24000)),
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )
        finally:
            if cleanup:
                try:
                    os.unlink(wav_path)
                except OSError:
                    logger.debug("Failed to remove temporary Moshiko wav %s", wav_path)


class Lfm3OmniS2sAdapter:
    """LiquidAI LFM3-Omni 2B MLX 4-bit speech-to-speech adapter."""

    def __init__(self, model_id: str = "LiquidAI/LFM3-Omni-2B-MLX-4bit") -> None:
        self.capability = EngineCapability(
            name="lfm3_omni",
            kind="s2s",
            model_id=model_id,
            streaming=True,
            local_only=True,
            sample_rate=24000,
            notes="LiquidAI LFM3-Omni 2B MLX 4-bit S2S",
        )
        self._lock = threading.Lock()
        self._model: Any = None

    def probe(self) -> EngineProbeResult:
        if importlib.util.find_spec("mlx_audio") is None:
            return EngineProbeResult(
                name=self.capability.name,
                kind="s2s",
                model_id=self.capability.model_id,
                available=False,
                reason="mlx_audio_not_installed",
                streaming=True,
                sample_rate=24000,
            )
        snap, reason = resolve_hf_snapshot(self.capability.model_id, required_files=("config.json",))
        return EngineProbeResult(
            name=self.capability.name,
            kind="s2s",
            model_id=self.capability.model_id,
            available=snap is not None,
            reason=reason,
            streaming=True,
            sample_rate=24000,
        )

    def converse(self, audio_or_path: Any, *, sample_rate: int = 24000) -> S2sTurnResult:
        probe = self.probe()
        if not probe.available:
            raise RuntimeError(f"lfm3_omni_unavailable:{probe.reason}")
        snap, _ = resolve_hf_snapshot(self.capability.model_id, required_files=("config.json",))
        if snap is None:
            raise RuntimeError("lfm3_omni_snapshot_missing")
        t0 = time.monotonic()
        wav_path, cleanup = _write_temp_wav(audio_or_path, sample_rate)
        try:
            with self._lock:
                if self._model is None:
                    from mlx_audio.sts.models.lfm3_audio import Model as Lfm3Model

                    self._model = _with_offline_hf(Lfm3Model.from_pretrained, str(snap))
                out = self._model.generate(wav_path)
            return S2sTurnResult(
                engine=self.capability.name,
                model_id=self.capability.model_id,
                text=str(getattr(out, "text", "") or ""),
                audio=getattr(out, "audio", None),
                sample_rate=int(getattr(out, "sample_rate", 24000)),
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )
        finally:
            if cleanup:
                try:
                    os.unlink(wav_path)
                except OSError:
                    logger.debug("Failed to remove temporary LFM3 wav %s", wav_path)


def build_default_voice_registry() -> VoiceEngineRegistry:
    """Build the default Mac Studio MLX-first live-voice engine registry."""
    reg = VoiceEngineRegistry(
        tts_preference=("kokoro", "chatterbox_turbo", "qwen3_tts"),
        stt_preference=("parakeet", "moonshine", "whisper"),
        s2s_preference=("moshiko", "lfm3_omni"),
    )
    reg.register_tts(KokoroTtsAdapter())
    reg.register_tts(ChatterboxTurboTtsAdapter())
    reg.register_tts(Qwen3TtsAdapter())
    reg.register_stt(ParakeetSttAdapter())
    reg.register_stt(MoonshineSttAdapter())
    reg.register_stt(WhisperFallbackSttAdapter())
    reg.register_s2s(MoshikoS2sAdapter())
    reg.register_s2s(Lfm3OmniS2sAdapter())
    return reg


__all__ = [
    "ChatterboxTurboTtsAdapter",
    "KokoroTtsAdapter",
    "Lfm3OmniS2sAdapter",
    "MoonshineSttAdapter",
    "MoshikoS2sAdapter",
    "ParakeetSttAdapter",
    "Qwen3TtsAdapter",
    "WhisperFallbackSttAdapter",
    "build_default_voice_registry",
    "resolve_hf_snapshot",
]

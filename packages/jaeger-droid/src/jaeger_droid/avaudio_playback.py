"""PCM playback, barge-in cutoff, and microphone VAD block processing mixin for NativeFullDuplexAudio."""

from __future__ import annotations

import logging
import math
import queue
import time
from typing import Any, Callable

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

from .avaudio_guards import _resample_linear
from .sensory_gate import VETO

logger = logging.getLogger(__name__)


class NativeDuplexPlaybackMixin:
    """Mixin providing audio playback, chime/earcon synthesis, and mic block VAD processing."""

    def play_pcm16(self, pcm_bytes: bytes, *, sample_rate: int = 24000) -> None:
        """Queue signed 16-bit mono PCM for immediate non-blocking AVAudioPlayerNode playback."""
        if not self._running or not pcm_bytes:
            return
        arr = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
        if sample_rate != self.playback_rate:
            arr = _resample_linear(arr, float(sample_rate), float(self.playback_rate))
        dur_s = float(arr.size) / float(max(1, self.playback_rate))
        now_m = time.monotonic()
        with self._lock:
            if not self._playing and self._queued_buffers == 0:
                self._tts_started_at = now_m
            self._play_deadline_mono = max(now_m, self._play_deadline_mono) + dur_s + self._playback_stuck_grace_s
            self._playing = True
            self._play_q.put_nowait((self._play_epoch, arr))

    def play_wake_chime(self) -> None:
        """Play a warm, organic rising harmonic swell (Her OS1 inspired) via AVAudioPlayerNode."""
        if not self._running:
            return
        sr = self.playback_rate
        dur_s = 0.95
        n = max(1, int(sr * dur_s))
        t = np.arange(n, dtype=np.float32) / float(sr)
        # Gentle logarithmic swell in -> soft open tail out
        attack = max(1, int(sr * 0.42))
        release = max(1, int(sr * 0.38))
        sustain = max(0, n - attack - release)
        env = np.concatenate([
            np.maximum(0.0, np.sin(np.linspace(0.0, math.pi * 0.5, attack, dtype=np.float32))) ** 1.6,
            np.ones(sustain, dtype=np.float32),
            np.maximum(0.0, np.cos(np.linspace(0.0, math.pi * 0.5, release, dtype=np.float32))) ** 1.8,
        ])[:n]
        # Subtle upward pitch bloom into a warm Fmaj9 chord (F3, C4, E4, G4, A4)
        glide = 1.0 - 0.018 * np.exp(-t * 4.5)
        phase_base = np.cumsum(glide, dtype=np.float64) / float(sr)
        wave = (
            0.34 * np.sin(2.0 * math.pi * 174.61 * phase_base)
            + 0.28 * np.sin(2.0 * math.pi * 261.63 * phase_base)
            + 0.22 * np.sin(2.0 * math.pi * 329.63 * phase_base)
            + 0.14 * np.sin(2.0 * math.pi * 392.00 * phase_base)
            + 0.10 * np.sin(2.0 * math.pi * 440.00 * phase_base)
        ).astype(np.float32)
        swell = 0.16 * env * wave
        pcm = (np.clip(swell, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        self.play_pcm16(pcm, sample_rate=sr)

    def play_thinking_earcon(self) -> None:
        """Play a subtle 95 ms harmonic confirmation pulse when a live voice turn invokes a tool."""
        if not self._running:
            return
        sr = self.playback_rate
        dur_s = 0.095
        n = max(1, int(sr * dur_s))
        half = n // 2
        env = np.maximum(0.0, np.sin(np.linspace(0.0, math.pi, n, dtype=np.float32))) ** 1.4
        f = np.where(np.arange(n) < half, 523.25, 659.25).astype(np.float32)
        phase = np.cumsum(f, dtype=np.float64) / float(sr)
        wave = (0.7 * np.sin(2.0 * math.pi * phase) + 0.3 * np.sin(4.0 * math.pi * phase)).astype(np.float32)
        tone = 0.065 * env * wave
        pcm = (np.clip(tone, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        self.play_pcm16(pcm, sample_rate=sr)

    def interrupt_playback(self) -> float:
        """Invalidate playback and wake its worker. Never stop the node on a Core Audio tap thread."""
        t0 = time.monotonic()
        with self._lock:
            self._play_epoch += 1
            while not self._play_q.empty():
                try:
                    self._play_q.get_nowait()
                except queue.Empty:
                    break
            self._queued_buffers = 0
            self._playing = False
            self._playback_ended_at = t0
            self._play_deadline_mono = 0.0
            if self._player is not None and self._running:
                self._pending_player_stop = t0
                self._play_q.put_nowait(None)
        return round((time.monotonic() - t0) * 1000.0, 2)

    def _apply_player_stop(self) -> None:
        with self._lock:
            requested, self._pending_player_stop = self._pending_player_stop, None
            player = self._player
        if requested is None or player is None or not self._running:
            return
        try:
            player.stop()
            self.last_interrupt_ms = round((time.monotonic() - requested) * 1000.0, 2)
            player.play()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception in avaudio_playback", exc_info=True)
            self.last_error = f"AVAudioPlayerNode stop failed: {exc}"

    def _playback_loop(self) -> None:
        import AVFoundation as av  # type: ignore

        while not self._stop_ev.is_set():
            try:
                item = self._play_q.get(timeout=0.08)
            except queue.Empty:
                logger.debug("Handled exception in avaudio_playback", exc_info=True)
                continue
            self._apply_player_stop()
            if item is None:
                continue
            epoch, chunk = item
            if chunk.size == 0:
                continue
            with self._lock:
                player = self._player
                fmt = self._play_fmt
            if player is None or fmt is None or not self._running:
                continue
            # Schedule in ~120 ms slices so barge-in stop is crisp even on multi-second replies
            slice_len = max(960, int(self.playback_rate * 0.12))
            for start in range(0, chunk.size, slice_len):
                with self._lock:
                    if epoch != self._play_epoch or self._stop_ev.is_set():
                        break
                piece = chunk[start : start + slice_len]
                n = int(piece.size)
                pcm_buf = av.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(fmt, n)
                if pcm_buf is None:
                    continue
                pcm_buf.setFrameLength_(n)
                floats = pcm_buf.floatChannelData()
                floats[0][0:n] = piece.tolist()
                with self._lock:
                    if epoch != self._play_epoch:
                        break
                    self._queued_buffers += 1
                    self._playing = True

                def _done(_cb_type: Any, expected_epoch: int = epoch, _buf: Any = pcm_buf) -> None:
                    with self._lock:
                        try:
                            self._pending_cbs.remove(_done)
                        except ValueError:
                            logger.debug("Suppressed exception in avaudio_playback", exc_info=True)
                        if expected_epoch == self._play_epoch:
                            self._queued_buffers = max(0, self._queued_buffers - 1)
                            if self._queued_buffers == 0 and self._play_q.empty():
                                self._playing = False
                                self._playback_ended_at = time.monotonic()

                with self._lock:
                    self._pending_cbs.append(_done)
                try:
                    player.scheduleBuffer_completionCallbackType_completionHandler_(
                        pcm_buf,
                        av.AVAudioPlayerNodeCompletionDataRendered,
                        _done,
                    )
                except Exception:  # noqa: BLE001
                    with self._lock:
                        try:
                            self._pending_cbs.remove(_done)
                        except ValueError:
                            logger.debug("Suppressed exception in avaudio_playback", exc_info=True)
                        self._queued_buffers = max(0, self._queued_buffers - 1)

    def _on_input_buffer(self, buffer: Any) -> None:
        self._last_input_cb_at = time.monotonic()
        self._input_callbacks += 1
        n_frames = int(buffer.frameLength())
        if n_frames <= 0:
            return
        floats = buffer.floatChannelData()
        if floats is None:
            return
        if self._hw_channels == 1 or self._vp_active:
            # VoiceProcessingIO outputs echo-cancelled mono speech on channel 0 (aux/ref on extra channels)
            mono = np.array(floats[0][0:n_frames], dtype=np.float32)
        else:
            acc = np.zeros(n_frames, dtype=np.float32)
            for ch in range(self._hw_channels):
                acc += np.array(floats[ch][0:n_frames], dtype=np.float32)
            mono = acc / float(self._hw_channels)
        resampled = _resample_linear(mono, self._hw_rate, float(self.sample_rate))
        combined = np.concatenate([self._carry, resampled]) if self._carry.size else resampled
        bs = self.block_samples
        offset = 0
        while combined.size - offset >= bs:
            block = combined[offset : offset + bs]
            self.process_mic_block(block)
            offset += bs
        self._carry = combined[offset:].copy()

    def process_mic_block(self, block: np.ndarray, *, now: float | None = None) -> None:
        """Process one 16 kHz mono float32 block (also callable directly in unit tests)."""
        ts = time.monotonic() if now is None else float(now)
        if not self.mode_gate.accepts_capture():
            return
        health = self.surprise_gate.inspect_audio(block)
        if health.state == VETO:
            self.mic_vetoes += 1
            return

        rms = float(np.sqrt(np.mean(block * block)))
        self.last_rms = round(rms, 5)
        speech_classified = self._speech_vad.is_speech(block)
        speaking_now = self.is_playing
        # CRITICAL ANTI-SELF-LOOP GUARD: When live hardware Apple VoiceProcessingIO AEC is NOT active
        # (e.g. split audio routing playing TTS out of Mac Studio Speakers into an open desk mic),
        # suppress mic capture during playback + a 750 ms room-reverb cooldown so Jaeger NEVER hears
        # its own speakers, self-barges, transcribes its own TTS, and messages itself in a loop.
        no_aec_live = (self._running or self._split_audio_routing) and not self._vp_active
        if no_aec_live:
            in_reverb_tail = self._playback_ended_at > 0.0 and (ts - self._playback_ended_at) < self.no_aec_cooldown_s
            if speaking_now or in_reverb_tail:
                self._barge_loud_ms = 0.0
                self._pre_roll.clear()
                if self._in_speech:
                    self._speech_chunks = []
                    self._in_speech = False
                    self._speech_ms = 0.0
                    self._silence_ms = 0.0
                    self._set_vad_state("listening")
                return

        in_start_grace = speaking_now and (ts - self._tts_started_at) < self.tts_start_grace_s
        base_thresh = max(self.vad_threshold, self._noise_floor * 3.0)
        barge_thresh = max(self.vad_threshold * 3.2, self._noise_floor * 4.2)
        thresh = barge_thresh if speaking_now else base_thresh

        if not self._in_speech:
            self._pre_roll.append(block.copy())
            if not speaking_now and rms < base_thresh:
                self._noise_floor = 0.96 * self._noise_floor + 0.04 * max(0.0008, rms)
            if rms >= thresh:
                # Reject steady non-speech room/fan/TV rumble when the local speech classifier says non-speech
                if not speaking_now and not speech_classified and rms < (thresh * 3.0):
                    self.vad_non_speech_drops += 1
                    self._barge_loud_ms = 0.0
                    return
                if speaking_now:
                    if in_start_grace:
                        return
                    self._barge_loud_ms += self.block_ms
                    if self._barge_loud_ms < self.barge_in_ms:
                        return
                    # Sustained voice over playback -> immediate full-duplex barge-in!
                    self._barge_loud_ms = 0.0
                    self.barge_in_count += 1
                    self.interrupt_playback()
                    if self._on_barge_in is not None:
                        try:
                            self._on_barge_in()
                        except Exception:  # noqa: BLE001
                            logger.debug("Suppressed exception", exc_info=True)
                self._in_speech = True
                self._endpoint_revision += 1
                self._endpoint_sent = False
                self._speech_ms = self.block_ms
                self._silence_ms = 0.0
                self._effective_hangover_ms = float(self.silence_hangover_ms)
                self._last_partial_at = ts
                self._speech_chunks = list(self._pre_roll)
                self._speech_chunks.append(block.copy())
                self._set_vad_state("hearing")
            else:
                self._barge_loud_ms = 0.0
            return

        # Currently inside an active user utterance
        self._speech_chunks.append(block.copy())
        self._speech_ms += self.block_ms
        if rms >= base_thresh * 0.8:
            if self._silence_ms:
                self._endpoint_revision += 1
                self._endpoint_sent = False
            self._silence_ms = 0.0
            if self._on_partial is not None and (ts - self._last_partial_at) >= self.partial_interval_s:
                self._last_partial_at = ts
                self._emit_pcm(self._on_partial, self._speech_chunks)
        else:
            self._silence_ms += self.block_ms
            probe = self._on_endpoint_probe
            if probe is not None and self._silence_ms >= self.endpoint_probe_ms and not self._endpoint_sent:
                self._endpoint_sent = True
                revision, silence = self._endpoint_revision, self._silence_ms
                blocks = max(1, math.ceil(8000 / self.block_ms))
                self._emit_pcm(lambda pcm, fn=probe, rev=revision, sil=silence: fn(pcm, rev, sil),
                               self._speech_chunks[-blocks:])

        endpoint_done = self._silence_ms >= self.endpoint_probe_ms and self._endpoint_result == (self._endpoint_revision, True)
        if endpoint_done or self._silence_ms >= self._effective_hangover_ms or self._speech_ms >= self.max_speech_ms:
            chunks = self._speech_chunks
            dur_ms = self._speech_ms
            self._speech_chunks = []
            self._in_speech = False
            self._speech_ms = 0.0
            self._silence_ms = 0.0
            self._effective_hangover_ms = float(self.silence_hangover_ms)
            self._set_vad_state("listening")
            if dur_ms >= self.min_speech_ms and self._on_utterance is not None:
                self.utterances_emitted += 1
                self._emit_pcm(self._on_utterance, chunks)

    def extend_silence_hangover(self, target_ms: int = 1350) -> None:
        """Temporarily extend silence hangover for the active utterance (semantic_vad pause grace)."""
        if self._in_speech:
            self._effective_hangover_ms = max(self._effective_hangover_ms, float(target_ms))

    def report_endpoint(self, revision: int, complete: bool) -> None:
        """Publish a worker decision; only the audio callback mutates the utterance."""
        self._endpoint_result = (revision, complete)

    @staticmethod
    def _emit_pcm(cb: Callable[[bytes], None], chunks: list[np.ndarray]) -> None:
        if not chunks:
            return
        merged = np.concatenate(chunks)
        pcm16 = (np.clip(merged, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        try:
            cb(pcm16)
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    def _set_vad_state(self, state: str) -> None:
        if state != self._vad_state:
            self._vad_state = state
            if self._on_vad_state is not None:
                try:
                    self._on_vad_state(state)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)


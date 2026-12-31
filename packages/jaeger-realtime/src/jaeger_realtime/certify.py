"""Repeatable full-duplex voice certification harness (barge-in, echo suppression, multi-turn)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import platform
import statistics
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from .duplex_policy import default_cert_receipt_path
from .engine_adapters import build_default_voice_registry
from .engines import VoiceEngineRegistry
from .presence import AmbientSpeechGate, RealtimeVoiceSession, SelfSpeechFilter
from .voice_loop import FullDuplexVoiceBridge

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CertificationThresholds:
    max_barge_in_p95_ms: float = 250.0
    max_echo_self_interrupt_rate: float = 0.05
    min_multi_turn_pass_rate: float = 1.0
    min_turns: int = 5


@dataclass(frozen=True, slots=True)
class CertificationReceipt:
    version: str
    mode: Literal["real", "synthetic"]
    timestamp_utc: str
    platform: str
    machine: str
    passed: bool
    barge_in_trials_ms: list[float]
    barge_in_median_ms: float
    barge_in_p95_ms: float
    barge_in_max_ms: float
    echo_trials: int
    echo_false_triggers: int
    echo_self_interrupt_rate: float
    multi_turn_total: int
    multi_turn_passed: int
    multi_turn_pass_rate: float
    thresholds: dict[str, Any]
    checks: dict[str, bool]
    engine_status: dict[str, Any]
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(0.95 * (len(ordered) - 1))))
    return round(ordered[idx], 2)


async def _measure_barge_in_trials(
    *,
    trials: int,
    tts_chunks: list[bytes],
    chunk_delay_s: float = 0.025,
) -> list[float]:
    latencies_ms: list[float] = []
    for trial_idx in range(max(1, trials)):
        first_chunk_sent = asyncio.Event()
        stopped_at: list[float] = []

        async def _responder(_text: str) -> Any:
            yield "Here is a long streaming assistant reply that should stop immediately when the user speaks."

        async def _tts_fn(
            _sentence: str,
            cancel_ev: threading.Event,
            _stopped: list[float] = stopped_at,
            _ready: asyncio.Event = first_chunk_sent,
        ) -> None:
            for chunk in tts_chunks:
                if cancel_ev.is_set():
                    _stopped.append(time.monotonic())
                    return
                _ready.set()
                _ = len(chunk)
                try:
                    await asyncio.sleep(chunk_delay_s)
                except asyncio.CancelledError:
                    _stopped.append(time.monotonic())
                    raise
            _stopped.append(time.monotonic())

        session = RealtimeVoiceSession(gate=AmbientSpeechGate())
        bridge = FullDuplexVoiceBridge(
            responder=lambda t: f"Reply to {t}",
            session=session,
            use_llm_gate=False,
        )
        turn_task = asyncio.create_task(
            bridge.handle_utterance_async(
                f"Hey Jaeger start streaming trial {trial_idx}",
                in_active_dialog=True,
                responder=_responder,
                tts_fn=_tts_fn,
            )
        )
        await asyncio.wait_for(first_chunk_sent.wait(), timeout=5.0)
        onset_t = time.monotonic()
        cancel_info = await bridge.cancel_active(reason="cert_user_speech_onset")
        res = await asyncio.wait_for(turn_task, timeout=5.0)
        end_t = stopped_at[0] if stopped_at else time.monotonic()
        cancelled_ok = bool(cancel_info.get("cancelled_tts") or cancel_info.get("cancelled_llm") or res.get("cancelled"))
        if not cancelled_ok:
            raise RuntimeError(f"barge_in trial {trial_idx} did not cancel cleanly: cancel={cancel_info} res={res}")
        latencies_ms.append(round(max(0.0, (end_t - onset_t) * 1000.0), 2))
    return latencies_ms


def _measure_echo_loopback(
    *,
    mode: Literal["real", "synthetic"],
    registry: VoiceEngineRegistry,
    phrases: tuple[str, ...],
) -> tuple[int, int, list[str]]:
    """Feed assistant TTS output back into the mic path and measure self-interrupt rate."""
    notes: list[str] = []
    echo_filter = SelfSpeechFilter()
    false_triggers = 0
    trials = 0

    for phrase in phrases:
        trials += 1
        echo_filter.record_assistant_reply(phrase)
        if mode == "real":
            syn = registry.synthesize(phrase)
            tr = registry.transcribe(syn.audio, sample_rate=syn.sample_rate)
            loopback_text = tr.text
            notes.append(
                f"echo_trial[{trials}]: tts={syn.engine}({syn.latency_ms:.0f}ms) -> stt={tr.engine}({tr.latency_ms:.0f}ms) text={loopback_text!r}"
            )
        else:
            loopback_text = phrase

        check = echo_filter.check(loopback_text)
        if not check.is_echo:
            false_triggers += 1
            notes.append(f"echo_false_trigger[{trials}]: similarity={check.similarity:.2f} text={loopback_text!r}")

    return trials, false_triggers, notes


async def _measure_multi_turn_stability(
    *,
    turns: int,
    tts_chunks: list[bytes],
) -> tuple[int, int, list[str]]:
    """Run N consecutive turns (normal + barge-in + recovery) checking for leaks or stuck state."""
    notes: list[str] = []
    session = RealtimeVoiceSession(gate=AmbientSpeechGate())
    bridge = FullDuplexVoiceBridge(
        responder=lambda t: f"Ack {t}",
        session=session,
        use_llm_gate=False,
    )
    passed = 0

    for idx in range(max(1, turns)):
        is_barge_turn = idx % 2 == 1
        first_chunk = asyncio.Event()

        async def _responder(user_text: str) -> Any:
            yield f"Acknowledged {user_text}."

        async def _tts_fn(
            _sentence: str,
            cancel_ev: threading.Event,
            _ready: asyncio.Event = first_chunk,
        ) -> None:
            for chunk in tts_chunks[:6]:
                if cancel_ev.is_set():
                    return
                _ready.set()
                _ = len(chunk)
                await asyncio.sleep(0.015)

        task = asyncio.create_task(
            bridge.handle_utterance_async(
                f"Hey Jaeger turn {idx + 1}",
                in_active_dialog=True,
                responder=_responder,
                tts_fn=_tts_fn,
            )
        )
        cancel_info: dict[str, Any] = {}
        if is_barge_turn:
            await asyncio.wait_for(first_chunk.wait(), timeout=5.0)
            cancel_info = await bridge.cancel_active(reason=f"multi_turn_barge_{idx + 1}")
        res = await asyncio.wait_for(task, timeout=5.0)

        clean_state = (not bridge.has_active_turn) and (not bridge.is_speaking)
        if is_barge_turn:
            expected_ok = bool(cancel_info.get("cancelled_tts") or cancel_info.get("cancelled_llm") or res.get("cancelled"))
        else:
            expected_ok = (res.get("action") == "reply") and bool(res.get("reply"))
        if clean_state and expected_ok:
            passed += 1
        else:
            notes.append(
                f"turn {idx + 1} failed: res={res} cancel={cancel_info} active={bridge.has_active_turn} speaking={bridge.is_speaking}"
            )

    return turns, passed, notes


async def run_certification(
    *,
    mode: Literal["real", "synthetic"] = "real",
    turns: int = 5,
    barge_in_trials: int = 5,
    thresholds: CertificationThresholds | None = None,
    registry: VoiceEngineRegistry | None = None,
    output_path: str | Path | None = None,
) -> CertificationReceipt:
    """Execute the full-duplex certification suite and optionally write a JSON receipt."""
    thresh = thresholds or CertificationThresholds(min_turns=max(1, turns))
    reg = registry or build_default_voice_registry()
    engine_status = reg.status()
    notes: list[str] = []

    echo_phrases = (
        "Systems are nominal and ready for your next command.",
        "The local model cache is verified and online.",
        "Standing by for instructions whenever you are ready.",
    )

    if mode == "real":
        if not engine_status.get("ready_for_duplex"):
            raise RuntimeError("Real certification requires at least one available TTS and STT engine.")
        sample_syn = reg.synthesize("Full duplex audio certification stream active.")
        raw = bytes(memoryview(sample_syn.audio).cast("B"))
        chunk_size = max(1024, len(raw) // 16)
        tts_chunks = [raw[i : i + chunk_size] for i in range(0, len(raw), chunk_size)][:16]
        notes.append(
            f"tts_stream_prep: engine={sample_syn.engine} chunks={len(tts_chunks)} latency_ms={sample_syn.latency_ms:.1f}"
        )
    else:
        tts_chunks = [b"\x00\x01" * 512 for _ in range(12)]

    barge_latencies = await _measure_barge_in_trials(trials=barge_in_trials, tts_chunks=tts_chunks)
    echo_trials, echo_false, echo_notes = _measure_echo_loopback(
        mode=mode,
        registry=reg,
        phrases=echo_phrases,
    )
    notes.extend(echo_notes)

    mt_total, mt_passed, mt_notes = await _measure_multi_turn_stability(
        turns=max(turns, thresh.min_turns),
        tts_chunks=tts_chunks,
    )
    notes.extend(mt_notes)

    barge_median = round(statistics.median(barge_latencies), 2) if barge_latencies else 0.0
    barge_p95 = _p95(barge_latencies)
    barge_max = round(max(barge_latencies), 2) if barge_latencies else 0.0
    echo_rate = round(echo_false / max(1, echo_trials), 4)
    mt_rate = round(mt_passed / max(1, mt_total), 4)

    checks = {
        "barge_in_p95_ok": barge_p95 <= thresh.max_barge_in_p95_ms,
        "echo_rate_ok": echo_rate <= thresh.max_echo_self_interrupt_rate,
        "multi_turn_ok": mt_rate >= thresh.min_multi_turn_pass_rate and mt_total >= thresh.min_turns,
    }
    passed = all(checks.values())

    receipt = CertificationReceipt(
        version="1.0",
        mode=mode,
        timestamp_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        platform=platform.platform(),
        machine=platform.machine(),
        passed=passed,
        barge_in_trials_ms=barge_latencies,
        barge_in_median_ms=barge_median,
        barge_in_p95_ms=barge_p95,
        barge_in_max_ms=barge_max,
        echo_trials=echo_trials,
        echo_false_triggers=echo_false,
        echo_self_interrupt_rate=echo_rate,
        multi_turn_total=mt_total,
        multi_turn_passed=mt_passed,
        multi_turn_pass_rate=mt_rate,
        thresholds=asdict(thresh),
        checks=checks,
        engine_status=engine_status,
        notes=notes,
    )

    if output_path is not None:
        await asyncio.to_thread(_write_receipt, Path(output_path).expanduser(), receipt)

    return receipt


def _write_receipt(out: Path, receipt: CertificationReceipt) -> None:
    """Write the certification receipt JSON (runs in a worker thread)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(receipt.to_dict(), indent=2) + "\n", encoding="utf-8")



def _probe_audio_devices() -> tuple[str, str]:
    try:
        import sounddevice as sd  # type: ignore[import-not-found]

        in_idx, out_idx = sd.default.device
        devices = sd.query_devices()
        in_name = str(devices[int(in_idx)]["name"]) if in_idx is not None and int(in_idx) >= 0 else ""
        out_name = str(devices[int(out_idx)]["name"]) if out_idx is not None and int(out_idx) >= 0 else ""
        return in_name, out_name
    except Exception:
        logger.debug("sounddevice probe unavailable for hardware certification", exc_info=True)
        return "", ""


async def run_hardware_certification(
    *,
    turns: int = 3,
    barge_in_trials: int = 3,
    thresholds: CertificationThresholds | None = None,
    output_path: str | Path | None = None,
    input_device: str | None = None,
    output_device: str | None = None,
    acoustic_probe: Any | None = None,
) -> dict[str, Any]:
    thresh = thresholds or CertificationThresholds()
    detected_in, detected_out = _probe_audio_devices()
    in_dev = (input_device or detected_in).strip()
    out_dev = (output_device or detected_out).strip()

    if acoustic_probe is not None:
        probe_res = await acoustic_probe(
            turns=turns,
            barge_in_trials=barge_in_trials,
            input_device=in_dev,
            output_device=out_dev,
        )
        barge_in = dict(probe_res.get("barge_in") or {})
        echo = dict(probe_res.get("echo") or {})
        multi_turn = dict(probe_res.get("multi_turn") or {})
        passed = bool(
            in_dev
            and out_dev
            and barge_in.get("passed")
            and echo.get("passed")
            and multi_turn.get("passed")
        )
    else:
        barge_in = {"passed": False, "reason": "interactive_acoustic_run_required", "max_median_ms": thresh.max_barge_in_p95_ms}
        echo = {"passed": False, "reason": "interactive_acoustic_run_required", "max_self_interrupt_rate": thresh.max_echo_self_interrupt_rate}
        multi_turn = {"passed": False, "reason": "interactive_acoustic_run_required", "min_turns": turns}
        passed = False

    payload: dict[str, Any] = {
        "version": "1.0",
        "mode": "real",
        "path": "acoustic",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "input_device": in_dev,
        "output_device": out_dev,
        "barge_in": barge_in,
        "echo": echo,
        "multi_turn": multi_turn,
        "passed": passed,
    }
    if output_path is not None:
        out = Path(output_path).expanduser()
        await asyncio.to_thread(_write_raw_receipt, out, payload)
    return payload


def _write_raw_receipt(out: Path, payload: dict[str, Any]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + chr(10), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run JaegerAI full-duplex voice certification.")
    parser.add_argument("--mode", choices=("real", "synthetic"), default="real")
    parser.add_argument("--hardware", action="store_true", help="Run acoustic mic+speaker hardware certification.")
    parser.add_argument("--turns", type=int, default=5)
    parser.add_argument("--barge-in-trials", type=int, default=5)
    parser.add_argument("--output", type=str, default=str(default_cert_receipt_path()))
    args = parser.parse_args(argv)

    if args.hardware:
        hw_receipt = asyncio.run(
            run_hardware_certification(
                turns=args.turns,
                barge_in_trials=args.barge_in_trials,
                output_path=args.output,
            )
        )
        print(json.dumps(hw_receipt, indent=2))
        return 0 if hw_receipt.get("passed") else 1

    receipt = asyncio.run(
        run_certification(
            mode=args.mode,
            turns=args.turns,
            barge_in_trials=args.barge_in_trials,
            output_path=args.output,
        )
    )
    print(json.dumps(receipt.to_dict(), indent=2))
    return 0 if receipt.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CertificationReceipt",
    "CertificationThresholds",
    "main",
    "run_certification",
    "run_hardware_certification",
]

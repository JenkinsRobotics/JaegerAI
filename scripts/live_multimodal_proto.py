"""Isolated, offline Live Multimodal Voice + Gimbal Prototype Launcher & Verifier.

Leaves the production Mac Studio runtime (:33418 / :8798 / ~/.jaeger) completely untouched.
Spawns:
  1. One warm resident Metal llama-server (Gemma 4 E4B GGUF + mmproj) on 127.0.0.1:8091
  2. One isolated Jaeger Gateway on 127.0.0.1:33428 using /tmp/jaeger-live-proto/state
  3. One isolated Nexus Voice + Gimbal server on 127.0.0.1:8788 with Kokoro TTS + CancelScope

Usage:
  python3 -B scripts/live_multimodal_proto.py --verify          # Run offline stage-by-stage acceptance & exit
  python3 -B scripts/live_multimodal_proto.py --serve           # Keep isolated stack running for physical test
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _rss_mb(pid: int | None) -> float | None:
    if not pid:
        return None
    try:
        out = subprocess.check_output(["ps", "-p", str(pid), "-o", "rss="], text=True, timeout=2.0).strip()
        return round(int(out) / 1024.0, 1) if out else None
    except Exception:  # noqa: BLE001
        return None


def _host_memory_snapshot() -> dict:
    try:
        from jaeger_orchestration.sysmon import SystemMonitor
        snap = SystemMonitor().snapshot_payload()
        cur = snap.get("current") or snap
        return {
            "ram_used_gb": cur.get("ram_used_gb"),
            "ram_total_gb": cur.get("ram_total_gb"),
            "swap_used_gb": cur.get("swap_used_gb"),
            "pressure_level": cur.get("pressure_level"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def _json_call(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None, timeout: float = 60.0) -> dict:
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    req = Request(
        url,
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers=hdrs,
        method=method,
    )
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed loopback
        return json.loads(resp.read() or b"{}")


def _resample_24k_to_16k_pcm16(pcm24k: bytes) -> bytes:
    """Linear resample signed 16-bit mono PCM from 24 kHz (Kokoro) to 16 kHz (Whisper STT)."""
    count = len(pcm24k) // 2
    if count < 2:
        return b""
    samples = struct.unpack(f"<{count}h", pcm24k[: count * 2])
    out_len = max(1, int(count * 16000 / 24000))
    out: list[int] = []
    ratio = (count - 1) / max(1, out_len - 1)
    for i in range(out_len):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        s0 = samples[idx]
        s1 = samples[min(idx + 1, count - 1)]
        val = int(round(s0 + (s1 - s0) * frac))
        out.append(max(-32768, min(32767, val)))
    return struct.pack(f"<{len(out)}h", *out)


def run_isolated_prototype(
    *,
    state_root: Path,
    llama_port: int = 8091,
    gateway_port: int = 33428,
    nexus_port: int = 8788,
    verify_only: bool = True,
    with_voice_worker: bool = True,
    skip_verify: bool = False,
) -> dict:
    state_root = state_root.resolve()
    state_root.mkdir(parents=True, exist_ok=True)
    gw_state = (Path(tempfile.mkdtemp(prefix="verify-state-", dir=state_root))
                if verify_only else state_root / "serve-state")
    os.environ["JAEGER_STATE_DIR"] = str(gw_state)
    os.environ["JAEGER_HOME"] = str(gw_state)
    os.environ["JAEGER_AUDIO_TAP_BIN"] = str(state_root / "bin" / "jaeger-audio-tap")
    # Point isolated Nexus screen to the isolated bundle before importing serve.py
    isolated_dist = Path(os.environ.get("JAEGER_NEXUS_SCREEN") or state_root / "nexus-dist").resolve()
    if not isolated_dist.is_relative_to(state_root):
        raise ValueError("The prototype UI bundle must be inside its isolated state root")
    if isolated_dist.is_dir():
        os.environ["JAEGER_NEXUS_SCREEN"] = str(isolated_dist)

    from aiohttp import web
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_models.llama_server import (
        WarmLlamaServer,
        WarmLlamaServerModel,
        default_gemma4_paths,
        default_llama_server_bin,
    )
    from jaeger_ai.interfaces.nexus import faces, gateway as nx_gw, serve as nx_serve, shell as nx_shell, voice as nx_voice

    workspace = state_root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    log_dir = state_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    llama_bin = default_llama_server_bin()
    model_gguf, mmproj_gguf = default_gemma4_paths()
    if llama_bin is None or model_gguf is None:
        raise FileNotFoundError(f"Missing local llama-server ({llama_bin}) or Gemma 4 E4B GGUF ({model_gguf})")

    print(f"[proto] Starting warm resident llama-server on 127.0.0.1:{llama_port} (Gemma 4 E4B + mmproj)...", flush=True)
    llama = WarmLlamaServer(
        model_path=model_gguf,
        mmproj_path=mmproj_gguf,
        binary=llama_bin,
        port=llama_port,
        ctx_size=20480,
        n_gpu_layers=99,
        parallel=2,
        reasoning="off",
        log_path=log_dir / "llama-server.log",
    )
    llama_health = llama.start(wait_timeout_s=90.0)
    print(f"[proto] llama-server READY in {llama_health.get('startup_s')}s · RSS={llama_health.get('rss_mb')} MB · multimodal={llama_health.get('multimodal')}", flush=True)

    rt = None
    gw_stop = threading.Event()
    gw_thread = None
    voice_worker = None
    bridge = None
    screen = None

    try:
        warm_model = WarmLlamaServerModel(
            base_url=llama.base_url,
            model_id="gemma-4-e4b-local",
            context_window=10240,
            chat_slot=0,
            vision_slot=1,
        )

        # Launch isolated Gateway on loopback (offline, no production ~/.jaeger touched)
        os.environ["JAEGER_WARM_VISION_URL"] = llama.base_url
        os.environ["JAEGER_DROID_SHARED_CAMERA"] = "1"
        rt = ModularGatewayRuntime(
            state_dir=gw_state,
            workspace=workspace,
            portable_core=False,
        )
        rt.model = warm_model
        try:
            rt.droid.refresh_devices()
        except Exception:  # noqa: BLE001
            pass

        gw_ready = threading.Event()
        gw_loop_holder: list[asyncio.AbstractEventLoop] = []

        def _run_gateway() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            gw_loop_holder.append(loop)

            async def _serve_gw() -> None:
                app = rt.build_app()
                runner = web.AppRunner(app)
                await runner.setup()
                site = web.TCPSite(runner, "127.0.0.1", gateway_port)
                await site.start()
                gw_ready.set()
                while not gw_stop.is_set():
                    await asyncio.sleep(0.15)
                await runner.cleanup()

            try:
                loop.run_until_complete(_serve_gw())
            finally:
                loop.close()

        gw_thread = threading.Thread(target=_run_gateway, name="proto-gateway", daemon=True)
        gw_thread.start()
        if not gw_ready.wait(timeout=15.0):
            raise RuntimeError("Isolated Gateway failed to start")
        print(f"[proto] Isolated Gateway READY on http://127.0.0.1:{gateway_port}", flush=True)

        # Launch isolated Nexus server wired to the isolated Gateway
        gw_client = nx_gw.Gateway(url=f"http://127.0.0.1:{gateway_port}")
        bridge = nx_gw.Bridge(gw_client)
        if with_voice_worker:
            voice_worker = nx_voice.Voice(log=log_dir / "voice-worker.log").start()
            bridge.voice = voice_worker
        bridge.start()
        mon = nx_shell.Monitors(gw_client)
        actions = nx_shell.Actions(gw_client, mon, bridge)
        cfg = {
            "name": "Jaeger",
            "title": "Jaeger AI (Isolated Live Prototype)",
            "suggestions": [
                "What am I holding?",
                "What can you see right now?",
                "Say hello locally",
            ],
            "gateway": gw_client.url,
            "webui": f"http://127.0.0.1:{nexus_port}",
            "faces": faces.faces(),
            "company": "",
        }
        screen = nx_serve.Screen(bridge, actions, cfg, port=nexus_port)
        screen.start()
        print(f"[proto] Isolated Nexus UI READY on {screen.url}", flush=True)

        # Wait briefly for Nexus bridge + Kokoro voice worker to report ready
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            if bridge.ready and (not with_voice_worker or (voice_worker is not None and voice_worker.ready)):
                break
            time.sleep(0.2)
        print(
            f"[proto] Bridge ready={bridge.ready} session={bridge.session} · Voice ready={bool(voice_worker and voice_worker.ready)}",
            flush=True,
        )

        report: dict = {
            "isolated_ports": {"llama_server": llama_port, "gateway": gateway_port, "nexus": nexus_port},
            "llama_server": llama_health,
            "bridge_session": bridge.session,
            "voice_ready": bool(voice_worker and voice_worker.ready),
            "smart_turn_mode": screen.smart_turn._mode,
            "smart_turn_onnx": str(screen.smart_turn._model_path) if screen.smart_turn._model_path else None,
            "stages": {},
        }
        if not skip_verify:
            # ------------------------------------------------------------------
            # Stage 1: Warm local text conversation latency (TTFT + total + TTS)
            # ------------------------------------------------------------------
            t0 = time.monotonic()
            r1_raw = _json_call(
                f"http://127.0.0.1:{gateway_port}/v1/sessions/{bridge.session}/runs",
                method="POST",
                body={"prompt": "Say hello in one short sentence and confirm you are running locally.", "wait": True},
            )
            r1 = r1_raw.get("result") if isinstance(r1_raw.get("result"), dict) else r1_raw
            text_ms = round((time.monotonic() - t0) * 1000.0, 1)
            reply1 = str(r1.get("content") or r1.get("final_text") or r1.get("reply") or "").strip()
            tts_ms = None
            stt_ms = None
            stt_heard = ""
            stt_error = None
            if voice_worker and voice_worker.ready and reply1:
                t_tts = time.monotonic()
                sp = screen.speak(reply1[:240], generation=screen.cancel_scope.generation)
                tts_ms = sp.get("ms") or round((time.monotonic() - t_tts) * 1000.0, 1)
                # Round-trip offline STT proof: synthesize a short known phrase via Kokoro and transcribe via Nexus->Gateway Whisper
                try:
                    probe_sp = screen.speak("What am I holding right now?", generation=screen.cancel_scope.generation)
                    pcm24 = base64.b64decode(probe_sp.get("pcm") or "")
                    pcm16 = _resample_24k_to_16k_pcm16(pcm24)
                    if pcm16:
                        t_stt = time.monotonic()
                        stt_heard = screen.transcribe(base64.b64encode(pcm16).decode("ascii"))
                        stt_ms = round((time.monotonic() - t_stt) * 1000.0, 1)
                except Exception as exc:  # noqa: BLE001
                    stt_error = str(exc)
            # Warm steady-state Turn 1b (measures KV-cached conversational latency)
            t_warm = time.monotonic()
            r1b_raw = _json_call(
                f"http://127.0.0.1:{gateway_port}/v1/sessions/{bridge.session}/runs",
                method="POST",
                body={"prompt": "Reply with just two words: ready now.", "wait": True},
            )
            r1b = r1b_raw.get("result") if isinstance(r1b_raw.get("result"), dict) else r1b_raw
            warm_followup_ms = round((time.monotonic() - t_warm) * 1000.0, 1)
            reply1b = str(r1b.get("content") or r1b.get("final_text") or r1b.get("reply") or "").strip()

            report["stages"]["warm_text_turn"] = {
                "ok": bool(reply1) and bool(stt_heard),
                "cold_prefix_gateway_ms": text_ms,
                "warm_cached_gateway_ms": warm_followup_ms,
                "tts_first_audio_ms": tts_ms,
                "stt_roundtrip_ms": stt_ms,
                "stt_heard": stt_heard,
                "stt_error": stt_error,
                "reply_preview": reply1[:180],
                "warm_followup_reply": reply1b[:120],
            }

            # ------------------------------------------------------------------
            # Stage 2: Spoken barge-in / CancelScope proof (0 stale audio resumed)
            # ------------------------------------------------------------------
            gen_before = screen.cancel_scope.new_response()
            # Trigger barge-in cancel immediately
            t_int = time.monotonic()
            int_res = _json_call(
                f"http://127.0.0.1:{nexus_port}/agent/interrupt",
                method="POST",
                body={},
                headers={"X-Jaeger": "1"},
            )
            cancel_ms = round((time.monotonic() - t_int) * 1000.0, 1)
            # Attempt to synthesize stale speech using old generation -> MUST be dropped!
            stale_res = _json_call(
                f"http://127.0.0.1:{nexus_port}/agent/speak",
                method="POST",
                body={"text": "This canceled sentence must never play.", "generation": gen_before},
                headers={"X-Jaeger": "1"},
            )
            report["stages"]["barge_in_cancellation"] = {
                "ok": bool(stale_res.get("cancelled") is True and stale_res.get("pcm") == ""),
                "gen_before": gen_before,
                "gen_after": int_res.get("generation"),
                "interrupt_rpc_ms": cancel_ms,
                "stale_speech_resumed": bool(stale_res.get("pcm")),
                "stale_drops_recorded": screen.cancel_scope.stale_drops,
            }

            # ------------------------------------------------------------------
            # Stage 3: Gimbal camera on + fresh frame visual question in SAME chat
            # ------------------------------------------------------------------
            wake_res = rt.droid.wake("proto_verify")
            t_cam = time.monotonic()
            vis_res = rt._look_at_droid("What is currently visible in front of the camera? Be concise and honest if dark or unclear.")
            cam_total_ms = round((time.monotonic() - t_cam) * 1000.0, 1)
            # Ask inside the SAME Gateway session so memory/chat continuity is preserved
            t_q = time.monotonic()
            r_vis_raw = _json_call(
                f"http://127.0.0.1:{gateway_port}/v1/sessions/{bridge.session}/runs",
                method="POST",
                body={"prompt": "What am I holding right now? Check your camera.", "wait": True},
            )
            r_vis = r_vis_raw.get("result") if isinstance(r_vis_raw.get("result"), dict) else r_vis_raw
            chat_vis_ms = round((time.monotonic() - t_q) * 1000.0, 1)
            vis_reply = str(r_vis.get("content") or r_vis.get("final_text") or r_vis.get("reply") or "").strip()
            tool_calls_used = [
                str(tc.get("tool") or tc.get("name") or "")
                for tc in (r_vis.get("tool_calls") or [])
                if isinstance(tc, dict)
            ]
            report["stages"]["gimbal_fresh_vision"] = {
                "ok": bool(vis_res.get("observation")) and bool(vis_reply) and ("droid_look" in tool_calls_used),
                "wake_ok": bool(wake_res.get("ok")),
                "direct_capture_ms": vis_res.get("capture_ms"),
                "direct_frame_age_ms": vis_res.get("frame_age_ms"),
                "direct_vision_ms": vis_res.get("vision_ms"),
                "direct_total_ms": cam_total_ms,
                "direct_model": vis_res.get("model"),
                "direct_observation": str(vis_res.get("observation") or "")[:240],
                "same_chat_turn_ms": chat_vis_ms,
                "same_chat_tools": tool_calls_used,
                "same_chat_reply": vis_reply[:240],
                "session_id": bridge.session,
            }

            # Quiet observation proof: keep camera enabled for 2s of silence and verify 0 unsolicited assistant messages
            msgs_before_silence = len(rt.store.list_messages(bridge.session))
            time.sleep(2.0)
            msgs_after_silence = len(rt.store.list_messages(bridge.session))
            report["stages"]["quiet_observation"] = {
                "ok": msgs_after_silence == msgs_before_silence,
                "messages_before_silence": msgs_before_silence,
                "messages_after_2s_silence": msgs_after_silence,
                "unsolicited_replies": msgs_after_silence - msgs_before_silence,
            }
        # ------------------------------------------------------------------
        # Stage 4: Resource & 32 GB Memory Pressure Snapshot
        # ------------------------------------------------------------------
        report["memory"] = {
            "llama_server_rss_mb": _rss_mb(llama.pid),
            "proto_process_rss_mb": _rss_mb(os.getpid()),
            "voice_worker_rss_mb": _rss_mb(voice_worker.proc.pid if voice_worker and voice_worker.proc else None),
            "host": _host_memory_snapshot(),
            "active_heavy_models": 1,
        }

        report_path = state_root / "verification-report.json"
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("\n=== ISOLATED LIVE MULTIMODAL REPORT ===", flush=True)
        print(json.dumps(report, indent=2), flush=True)

        if not verify_only:
            print(f"\n[proto] Ready for physical mic + speaker + gimbal test at: {screen.url}", flush=True)
            print("[proto] Press Ctrl+C to stop isolated prototype (production Gateway/Studio untouched).", flush=True)
            stop_ev = threading.Event()
            signal.signal(signal.SIGINT, lambda *_: stop_ev.set())
            signal.signal(signal.SIGTERM, lambda *_: stop_ev.set())
            while not stop_ev.is_set():
                time.sleep(0.5)
        return report
    finally:
        if screen is not None:
            screen.stop()
        if bridge is not None:
            bridge.close()
        if voice_worker is not None:
            voice_worker.close()
        gw_stop.set()
        if gw_thread is not None:
            gw_thread.join(timeout=5.0)
        if rt is not None:
            rt.close()
        llama.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated Live Multimodal Voice + Gimbal Prototype")
    parser.add_argument("--verify", action="store_true", help="Run stage-by-stage offline acceptance checks and exit")
    parser.add_argument("--serve", action="store_true", help="Run checks and keep isolated Nexus UI live for physical test")
    parser.add_argument("--state-dir", type=Path, default=Path("/tmp/jaeger-live-proto"))
    parser.add_argument("--llama-port", type=int, default=8091)
    parser.add_argument("--gateway-port", type=int, default=33428)
    parser.add_argument("--nexus-port", type=int, default=8788)
    parser.add_argument("--no-voice", action="store_true")
    parser.add_argument("--skip-verify", action="store_true", help="Skip synthetic checks when serving a clean live chat")
    args = parser.parse_args()
    verify_only = not args.serve
    run_isolated_prototype(
        state_root=args.state_dir,
        llama_port=args.llama_port,
        gateway_port=args.gateway_port,
        nexus_port=args.nexus_port,
        verify_only=verify_only,
        with_voice_worker=not args.no_voice,
        skip_verify=bool(args.skip_verify and args.serve),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

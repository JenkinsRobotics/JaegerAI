"""The avatar's voice and hearing: voice_worker.py (Jaeger Agent's SpeechRuntime) in its own process.

JAEGER_VOICE_PYTHON names the Python that has Jaeger Agent 1.2.0 with jaeger-kokoro-tts 0.14.0 and jaeger-whisper-stt.
Unset or unable to load: the avatar stays silent and says why; chat still works.
"""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

WORKER = Path(__file__).with_name('voice_worker.py')


def _default_voice_python() -> str:
    env_py = (os.environ.get('JAEGER_VOICE_PYTHON') or '').strip()
    if env_py:
        return env_py
    venv = Path(os.environ.get('JAEGER_VENV') or Path.home() / '.jaeger/venv').expanduser()
    cand = venv / 'bin/python'
    if cand.is_file():
        return str(cand)
    return sys.executable


class Voice:
    def __init__(
        self,
        python: str | None = None,
        log: Path | None = None,
        *,
        auto_restart: bool = True,
        max_consecutive_crashes: int = 8,
    ):
        self.python = _default_voice_python() if python is None else python
        self.log = log
        self.auto_restart = bool(auto_restart)
        self.max_consecutive_crashes = max(1, int(max_consecutive_crashes))
        self.ready, self.why, self.report = False, 'warming up local neural voice…', {}
        self._ids, self._lock, self._waiting = itertools.count(1), threading.Lock(), {}
        self._stop_ev = threading.Event()
        self.proc = None
        self.restart_count = 0

    def start(self):
        if not self.python:
            self.why = 'no voice: set JAEGER_VOICE_PYTHON to a Python with jaeger-kokoro-tts'
            return self
        self._stop_ev.clear()
        threading.Thread(target=self._run, name='jaeger-voice-supervisor', daemon=True).start()
        return self

    def _wake_all_waiters(self, reason: str) -> None:
        for rid, (ev, out) in list(self._waiting.items()):
            self._waiting.pop(rid, None)
            out.setdefault('error', reason)
            ev.set()

    def _run(self):
        consecutive_crashes = 0
        while not self._stop_ev.is_set():
            started_at = time.monotonic()
            err_fh = None
            try:
                err_fh = open(self.log, 'a') if self.log else None
                proc = subprocess.Popen(
                    [self.python, '-B', str(WORKER)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=err_fh if err_fh is not None else subprocess.DEVNULL,
                    text=True,
                    cwd=str(WORKER.parent),
                    env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
                )
                self.proc = proc
            except OSError as exc:
                if err_fh is not None:
                    err_fh.close()
                self.ready, self.why = False, f'voice worker did not start: {exc}'
                if not self.auto_restart or self._stop_ev.is_set():
                    return
                consecutive_crashes += 1
                if consecutive_crashes > self.max_consecutive_crashes:
                    return
                self._stop_ev.wait(min(8.0, 0.5 * (2 ** min(consecutive_crashes, 4))))
                continue

            try:
                first_line = proc.stdout.readline() if proc.stdout is not None else ''
                first = json.loads(first_line or '{"ready": false, "why": "the voice worker exited"}')
                self.ready, self.why, self.report = bool(first.get('ready')), first.get('why', ''), first.get('report') or {}
                if proc.stdout is not None:
                    for line in proc.stdout:
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue
                        slot = self._waiting.pop(r.get('id'), None)
                        if slot:
                            slot[1].update(r)
                            slot[0].set()
            except Exception as exc:  # noqa: BLE001
                self.why = f'voice worker stream error: {exc}'
            finally:
                self.ready = False
                self._wake_all_waiters('the voice worker restarted')
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=2.0)
                except Exception:  # noqa: BLE001
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
                if err_fh is not None:
                    try:
                        err_fh.close()
                    except Exception:  # noqa: BLE001
                        pass
                self.proc = None

            if self._stop_ev.is_set() or not self.auto_restart:
                self.why = 'the voice worker stopped'
                return

            uptime_s = time.monotonic() - started_at
            if uptime_s >= 30.0:
                consecutive_crashes = 1
            else:
                consecutive_crashes += 1
            if consecutive_crashes > self.max_consecutive_crashes:
                self.why = f'voice worker crashed {consecutive_crashes} times in a row; auto-restart paused'
                return
            backoff = min(8.0, 0.5 * (2 ** min(consecutive_crashes - 1, 4)))
            self.why = f'restarting local voice worker in {backoff:.1f}s…'
            if self._stop_ev.wait(backoff):
                return
            self.restart_count += 1

    def _ask(self, msg: dict, timeout: float = 120) -> dict:
        if not self.ready or self.proc is None or self.proc.stdin is None:
            raise RuntimeError(self.why)
        rid, ev, out = next(self._ids), threading.Event(), {}
        self._waiting[rid] = (ev, out)
        try:
            with self._lock:
                self.proc.stdin.write(json.dumps({**msg, 'id': rid}) + '\n')
                self.proc.stdin.flush()
        except OSError as exc:
            self._waiting.pop(rid, None)
            raise RuntimeError(f'voice worker pipe closed: {exc}') from exc
        if not ev.wait(timeout) or 'error' in out or not out:
            self._waiting.pop(rid, None)
            raise RuntimeError(out.get('error') or 'the voice did not answer')
        return out

    def ping(self, *, timeout: float = 2.0) -> bool:
        try:
            return bool(self._ask({'op': 'ping'}, timeout=timeout).get('ok'))
        except Exception:  # noqa: BLE001
            return False

    def cancel_tts(self) -> dict:
        """Immediately abort queued/in-flight TTS synthesis on barge-in without interrupting STT."""
        if not self.ready:
            return {'ok': False, 'cancelled': False}
        try:
            return self._ask({'op': 'cancel_tts'}, timeout=1.0)
        except Exception:  # noqa: BLE001
            return {'ok': False, 'cancelled': False}

    def say(self, text: str, *, voice: str | None = None, engine: str | None = None, instruct: str | None = None) -> dict:
        """{rate, pcm (b64 int16), marks, engine, voice, ms} synthesized via active local neural TTS."""
        payload: dict = {'op': 'say', 'text': text}
        if voice:
            payload['voice'] = voice
        if engine:
            payload['engine'] = engine
        if instruct:
            payload['instruct'] = instruct
        return self._ask(payload)

    def set_engine(self, engine: str, *, voice: str | None = None, instruct: str | None = None, ref_audio: str | None = None) -> dict:
        """Hot-switch the active local TTS engine without restarting the worker."""
        payload: dict = {'op': 'set_engine', 'engine': engine}
        if voice is not None:
            payload['voice'] = voice
        if instruct is not None:
            payload['instruct'] = instruct
        if ref_audio is not None:
            payload['ref_audio'] = ref_audio
        res = self._ask(payload, timeout=180)
        if isinstance(res.get('voice'), dict):
            self.report = {**self.report, 'voice': res['voice']}
        return res

    def engines(self) -> dict:
        """Return the catalog of wired local TTS engines, cache status, and active selection."""
        res = self._ask({'op': 'engines'}, timeout=15)
        if isinstance(res.get('voice'), dict):
            self.report = {**self.report, 'voice': res['voice']}
        return res

    def sleep(self) -> dict:
        """Release the resident local TTS model from Unified Memory while Droid is asleep."""
        if not self.ready:
            return {'ok': False, 'sleeping': False}
        return self._ask({'op': 'sleep'}, timeout=15)

    def hear(self, pcm_b64: str) -> str:
        return str(self._ask({'op': 'hear', 'pcm': pcm_b64}).get('text') or '')

    def close(self):
        self._stop_ev.set()
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
                proc.wait(5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass


if __name__ == '__main__':   # self-check without a worker: says why it is silent
    v = Voice(python='').start()
    assert not v.ready and 'JAEGER_VOICE_PYTHON' in v.why
    try: v.say('hi'); raise SystemExit('should refuse')
    except RuntimeError: pass
    print('voice self-check ok', file=sys.stderr)

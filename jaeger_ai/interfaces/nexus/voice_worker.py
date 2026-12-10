"""Jaeger AI's multi-engine local neural voice + hearing worker.

Runs in its own persistent process so the active TTS engine and local Whisper STT
stay warm across Read-Aloud and live full-duplex voice turns. Strictly keeps at
most ONE TTS engine resident in memory at a time (Apple Silicon 32 GB budget).

Supported local engines (hot-switchable from Settings without restart):
- ``chatterbox_turbo`` (default): MLX Chatterbox Turbo 8-bit — warm, human cadence (~950 MB, ~0.35x RTF)
- ``qwen3_tts``: MLX Qwen3-TTS 0.6B CustomVoice 8-bit — 9 named voices + style instruct
- ``dia``: MLX Dia 1.6B — expressive conversational dialogue TTS
- ``kokoro``: jaeger-kokoro-tts 24 kHz — ultra-fast low-RAM preset fallback

One JSON line each way:
    in:  {"op": "say", "id": 1, "text": "Hello!", "voice": "ryan", "engine": "qwen3_tts"}
         {"op": "set_engine", "id": 2, "engine": "chatterbox_turbo", "voice": "default"}
         {"op": "engines", "id": 3}
         {"op": "hear", "id": 4, "pcm": "<b64 int16 16kHz>"}
    out first: {"ready": true, "report": {"voice": {...}, "engines": [...]}}
"""
from __future__ import annotations

import base64
import gc
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

_FENCE_RE = re.compile(r'```[\s\S]*?```')
_INLINE_CODE_RE = re.compile(r'`([^`]+)`')
_LINK_RE = re.compile(r'\[([^\]]+)\]\([^)]+\)')
_MD_RE = re.compile(r'[*_~#>]+')
_URL_RE = re.compile(r'https?://\S+')
_SPACE_RE = re.compile(r'\s+')

ENGINE_CATALOG: dict[str, dict[str, Any]] = {
    'chatterbox_turbo': {
        'id': 'chatterbox_turbo',
        'label': 'Chatterbox Turbo (MLX)',
        'summary': 'Warm, natural human prosody · ~950 MB RAM · 3× real-time on Apple Silicon',
        'repo': 'mlx-community/chatterbox-turbo-8bit',
        'default_voice': 'default',
        'voices': [
            {'id': 'default', 'label': 'Natural Companion (Default)', 'gender': 'neutral'},
        ],
        'supports_instruct': False,
        'recommended': True,
    },
    'qwen3_tts': {
        'id': 'qwen3_tts',
        'label': 'Qwen3-TTS CustomVoice (MLX)',
        'summary': '9 natural male/female voices + tone/style direction · ~2.1 GB RAM',
        'repo': 'mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit',
        'default_voice': 'ryan',
        'voices': [
            {'id': 'ryan', 'label': 'Ryan (Warm Male)', 'gender': 'male'},
            {'id': 'aiden', 'label': 'Aiden (Calm Male)', 'gender': 'male'},
            {'id': 'eric', 'label': 'Eric (Direct Male)', 'gender': 'male'},
            {'id': 'dylan', 'label': 'Dylan (Casual Male)', 'gender': 'male'},
            {'id': 'serena', 'label': 'Serena (Warm Female)', 'gender': 'female'},
            {'id': 'vivian', 'label': 'Vivian (Bright Female)', 'gender': 'female'},
            {'id': 'sohee', 'label': 'Sohee (Soft Female)', 'gender': 'female'},
            {'id': 'ono_anna', 'label': 'Anna (Crisp Female)', 'gender': 'female'},
            {'id': 'uncle_fu', 'label': 'Uncle Fu (Deep Male)', 'gender': 'male'},
        ],
        'supports_instruct': True,
        'recommended': False,
    },
    'dia': {
        'id': 'dia',
        'label': 'Dia 1.6B Dialogue (MLX)',
        'summary': 'Expressive dialogue synthesis with natural pauses & reactions · ~3.2 GB RAM',
        'repo': 'jaco-bro/Dia-1.6B-bfloat16',
        'default_voice': 'S1',
        'voices': [
            {'id': 'S1', 'label': 'Speaker 1 (Expressive)', 'gender': 'neutral'},
            {'id': 'S2', 'label': 'Speaker 2 (Alternate)', 'gender': 'neutral'},
        ],
        'supports_instruct': False,
        'recommended': False,
    },
    'kokoro': {
        'id': 'kokoro',
        'label': 'Kokoro 82M (Fast Fallback)',
        'summary': 'Ultra-fast (~350 ms) & tiny (<300 MB RAM), more synthetic cadence',
        'repo': 'hexgrad/Kokoro-82M',
        'default_voice': 'am_michael',
        'voices': [
            {'id': 'am_michael', 'label': 'Michael (US Male)', 'gender': 'male'},
            {'id': 'am_fenrir', 'label': 'Fenrir (Deep US Male)', 'gender': 'male'},
            {'id': 'bm_george', 'label': 'George (UK Male)', 'gender': 'male'},
            {'id': 'am_adam', 'label': 'Adam (US Male)', 'gender': 'male'},
            {'id': 'af_heart', 'label': 'Heart (US Female)', 'gender': 'female'},
            {'id': 'af_bella', 'label': 'Bella (US Female)', 'gender': 'female'},
            {'id': 'bf_emma', 'label': 'Emma (UK Female)', 'gender': 'female'},
        ],
        'supports_instruct': False,
        'recommended': False,
    },
}

_ENGINE_PRIORITY = ('chatterbox_turbo', 'qwen3_tts', 'kokoro', 'dia')


def _clean_for_speech(text: str) -> str:
    """Turn markdown replies into clean natural prose for neural TTS."""
    s = _FENCE_RE.sub(' code snippet omitted. ', text or '')
    s = _LINK_RE.sub(r'\1', s)
    s = _INLINE_CODE_RE.sub(r'\1', s)
    s = _URL_RE.sub('', s)
    s = _MD_RE.sub(' ', s)
    s = _SPACE_RE.sub(' ', s).strip()
    return s[:3800]


def _hf_repo_cached(repo_id: str) -> bool:
    hub = Path(os.environ.get('HF_HUB_CACHE') or (Path.home() / '.cache/huggingface/hub')).expanduser()
    folder = hub / ('models--' + repo_id.replace('/', '--'))
    return folder.is_dir() and any((folder / 'snapshots').glob('*')) if (folder / 'snapshots').is_dir() else False


def _has_mlx_audio() -> bool:
    try:
        import mlx_audio.tts.utils  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _has_kokoro() -> bool:
    try:
        import jaeger_kokoro_tts  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _load_saved_prefs() -> dict[str, str]:
    state_dir = Path(os.environ.get('JAEGER_STATE_DIR') or (Path.home() / '.jaeger')).expanduser()
    out: dict[str, str] = {}
    try:
        raw = json.loads((state_dir / 'nexus-ui.json').read_text(encoding='utf-8'))
        if isinstance(raw, dict):
            for k in ('voice_engine', 'voice_id', 'voice_instruct', 'voice_ref_audio'):
                val = str(raw.get(k) or '').strip()
                if val:
                    out[k] = val
    except (OSError, ValueError):
        pass
    return out


class _MultiEngineTTS:
    """Manages one active local TTS engine at a time with instant hot-swapping."""

    def __init__(self, initial_engine: str, initial_voice: str, initial_instruct: str = '', ref_audio: str = '', *, lazy: bool = False) -> None:
        self._mlx_ok = _has_mlx_audio()
        self._kokoro_ok = _has_kokoro()
        self.engine_id: str = ''
        self.voice_id: str = ''
        self.instruct: str = initial_instruct or 'Warm, calm, natural conversational companion tone'
        self.ref_audio: str = ref_audio or ''
        self.sample_rate: int = 24000
        self._model: Any = None
        self._load_error: str = ''
        if lazy:
            req = (initial_engine or 'auto').strip().lower()
            cand = self._pick_auto_engine()[0] if req in ('', 'auto', 'best') else (req if req in ENGINE_CATALOG else self._pick_auto_engine()[0])
            self.engine_id = cand
            self.voice_id = self._resolve_voice(cand, initial_voice)
        else:
            self._activate(initial_engine or 'auto', voice=initial_voice)

    def _release_current(self) -> None:
        if self._model is not None:
            self._model = None
            gc.collect()
            try:
                import mlx.core as mx
                mx.clear_cache()
            except Exception:  # noqa: BLE001
                pass

    def _resolve_voice(self, engine_id: str, requested_voice: str | None) -> str:
        spec = ENGINE_CATALOG[engine_id]
        valid_ids = {v['id'] for v in spec['voices']}
        cand = (requested_voice or '').strip()
        if cand in valid_ids:
            return cand
        # Map generic male/female preferences cleanly across engines
        low = cand.lower()
        if low in ('male', 'masculine'):
            for v in spec['voices']:
                if v.get('gender') == 'male':
                    return v['id']
        if low in ('female', 'feminine'):
            for v in spec['voices']:
                if v.get('gender') == 'female':
                    return v['id']
        return str(spec['default_voice'])

    def _pick_auto_engine(self) -> list[str]:
        order: list[str] = []
        if self._mlx_ok:
            for eid in ('chatterbox_turbo', 'qwen3_tts'):
                if _hf_repo_cached(ENGINE_CATALOG[eid]['repo']):
                    order.append(eid)
            for eid in ('chatterbox_turbo', 'qwen3_tts'):
                if eid not in order:
                    order.append(eid)
        if self._kokoro_ok:
            order.append('kokoro')
        if self._mlx_ok and _hf_repo_cached(ENGINE_CATALOG['dia']['repo']):
            order.append('dia')
        return order or ['kokoro']

    def _activate(self, engine_id: str, *, voice: str | None = None, instruct: str | None = None, ref_audio: str | None = None) -> dict[str, Any]:
        req = (engine_id or 'auto').strip().lower()
        if instruct is not None:
            self.instruct = str(instruct).strip()
        if ref_audio is not None:
            self.ref_audio = str(ref_audio).strip()

        candidates = self._pick_auto_engine() if req in ('', 'auto', 'best') else [req]
        if req not in ('', 'auto', 'best') and req not in ENGINE_CATALOG:
            raise ValueError(f'Unknown voice engine: {req!r}')

        last_err: Exception | None = None
        for cand in candidates:
            if cand == self.engine_id and self._model is not None:
                self.voice_id = self._resolve_voice(cand, voice or self.voice_id)
                return self.report()
            try:
                self._release_current()
                spec = ENGINE_CATALOG[cand]
                chosen_voice = self._resolve_voice(cand, voice)
                if cand == 'kokoro':
                    from jaeger_kokoro_tts import KokoroTTS
                    mdl = KokoroTTS(voice=chosen_voice)
                    try:
                        list(mdl.synth('Ready.', voice=chosen_voice))
                    except Exception:  # noqa: BLE001
                        pass
                    self._model = mdl
                    self.sample_rate = int(getattr(mdl, 'sample_rate', 24000) or 24000)
                else:
                    if not self._mlx_ok:
                        raise RuntimeError('mlx-audio is not installed in this Python environment')
                    from mlx_audio.tts.utils import load_model
                    os.environ.setdefault('HF_HUB_DISABLE_PROGRESS_BARS', '1')
                    mdl = load_model(spec['repo'])
                    self._model = mdl
                    self.sample_rate = int(getattr(mdl, 'sample_rate', 24000) or 24000)
                    # Short warm-up so the first live spoken utterance is fast
                    try:
                        self._run_mlx_synth(cand, 'Hey.', chosen_voice)
                    except Exception:  # noqa: BLE001
                        pass
                self.engine_id = cand
                self.voice_id = chosen_voice
                self._load_error = ''
                return self.report()
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                self._load_error = f'{cand}: {type(exc).__name__}: {exc}'
                print(f'[voice_worker] engine {cand} failed to load: {exc}', file=sys.stderr)
        raise RuntimeError(f'No voice engine could load ({last_err})')

    def _run_mlx_synth(self, engine_id: str, text: str, voice: str) -> tuple[Any, int]:
        import numpy as np

        mdl = self._model
        kwargs: dict[str, Any] = {}
        if engine_id == 'qwen3_tts':
            kwargs['voice'] = voice
            if self.instruct:
                kwargs['instruct'] = self.instruct
        elif engine_id == 'chatterbox_turbo':
            if self.ref_audio and Path(self.ref_audio).expanduser().is_file():
                kwargs['ref_audio'] = str(Path(self.ref_audio).expanduser())
        elif engine_id == 'dia':
            tag = '[S2]' if voice.upper() == 'S2' else '[S1]'
            if not text.lstrip().startswith('['):
                text = f'{tag} {text}'

        parts: list[Any] = []
        sr = int(getattr(mdl, 'sample_rate', 24000) or 24000)
        for chunk in mdl.generate(text=text, **kwargs):
            audio = getattr(chunk, 'audio', chunk)
            arr = np.asarray(audio, dtype=np.float32).reshape(-1)
            if arr.size:
                parts.append(arr)
            if getattr(chunk, 'sample_rate', None):
                sr = int(chunk.sample_rate)
        audio = np.concatenate(parts) if parts else np.zeros(0, np.float32)
        return audio, sr

    def synth(self, text: str, *, voice: str | None = None, engine: str | None = None, instruct: str | None = None) -> tuple[Any, int, list[Any], str, str]:
        import numpy as np

        if engine and engine.strip().lower() not in ('', 'auto', self.engine_id):
            self._activate(engine, voice=voice, instruct=instruct)
        elif self._model is None:
            self._activate(self.engine_id or 'auto', voice=voice or self.voice_id, instruct=instruct)
        elif instruct is not None and instruct.strip():
            self.instruct = instruct.strip()

        chosen_voice = self._resolve_voice(self.engine_id, voice or self.voice_id)
        marks: list[Any] = []
        if self.engine_id == 'kokoro':
            rate = int(getattr(self._model, 'sample_rate', 24000) or 24000)
            parts, at = [], 0
            try:
                stream = self._model.synth(text, voice=chosen_voice)
            except TypeError:
                stream = self._model.synth(text)
            for part in stream:
                marks += [
                    [round(a + at / rate, 3), round(b + at / rate, 3), k]
                    for a, b, k in getattr(part, 'marks', [])
                ]
                arr = np.asarray(part, dtype=np.float32).reshape(-1)
                if len(arr):
                    parts.append(arr)
                    at += len(arr)
            audio = np.concatenate(parts) if parts else np.zeros(0, np.float32)
            return audio, rate, marks, self.engine_id, chosen_voice

        audio, rate = self._run_mlx_synth(self.engine_id, text, chosen_voice)
        return audio, rate, marks, self.engine_id, chosen_voice

    def catalog(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for eid in _ENGINE_PRIORITY:
            spec = ENGINE_CATALOG[eid]
            available = self._kokoro_ok if eid == 'kokoro' else self._mlx_ok
            cached = self._kokoro_ok if eid == 'kokoro' else _hf_repo_cached(spec['repo'])
            items.append({
                'id': spec['id'],
                'label': spec['label'],
                'summary': spec['summary'],
                'repo': spec['repo'],
                'available': available,
                'cached': cached,
                'active': eid == self.engine_id,
                'recommended': bool(spec.get('recommended')),
                'supports_instruct': bool(spec.get('supports_instruct')),
                'default_voice': spec['default_voice'],
                'voices': spec['voices'],
            })
        return items

    def report(self) -> dict[str, Any]:
        spec = ENGINE_CATALOG.get(self.engine_id, {})
        return {
            'module': 'jaeger-kokoro-tts' if self.engine_id == 'kokoro' else 'mlx-audio',
            'engine': self.engine_id,
            'label': spec.get('label', self.engine_id),
            'model': f"{spec.get('label', self.engine_id)} ({self.voice_id})",
            'voice': self.voice_id,
            'instruct': self.instruct,
            'compute': 'Apple Silicon MLX' if self.engine_id != 'kokoro' else 'Neural',
            'engines': self.catalog(),
        }


def main():
    wire = os.fdopen(os.dup(1), 'w')  # app JSON pipe; library logs go to stderr/log file
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    emit = lambda d: (wire.write(json.dumps(d, default=str) + '\n'), wire.flush())

    prefs = _load_saved_prefs()
    initial_engine = (os.environ.get('JAEGER_VOICE_ENGINE') or prefs.get('voice_engine') or 'auto').strip()
    initial_voice = (os.environ.get('JAEGER_VOICE') or prefs.get('voice_id') or '').strip()
    initial_instruct = (os.environ.get('JAEGER_VOICE_INSTRUCT') or prefs.get('voice_instruct') or '').strip()
    initial_ref = (os.environ.get('JAEGER_VOICE_REF_AUDIO') or prefs.get('voice_ref_audio') or '').strip()

    tts: _MultiEngineTTS | None = None
    hearing = None
    report: dict[str, Any] = {}
    whisper_model = Path(os.environ.get('JAEGER_DROID_WHISPER_MODEL', '~/.whisper/ggml-base.en.bin')).expanduser()

    def _standby_at_boot() -> bool:
        try:
            state_dir = Path(os.environ.get('JAEGER_STATE_DIR') or (Path.home() / '.jaeger')).expanduser()
            mods = json.loads((state_dir / 'modules.json').read_text(encoding='utf-8'))
            enabled = mods.get('modules') if isinstance(mods, dict) else {}
            return not bool((enabled or {}).get('voice_duplex'))
        except (OSError, ValueError):
            return False

    def _ensure_hearing():
        nonlocal hearing
        if hearing is not None or not whisper_model.is_file():
            return hearing
        try:
            from jaeger_whisper_stt.hearing import open_hearing
            hearing = open_hearing(model=str(whisper_model))
        except Exception as h_exc:  # noqa: BLE001
            print(f'[voice_worker] warm hearing skipped ({h_exc}); falling back to Gateway STT', file=sys.stderr)
        return hearing

    lazy_boot = _standby_at_boot()
    try:
        tts = _MultiEngineTTS(initial_engine, initial_voice, initial_instruct, initial_ref, lazy=lazy_boot)
        report['voice'] = tts.report()
        if whisper_model.is_file():
            if not lazy_boot:
                _ensure_hearing()
            report['hearing'] = {
                'module': 'jaeger-whisper-stt',
                'model': whisper_model.name,
                'compute': getattr(hearing, 'compute', 'lazy' if lazy_boot else 'local'),
            }
        emit({'ready': True, 'report': report})
    except Exception as exc:  # noqa: BLE001
        emit({'ready': False, 'why': f'{type(exc).__name__}: {exc}'})
        return

    import numpy as np
    import queue
    import threading

    emit_lock = threading.Lock()
    orig_emit = emit

    def safe_emit(obj: dict) -> None:
        with emit_lock:
            orig_emit(obj)

    tts_lock = threading.Lock()
    stt_lock = threading.Lock()
    tts_cancel_gen = 0
    tts_gen_lock = threading.Lock()
    tts_q: queue.Queue[dict | None] = queue.Queue(maxsize=32)
    stt_q: queue.Queue[dict | None] = queue.Queue(maxsize=32)

    def _tts_worker() -> None:
        nonlocal hearing
        while True:
            r = tts_q.get()
            if r is None:
                return
            began, rid, op = time.time(), r.get('id'), r.get('op')
            req_gen = int(r.get('_gen') or 0)
            try:
                if op == 'say':
                    with tts_gen_lock:
                        if req_gen != tts_cancel_gen:
                            safe_emit({'id': rid, 'rate': 24000, 'pcm': '', 'marks': [], 'cancelled': True, 'ms': 0})
                            continue
                    text = _clean_for_speech(str(r.get('text', '')))
                    if not text:
                        safe_emit({'id': rid, 'rate': 24000, 'pcm': '', 'marks': [], 'ms': 0})
                        continue
                    with tts_lock:
                        audio, rate, marks, used_engine, used_voice = tts.synth(
                            text,
                            voice=str(r.get('voice') or '').strip() or None,
                            engine=str(r.get('engine') or '').strip() or None,
                            instruct=str(r.get('instruct') or '').strip() or None,
                        )
                    with tts_gen_lock:
                        if req_gen != tts_cancel_gen:
                            safe_emit({'id': rid, 'rate': rate, 'pcm': '', 'marks': [], 'cancelled': True, 'ms': round((time.time() - began) * 1000)})
                            continue
                    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype('<i2').tobytes()
                    safe_emit({
                        'id': rid,
                        'rate': rate,
                        'pcm': base64.b64encode(pcm).decode(),
                        'marks': marks,
                        'engine': used_engine,
                        'voice': used_voice,
                        'ms': round((time.time() - began) * 1000),
                    })
                elif op == 'set_engine':
                    with tts_lock:
                        rep = tts._activate(
                            str(r.get('engine') or 'auto'),
                            voice=str(r.get('voice') or '').strip() or None,
                            instruct=r.get('instruct') if 'instruct' in r else None,
                            ref_audio=r.get('ref_audio') if 'ref_audio' in r else None,
                        )
                    safe_emit({'id': rid, 'ok': True, 'voice': rep, 'ms': round((time.time() - began) * 1000)})
                elif op == 'sleep':
                    with tts_lock:
                        tts._release_current()
                    with stt_lock:
                        hearing = None
                    gc.collect()
                    safe_emit({'id': rid, 'ok': True, 'sleeping': True, 'ms': round((time.time() - began) * 1000)})
                elif op == 'engines':
                    safe_emit({'id': rid, 'ok': True, 'voice': tts.report()})
            except Exception as exc:  # noqa: BLE001
                safe_emit({'id': rid, 'error': f'{type(exc).__name__}: {exc}'})

    def _stt_worker() -> None:
        """Dedicated STT thread so active TTS synthesis NEVER blocks barge-in transcription."""
        while True:
            r = stt_q.get()
            if r is None:
                return
            began, rid = time.time(), r.get('id')
            try:
                pcm = np.frombuffer(base64.b64decode(r.get('pcm', '')), dtype='<i2').astype(np.float32) / 32768
                with stt_lock:
                    h_inst = _ensure_hearing()
                    if h_inst is not None:
                        segs = h_inst.transcribe(pcm, language='en')
                        text = ' '.join((getattr(s, 'text', '') or '').strip() for s in segs).strip()
                        try:
                            from jaeger_gateway.droid_voice import is_whisper_hallucination
                            if text and is_whisper_hallucination(text):
                                safe_emit({'id': rid, 'text': '', 'filtered': True, 'ms': round((time.time() - began) * 1000)})
                                continue
                        except Exception:  # noqa: BLE001
                            pass
                        safe_emit({'id': rid, 'text': text, 'ms': round((time.time() - began) * 1000)})
                        continue
                safe_emit({'id': rid, 'error': 'use gateway transcribe'})
            except Exception as exc:  # noqa: BLE001
                safe_emit({'id': rid, 'error': f'{type(exc).__name__}: {exc}'})

    t_tts = threading.Thread(target=_tts_worker, name='voice-worker-tts', daemon=True)
    t_stt = threading.Thread(target=_stt_worker, name='voice-worker-stt', daemon=True)
    t_tts.start()
    t_stt.start()

    for line in sys.stdin:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        op = r.get('op')
        rid = r.get('id')
        if op == 'ping':
            safe_emit({'id': rid, 'ok': True, 'ts': time.time()})
        elif op == 'hear':
            stt_q.put(r)
        elif op == 'cancel_tts':
            with tts_gen_lock:
                tts_cancel_gen += 1
            safe_emit({'id': rid, 'ok': True, 'cancelled': True})
        elif op in ('say', 'set_engine', 'sleep', 'engines'):
            with tts_gen_lock:
                r['_gen'] = tts_cancel_gen
            tts_q.put(r)
        else:
            safe_emit({'id': rid, 'error': f'unknown op {op!r}'})

    tts_q.put(None)
    stt_q.put(None)
    t_tts.join(timeout=2.0)
    t_stt.join(timeout=2.0)


if __name__ == '__main__':
    main()

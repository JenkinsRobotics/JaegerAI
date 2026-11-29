"""Jaeger AI's high-quality neural voice worker (Kokoro 24 kHz via jaeger-kokoro-tts).

Runs in its own persistent process so Kokoro stays warm across Read-Aloud and voice turns.
One JSON line each way:

    in:  {"op": "say", "id": 1, "text": "Hello!", "voice": "af_heart"}
         -> {"id": 1, "rate": 24000, "pcm": <b64 int16>, "marks": [...], "ms": 320}
    out first: {"ready": true, "report": {"voice": {...}}} or {"ready": false, "why": "..."}
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time

_FENCE_RE = re.compile(r'```[\s\S]*?```')
_INLINE_CODE_RE = re.compile(r'`([^`]+)`')
_LINK_RE = re.compile(r'\[([^\]]+)\]\([^)]+\)')
_MD_RE = re.compile(r'[*_~#>]+')
_URL_RE = re.compile(r'https?://\S+')
_SPACE_RE = re.compile(r'\s+')


def _clean_for_speech(text: str) -> str:
    """Turn markdown replies into clean natural prose for Kokoro neural TTS."""
    s = _FENCE_RE.sub(' code snippet omitted. ', text or '')
    s = _LINK_RE.sub(r'\1', s)
    s = _INLINE_CODE_RE.sub(r'\1', s)
    s = _URL_RE.sub('', s)
    s = _MD_RE.sub(' ', s)
    s = _SPACE_RE.sub(' ', s).strip()
    return s[:3800]


def main():
    wire = os.fdopen(os.dup(1), 'w')  # app JSON pipe; library logs go to stderr/log file
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    emit = lambda d: (wire.write(json.dumps(d, default=str) + '\n'), wire.flush())

    default_voice = os.environ.get('JAEGER_VOICE', 'af_heart')
    tts = None
    rt = None
    report: dict = {}

    try:
        import numpy as np
        import jaeger_kokoro_tts
        from jaeger_kokoro_tts import KokoroTTS

        tts = KokoroTTS(voice=default_voice)
        # Pre-warm once on startup so the first Read Aloud click responds fast
        try:
            list(tts.synth('Ready.', voice=default_voice))
        except Exception:  # noqa: BLE001
            pass
        report = {
            'voice': {
                'module': 'jaeger-kokoro-tts',
                'version': getattr(jaeger_kokoro_tts, '__version__', '0.14'),
                'model': f'Kokoro 24kHz ({default_voice})',
                'compute': 'Neural',
            }
        }
        emit({'ready': True, 'report': report})
    except Exception as exc:  # noqa: BLE001
        try:
            import numpy as np  # noqa: F401
            from jaeger_agent.core.config import MultimodalConfig
            from jaeger_agent.core.speech import SpeechRuntime

            rt = SpeechRuntime(MultimodalConfig(kokoro_voice=default_voice))
            rt.load(lambda m: print(m, file=sys.stderr))
            tts = rt.tts
            emit({'ready': True, 'report': rt.status()})
        except Exception as exc2:  # noqa: BLE001
            emit({'ready': False, 'why': f'{type(exc).__name__}: {exc} / {type(exc2).__name__}: {exc2}'})
            return

    import numpy as np

    for line in sys.stdin:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        began, rid = time.time(), r.get('id')
        try:
            op = r.get('op')
            if op == 'say':
                text = _clean_for_speech(str(r.get('text', '')))
                if not text:
                    emit({'id': rid, 'rate': 24000, 'pcm': '', 'marks': [], 'ms': 0})
                    continue
                voice = str(r.get('voice') or default_voice).strip() or default_voice
                rate = int(getattr(tts, 'sample_rate', 24000) or 24000)
                parts, marks, at = [], [], 0
                try:
                    stream = tts.synth(text, voice=voice)
                except TypeError:
                    stream = tts.synth(text)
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
                pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype('<i2').tobytes()
                emit({
                    'id': rid,
                    'rate': rate,
                    'pcm': base64.b64encode(pcm).decode(),
                    'marks': marks,
                    'voice': voice,
                    'ms': round((time.time() - began) * 1000),
                })
            elif op == 'hear':
                if rt is None:
                    emit({'id': rid, 'error': 'use gateway transcribe'})
                    continue
                pcm = np.frombuffer(base64.b64decode(r.get('pcm', '')), dtype='<i2').astype(np.float32) / 32768
                emit({'id': rid, 'text': rt.transcribe(pcm, sample_rate=16000).strip(), 'ms': round((time.time() - began) * 1000)})
            else:
                emit({'id': rid, 'error': f'unknown op {op!r}'})
        except Exception as exc:  # noqa: BLE001
            emit({'id': rid, 'error': f'{type(exc).__name__}: {exc}'})


if __name__ == '__main__':
    main()

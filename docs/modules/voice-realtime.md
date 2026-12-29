# Voice and realtime

Wake word, speech-to-text, text-to-speech, voice presence and Droid Mode.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-realtime`

**What it does.** Voice presence, ambient speech gate and barge-in.

**Key entry points and files.**

- [`packages/jaeger-realtime/src/jaeger_realtime/__init__.py`](../../packages/jaeger-realtime/src/jaeger_realtime/__init__.py)
- [`packages/jaeger-realtime/src/jaeger_realtime/voice_loop.py`](../../packages/jaeger-realtime/src/jaeger_realtime/voice_loop.py)
- [`packages/jaeger-realtime/src/jaeger_realtime/presence.py`](../../packages/jaeger-realtime/src/jaeger_realtime/presence.py)
- [`packages/jaeger-realtime/README.md`](../../packages/jaeger-realtime/README.md): package README.

**How it connects.** Uses STT and TTS engines; the Gateway bridges voice turns.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-realtime/tests
```

## `jaeger-wake`

**What it does.** Offline wake-word engine and standby gate.

**Key entry points and files.**

- [`packages/jaeger-wake/src/jaeger_wake/__init__.py`](../../packages/jaeger-wake/src/jaeger_wake/__init__.py)
- [`packages/jaeger-wake/src/jaeger_wake/engine.py`](../../packages/jaeger-wake/src/jaeger_wake/engine.py)
- [`packages/jaeger-wake/README.md`](../../packages/jaeger-wake/README.md): package README.

**How it connects.** Runs before full speech-to-text so idle listening stays local and cheap.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-wake/tests
```

## `jaeger-whisper-stt`

**What it does.** Local Whisper speech-to-text engine (flat layout).

**Key entry points and files.**

- [`packages/jaeger-whisper-stt/jaeger_whisper_stt/__init__.py`](../../packages/jaeger-whisper-stt/jaeger_whisper_stt/__init__.py)
- [`packages/jaeger-whisper-stt/jaeger_whisper_stt/cli.py`](../../packages/jaeger-whisper-stt/jaeger_whisper_stt/cli.py)
- [`packages/jaeger-whisper-stt/jaeger_whisper_stt/engine/`](../../packages/jaeger-whisper-stt/jaeger_whisper_stt/engine/)
- [`packages/jaeger-whisper-stt/README.md`](../../packages/jaeger-whisper-stt/README.md): package README.

**How it connects.** Speech-to-text slot for voice turns.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-whisper-stt/jaeger_whisper_stt/tests
```

## `jaeger-kokoro-tts`

**What it does.** Local Kokoro text-to-speech engine (flat layout).

**Key entry points and files.**

- [`packages/jaeger-kokoro-tts/jaeger_kokoro_tts/__init__.py`](../../packages/jaeger-kokoro-tts/jaeger_kokoro_tts/__init__.py)
- [`packages/jaeger-kokoro-tts/jaeger_kokoro_tts/cli.py`](../../packages/jaeger-kokoro-tts/jaeger_kokoro_tts/cli.py)
- [`packages/jaeger-kokoro-tts/jaeger_kokoro_tts/engine.py`](../../packages/jaeger-kokoro-tts/jaeger_kokoro_tts/engine.py)
- [`packages/jaeger-kokoro-tts/README.md`](../../packages/jaeger-kokoro-tts/README.md): package README.

**How it connects.** Text-to-speech slot for spoken replies.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-kokoro-tts/jaeger_kokoro_tts/tests
```

## `jaeger-droid`

**What it does.** Droid Mode: host gimbal camera, microphone and speakers.

**Key entry points and files.**

- [`packages/jaeger-droid/src/jaeger_droid/__init__.py`](../../packages/jaeger-droid/src/jaeger_droid/__init__.py)
- [`packages/jaeger-droid/src/jaeger_droid/host_droid.py`](../../packages/jaeger-droid/src/jaeger_droid/host_droid.py)
- [`packages/jaeger-droid/src/jaeger_droid/voice_service.py`](../../packages/jaeger-droid/src/jaeger_droid/voice_service.py)
- [`packages/jaeger-droid/README.md`](../../packages/jaeger-droid/README.md): package README.

**How it connects.** Combines vision, wake, STT and TTS on the host; optional and off unless enabled.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-droid/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).

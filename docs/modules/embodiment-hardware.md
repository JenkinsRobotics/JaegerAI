# Embodiment, hardware and vision

Robotics hardware, cameras, choreography, satellites, Minecraft and Worldview.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-hardware`

**What it does.** Robotics hardware protocol, E-Stop latch and device registry.

**Key entry points and files.**

- [`packages/jaeger-hardware/src/jaeger_hardware/__init__.py`](../../packages/jaeger-hardware/src/jaeger_hardware/__init__.py)
- [`packages/jaeger-hardware/src/jaeger_hardware/safety.py`](../../packages/jaeger-hardware/src/jaeger_hardware/safety.py)
- [`packages/jaeger-hardware/src/jaeger_hardware/registry.py`](../../packages/jaeger-hardware/src/jaeger_hardware/registry.py)
- [`packages/jaeger-hardware/README.md`](../../packages/jaeger-hardware/README.md): package README.

**How it connects.** Owns the durable E-Stop latch; ships simulated drivers (ADR 0007). ./jaeger droid sim runs the simulation path.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-hardware/tests
```

## `jaeger-vision`

**What it does.** Camera streams, rolling frame buffer and presence sentry.

**Key entry points and files.**

- [`packages/jaeger-vision/src/jaeger_vision/__init__.py`](../../packages/jaeger-vision/src/jaeger_vision/__init__.py)
- [`packages/jaeger-vision/src/jaeger_vision/camera_hub.py`](../../packages/jaeger-vision/src/jaeger_vision/camera_hub.py)
- [`packages/jaeger-vision/src/jaeger_vision/sentry.py`](../../packages/jaeger-vision/src/jaeger_vision/sentry.py)
- [`packages/jaeger-vision/README.md`](../../packages/jaeger-vision/README.md): package README.

**How it connects.** Camera awareness with hard frame-buffer pruning; frames stay on device (ADR 0008).

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-vision/tests
```

## `jaeger-choreography`

**What it does.** Keyframe timelines, beat sequencer and rehearsal validator.

**Key entry points and files.**

- [`packages/jaeger-choreography/src/jaeger_choreography/__init__.py`](../../packages/jaeger-choreography/src/jaeger_choreography/__init__.py)
- [`packages/jaeger-choreography/src/jaeger_choreography/timeline.py`](../../packages/jaeger-choreography/src/jaeger_choreography/timeline.py)
- [`packages/jaeger-choreography/README.md`](../../packages/jaeger-choreography/README.md): package README.

**How it connects.** rehearse_clip() validates motion statically before hardware moves (ADR 0007).

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-choreography/tests
```

## `jaeger-satellite`

**What it does.** Edge MCU satellite protocol and registry.

**Key entry points and files.**

- [`packages/jaeger-satellite/src/jaeger_satellite/__init__.py`](../../packages/jaeger-satellite/src/jaeger_satellite/__init__.py)
- [`packages/jaeger-satellite/src/jaeger_satellite/protocol.py`](../../packages/jaeger-satellite/src/jaeger_satellite/protocol.py)
- [`packages/jaeger-satellite/README.md`](../../packages/jaeger-satellite/README.md): package README.

**How it connects.** Optional edge devices over serial or WebSocket.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-satellite/tests
```

## `jaeger-embodiment-minecraft`

**What it does.** Headless Mineflayer embodiment and skill library.

**Key entry points and files.**

- [`packages/jaeger-embodiment-minecraft/src/jaeger_embodiment_minecraft/__init__.py`](../../packages/jaeger-embodiment-minecraft/src/jaeger_embodiment_minecraft/__init__.py)
- [`packages/jaeger-embodiment-minecraft/src/jaeger_embodiment_minecraft/embodiment.py`](../../packages/jaeger-embodiment-minecraft/src/jaeger_embodiment_minecraft/embodiment.py)
- [`packages/jaeger-embodiment-minecraft/README.md`](../../packages/jaeger-embodiment-minecraft/README.md): package README.

**How it connects.** Optional simulated body; ./jaeger minecraft inspects or connects it.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-embodiment-minecraft/tests
```

## `jaeger-worldview`

**What it does.** Geospatial Worldview extension.

**Key entry points and files.**

- [`packages/jaeger-worldview/src/jaeger_worldview/__init__.py`](../../packages/jaeger-worldview/src/jaeger_worldview/__init__.py)
- [`packages/jaeger-worldview/src/jaeger_worldview/service.py`](../../packages/jaeger-worldview/src/jaeger_worldview/service.py)
- [`packages/jaeger-worldview/manifest.json`](../../packages/jaeger-worldview/manifest.json)
- [`packages/jaeger-worldview/EXTENSION.md`](../../packages/jaeger-worldview/EXTENSION.md)
- [`packages/jaeger-worldview/README.md`](../../packages/jaeger-worldview/README.md): package README.

**How it connects.** Optional extension, currently fixture-backed.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-worldview/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).

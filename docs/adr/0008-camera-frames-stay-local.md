# 0008. Camera frames stay local

- **Status:** Accepted as a trust goal; enforcement across every path is not audited here
- **Date:** Decision date not recorded. Git evidence: the on-device rule for raw audio and video is recorded in `docs/TRUST.md` at `836ab7aed` (2026-10-26).
- **Sources:** [`docs/TRUST.md`](../TRUST.md) ("Stays on device / NAS, always: Raw audio and video, camera and microphone feeds"); [`AGENTS.md`](../../AGENTS.md) Golden Rule 4.

## Context

Camera and microphone feeds are among the most private data Jaeger handles. They are also large, which matters on a 32 GB Mac.

## Decision

Raw audio and video, including camera and microphone feeds, stay on the device or the owner's NAS. `docs/TRUST.md` lists them under data that stays on device always. Anything that leaves, such as a cloud model call, must be named and logged.

## Consequences

- Camera awareness uses a rolling frame buffer that is hard-pruned to respect the memory budget.
- `docs/TRUST.md` describes itself as a goal, not a current claim, so this record does not claim that every code path has been audited.
- Cloud vision calls, if configured, are a separate "leaves" item and must follow the named-and-logged rule.

## Evidence in the code

- [`packages/jaeger-vision/src/jaeger_vision/camera_hub.py`](../../packages/jaeger-vision/src/jaeger_vision/camera_hub.py)
- [`packages/jaeger-vision/README.md`](../../packages/jaeger-vision/README.md)

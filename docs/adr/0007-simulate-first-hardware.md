# 0007. Simulate-first hardware

- **Status:** Accepted in code
- **Date:** Decision date not recorded. Git evidence: hardware safety code appears in `081a38dbd` (2026-11-25); `rehearse_clip()` appears in `1d404216d` (2026-12-08).
- **Sources:** [`docs/architecture/PACKAGE_OWNERSHIP.md`](../architecture/PACKAGE_OWNERSHIP.md); [`AGENTS.md`](../../AGENTS.md) Golden Rule 6; hardware and choreography source.

## Context

Hardware motion can hurt people or damage equipment. Testing motion directly on physical hardware is risky, and hardware may not be attached at all.

## Decision

Hardware behaviour is exercised in simulation first. `jaeger-hardware` ships simulated drivers for the chassis, actuators, sensors, power, servos and the animatronic bust, and `./jaeger droid sim` runs the simulation path. `jaeger-choreography` validates motion clips statically with `rehearse_clip()` before anything moves. Physical motion stays behind the durable E-Stop latch and owner approval.

## Consequences

- Motion logic can be developed and tested without attached hardware.
- E-Stop latches `~/.jaeger/droid/estop.lock` and blocks actuation fail-closed.
- These commits show when the code appears, not when the policy was decided. No source checked here records when "simulate first" was decided, so no date is claimed.

## Evidence in the code

- [`packages/jaeger-hardware/src/jaeger_hardware/safety.py`](../../packages/jaeger-hardware/src/jaeger_hardware/safety.py)
- [`packages/jaeger-choreography/src/jaeger_choreography/timeline.py`](../../packages/jaeger-choreography/src/jaeger_choreography/timeline.py)
- [`packages/jaeger-embodiment-minecraft/`](../../packages/jaeger-embodiment-minecraft/) (simulated body)

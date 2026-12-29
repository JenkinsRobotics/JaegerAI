# 0001. One stack with zero Hermes runtime dependency

- **Status:** Accepted
- **Date:** Hermes-derived pieces were marked for archive on 2026-10-17; the clean-slate modular baseline landed on 2026-11-25 (`966fd4235`).
- **Sources:** scope doc "Jaeger — Scope and Architecture" §6 (2026-10-17 archive decisions) and §10 (Hermes dependency audit); root [`NOTICE`](../../NOTICE); [`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md); git history.

## Context

Jaeger learned from Hermes Agent, and earlier versions carried Hermes-derived pieces: a Hermes web server and workbench, `hermes_native`, a Hermes delegate and a roundtable feature. Running on another agent's runtime would tie Jaeger's identity, memory and permissions to code it does not control.

## Decision

Jaeger is one stack of its own packages. It does not depend on Hermes Agent at runtime. Hermes ideas and permissively licensed patterns may be adapted, with credit, and a compatibility adapter lets Hermes clients talk to the Jaeger Gateway. On 2026-11-15 the scope doc records that the Hermes web server would be folded into the Gateway gradually.

## Consequences

- No `hermes` dependency appears in [`pyproject.toml`](../../pyproject.toml) or [`requirements.txt`](../../requirements.txt).
- Compatibility lives inside Jaeger, in [`packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/`](../../packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/).
- Attribution stays: `NOTICE` credits "interface conventions inspired by Hermes Agent (MIT License, Copyright (c) 2025 Nous Research)", and `THIRD_PARTY_NOTICES.md` lists adapted Hermes modules and keeps the Hermes MIT text under `licenses/`.
- The old Hermes-derived browser workbench (formerly under `frontend/`, since removed) left the 0.0.8 release; Nexus is the only web UI.

## Evidence in the code

- [`packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/adapter.py`](../../packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/adapter.py)
- [`licenses/`](../../licenses/)

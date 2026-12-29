# 0004. Cloud-default models with a local router and local MLX/oMLX models

- **Status:** Accepted, with a later change to the local runtime (see below)
- **Date:** Product description dated 2026-10-16; router defaults closed on 2026-10-17; local models moved from Ollama to MLX/oMLX on 2026-12-19.
- **Sources:** scope doc §1 and §6; [`docs/TRUST.md`](../TRUST.md); [`docs/architecture/PACKAGE_OWNERSHIP.md`](../architecture/PACKAGE_OWNERSHIP.md); handoffs `mlx-omlx-switch-2026-12-19/RESULTS.md` and `ollama-leftovers-2026-12-19/README.md`.

## Context

The product definition says Jaeger is offline-capable, uses cloud models by default, and keeps a small onboard router, originally "on Ollama". The router picks a model per turn and keeps RAM low on a 32 GB Mac.

## Decision

Use a cloud model by default, with a small local model for routing and offline fallback. On 2026-10-17 the router model question was closed by using the code defaults: cloud `glm-5.3-flash:cloud` and local `gemma-4-26b:latest`.

**Later change.** On 2026-12-19 local Ollama models were removed from the Mac, and local models moved to MLX/oMLX. [`docs/architecture/PACKAGE_OWNERSHIP.md`](../architecture/PACKAGE_OWNERSHIP.md) now says local residency and eviction in `jaeger-models` is "MLX/oMLX only; Ollama is disallowed". Ollama cloud tags remained available. The original "on Ollama" wording in the product definition is therefore out of date for local models.

## Consequences

- Hybrid routing tiers (`primary`, `background`, `vision`, `fallback`) are configured with `./jaeger model routing`.
- `docs/TRUST.md` notes honestly that LLM work today uses cloud models and on-device models are the direction to build toward.
- An Ollama provider adapter still exists in the tree; whether it is kept for cloud or compatibility use should be confirmed before docs claim either way.

## Evidence in the code

- [`packages/jaeger-models/src/jaeger_models/hybrid_routing.py`](../../packages/jaeger-models/src/jaeger_models/hybrid_routing.py)
- [`packages/jaeger-models/src/jaeger_models/omlx.py`](../../packages/jaeger-models/src/jaeger_models/omlx.py)
- [`packages/jaeger-models/src/jaeger_models/providers_ollama.py`](../../packages/jaeger-models/src/jaeger_models/providers_ollama.py)

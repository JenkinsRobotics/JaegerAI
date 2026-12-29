# 0005. Single source of truth for live work

- **Status:** Accepted
- **Date:** 2026-12-28 (spec about 12:55 PM PT; integrated and gone live at `9db5c2a91`, reported 2:07 PM PT).
- **Sources:** handoffs `live-work-view-2026-12-28/spec.md` and `final-golive.md`; git history.

## Context

Before Live Work, agents and UI surfaces each pieced together "what is happening now" from separate sources: module status, plans, subagent lists, session tool events and the office aggregate. Those views could disagree.

## Decision

One backend snapshot describes live work, and both agents and the Nexus UI read it. The contract is `GET /v1/work/live` with schema `jaeger.work.live.v1`, plus `work.*` deltas on the global event stream. The types live in `jaeger-contracts`, the aggregator in `jaeger-orchestration`, and the Gateway exposes a thin, owner-only route. Agents can read the same snapshot through the `work_live_snapshot` tool.

## Consequences

- UI surfaces project the snapshot instead of keeping their own copy of work state.
- The route requires owner access or diagnostics read scope and returns `403` otherwise.
- A privacy fix (`e0a1dabd9`) keeps turn prompts and tool output off the global `work.*` deltas.
- Backend and frontend lanes were built separately against one frozen contract, then integrated (ADR 0006).

## Evidence in the code

- [`packages/jaeger-contracts/src/jaeger_contracts/live_work.py`](../../packages/jaeger-contracts/src/jaeger_contracts/live_work.py)
- [`packages/jaeger-orchestration/src/jaeger_orchestration/live_work.py`](../../packages/jaeger-orchestration/src/jaeger_orchestration/live_work.py)
- [`packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py`](../../packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py)
- [`frontend/nexus/src/gateway/liveWork.ts`](../../frontend/nexus/src/gateway/liveWork.ts)

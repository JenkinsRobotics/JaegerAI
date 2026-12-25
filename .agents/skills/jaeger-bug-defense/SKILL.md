---
name: jaeger-bug-defense
description: >-
  Full-spectrum software bug defense for JaegerAI: hunting, diagnosing, fixing,
  and permanently preventing deterministic, concurrency, contract, security, and
  AI-agent bugs. Activate when investigating failures, running bug hunts,
  hardening subsystems, auditing live runtime logs, or converting production
  failures into permanent non-mocked gates.
---

# JaegerAI Bug Defense

Treat every bug as a symptom of a missing invariant, not an isolated typo. Eliminate whole bug classes with a 4-layer defense-in-depth loop and real, non-mocked evidence.

Consult [references/bug-taxonomy.md](./references/bug-taxonomy.md) when classifying a failure mode, auditing a subsystem for hidden defect classes, or choosing the right detector for a specific bug type.

## Workflow (4-Layer Defense Loop)

### 1. Gather Real Evidence First (Live Forensics + Static Sweep)
Run the real detectors before hypothesizing or editing code:

```bash
./jaeger bug-hunt                                              # Live SQLite forensics + full-repo AST + ruff E9/F/B + real probes
ruff check --no-cache --select E9,F821,F822,F823,F811,F402,B023,B039,B904 packages/ jaeger_ai/ scripts/
ty check --output-format concise --python ~/.jaeger/venv/bin/python packages/ jaeger_ai/
```

For `ty check`, triage crash-level classes in `src/` first: `missing-argument`, `unknown-argument`, `parameter-already-assigned`, `index-out-of-bounds`, `invalid-await`, `invalid-implicit-return`, `not-callable`, `not-subscriptable`, and non-PyObjC `missing-attribute`.

When investigating live agent failures, inspect real runtime state directly (read-only):
- `~/.jaeger/modular_gateway.sqlite3` (`requests`, `messages`)
- `~/.jaeger/model_telemetry.sqlite3` (`model_usage_events`)
- `~/.hermes/state.db` (`hosted_room_events`, `hosted_room_driver_tasks`)

**Done when:** Every active failure is backed by a concrete file:line, DB row, or reproducible trace.

### 2. Classify the Bug Class (Not Just the Symptom)
Map each finding to its root-cause class and reproducibility class in [references/bug-taxonomy.md](./references/bug-taxonomy.md):
- **Interface/Contract drift** (wrong kwarg name, swapped args, wrong config filename) → mocked tests hide these; verify against the real callee signature and real file on disk.
- **State/Concurrency/Timing** (mutable `ContextVar` defaults, late-binding loop closures, race conditions, stale live daemon) → fix the invariant, never add a sleep.
- **Probabilistic AI-agent boundary** (malformed `<jaeger_tool_calls>` JSON, hallucinated tool outputs, silent local-model downgrade, wiped replies, step-cap halts) → validate strictly at the harness boundary, feed structured parse errors back in-turn, and fail loud.

**Done when:** Root cause names the exact broken invariant and every sibling call site with the same defect is located.

### 3. Fix by Construction (Single Source of Truth, Fail Loud)
Apply the minimal architectural fix that kills the entire bug class:
- Consolidate duplicated loaders, routers, and guardrails into one canonical method instead of stacking another wrapper.
- Replace silent `except Exception: pass` with specific exception handling or traceback logging (`logger.debug(..., exc_info=True)`).
- Enforce strict boundaries: typed signatures, schema validation, idempotency keys on mutating retries, and explicit cloud-before-local failover for interactive turns.
- Keep tests truthful to real signatures — update mocks that assert obsolete/wrong parameter names so tests cannot mask `TypeError`s.

**Done when:** The defect class is eliminated across all matching call sites, with zero silent swallowing and zero new Stage-0 code-health regressions.

### 4. Ratchet the Gate & Verify Live
Prevent the bug class from ever returning:
1. Add a permanent detector rule or non-mocked core probe to [scripts/bug_hunter.py](../../../scripts/bug_hunter.py) (or a non-mocked integration/property test using real SQLite, real `ToolRegistry`, and real `AgentLoop`).
2. Run full verification:
   - `./jaeger bug-hunt --skip-runtime` → `0 critical, 0 high, 0 medium` (except `STALE_LIVE_GATEWAY` before restart).
   - `./jaeger verify ci` (Stage-0 + full isolated-HOME pytest + Core wheels + WebUI).
3. If the live Gateway is running and restart is authorized, restart it and confirm on the running process:
   - `./jaeger doctor` (LIVE)
   - `./jaeger bug-hunt --hours 0.1` → `0 critical, 0 high, 0 medium`
   - Real live `./jaeger ask` execution proof (zero mocks).

**Done when:** All automated gates pass with zero regressions, zero in-repo runtime junk (`.ruff_cache`, `__pycache__`), and the live running process confirms zero findings.

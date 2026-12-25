# Software & AI-Agent Bug Taxonomy (Defense Reference)

Reference mapping every theoretical software bug class (IEEE 1044, IBM ODC, CWE/OWASP, Jim Gray's taxonomy, and LLM-agent failure studies) to concrete JaegerAI detectors and structural preventions.

## 1. Root-Cause Bug Classes

| # | Bug Class | Concrete Failure Modes | Why Mocks Miss It | JaegerAI Detector | Structural Prevention |
| :- | :--- | :--- | :--- | :--- | :--- |
| 1 | **Specification & Design** | Stacked conflicting guardrails, split-brain routers, wrong product behavior despite zero crashes | Mocks encode the broken design | Live session forensics (`./jaeger bug-hunt`), `e2e_daily_driver_audit.py`, design review | Single canonical owner per responsibility; "soft loop, hard boundary" |
| 2 | **Logic, Algorithm & Boundary** | Off-by-one, inverted conditions, empty/extreme inputs, numeric overflow/precision | Hand-written happy-path examples skip corner cases | Property-based tests (`Hypothesis`), fuzzing, targeted unit tests | Explicit bounds, total functions, invariant assertions |
| 3 | **Interface, Contract & Integration** | Wrong kwarg (`timeout_seconds` vs `timeout_s`), swapped args, wrong config filename (`routing.json` vs `model_routing.json`), API schema drift | Mocks mirror the caller's wrong signature or use fake temp fixtures | `ty check`, `verify_api_contracts.py`, `gen_gateway_contracts.py --check`, `bug_hunter.py` filename/method rules | Share one canonical loader/contract; test against real callees and real config paths |
| 4 | **State, Data & Memory** | `None` subscripting, shared mutable `ContextVar` defaults (`B039`), stale caches, encoding/JSON escape bugs, DB corruption, memory leaks | Single-request isolated tests never see cross-turn or large-payload state | `ty check`, `ruff --select B039`, `bug_hunter.py` probes, SQLite `PRAGMA integrity_check` | Immutable defaults (`default=None`), explicit copies before mutation, strict JSON/schema parsing |
| 5 | **Concurrency, Timing & Distributed** | Race conditions, deadlocks, late-binding loop closures (`B023`), out-of-order events, non-idempotent duplicate retries, clock skew | Serial deterministic test execution hides interleavings | `ruff --select B023`, `run_autonomy_soak.py`, stress/parallel tests, formal state-machine checks | Bind closure args explicitly, idempotency keys on writes, bounded locks & cancellation scopes |
| 6 | **Resource & Environment** | 32 GB Apple Silicon RAM/VRAM pressure, FD leaks, sandbox/OS permissions, stale daemon running pre-edit code, in-repo `.ruff_cache` junk | CI uses isolated temp HOME and fresh processes | `bug_hunter.py` (`STALE_LIVE_GATEWAY`), `./jaeger doctor`, `test_ci_hygiene.py`, `ResourceGovernor` | Enforce RAM residency limits, `--no-cache` / `PYTHONDONTWRITEBYTECODE=1`, restart-staleness checks |
| 7 | **Security & Trust Boundary** | Command/SQL/prompt injection, auth/RBAC bypass, SSRF, path traversal, secret leaks, E-Stop bypass (OWASP/CWE) | Happy-path tests use trusted inputs | `test_unified_access.py`, `e2e_daily_driver_audit.py` SSRF checks, `audit-guard.py`, `jaeger-authority` | Fail-closed defaults, workspace path confinement, owner-approval gates, E-Stop enforcement |
| 8 | **Probabilistic / AI-Agent Boundary** | Malformed `<jaeger_tool_calls>` JSON on large writes, hallucinated files/tool outputs, abort-triggered downgrade to local 4B, wiped replies, phantom tool nudges, infinite retry loops, silent HTTP 200 semantic failures | Canned tiny valid JSON responses never fail parsing or hit step caps | `./jaeger bug-hunt` live DB forensics (`LEAKED_TOOL_CALL_TAG`, `SILENT_LOCAL_DOWNGRADE`, `ROOMLINK_WIPED_REPLY`, `STEP_BUDGET_EXHAUSTED`), live `./jaeger ask` checks | Strict harness schema validation + in-turn parse-error retry, never count user aborts as provider 500s, cloud-first failover, explicit tool availability checks, hard step/token budgets |

## 2. Reproducibility Classes (Jim Gray Taxonomy)

- **Bohrbug (Deterministic):** Fails identically on every replay with the same input. Capture a minimal non-mocked regression test immediately.
- **Heisenbug (Observer-Sensitive):** Disappears or shifts when debugged or instrumented (timing, threading, memory layout). Diagnose via structured append-only logs, traces, and lock/closure static checks (`B023`, `B039`) rather than interactive breakpoints.
- **Mandelbug (Complex/Chaotic):** Emerges only from multi-subsystem interactions over time (e.g., user Stop → telemetry 500 → preflight circuit breaker → 15-min local 4B fallback → hallucinated file list). Diagnose by tracing end-to-end state transitions across SQLite/logs, then simplify the interacting layers so the chain cannot recur.

## 3. Theoretical Limit & Ratchet Principle

By **Rice's Theorem**, no single automated checker can prove arbitrary software bug-free for all inputs. Reliability comes from **ratcheting**: every real bug escaped to production must produce both a code fix for the entire class and a new static rule, type invariant, or non-mocked probe so the same class is caught mechanically forever after.

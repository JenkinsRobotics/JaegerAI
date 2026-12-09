# End-to-End Refactoring Execution Checklist (Strangler-Fig Method)

Use this checklist for every refactoring phase in JaegerAI so large decompositions (`runtime.py`, `server.py`, `store.py`, `platform_tools.py`, `nexus/serve.py`) never break working flows.

## Before Starting Any Refactoring Slice
1. **Lock Baseline:** Run existing targeted tests + `dev/tests/test_package_layering.py` + `dev/tests/test_ci_hygiene.py`. Confirm clean pass before editing.
2. **Write the Seam Spec:** Name the single extracted module, its exact `Owns` / `Must Not Own` responsibilities, and its public interface (target `< 500 LOC`, hard max `< 800 LOC`).
3. **Add Contract / Behavioral Test First:** Ensure the behavior being moved is pinned by a deterministic test (and for tool/prompt slices, a 3-phrasing behavioral eval).

## While Extracting a Slice
- Move cohesive logic cleanly into the new domain module — **do NOT copy-paste and leave dead code behind**.
- Keep the old god-file strictly as a shrinking composition root that wires dependencies and delegates calls.
- Never introduce a new cross-package upward import or second copy of state (`state_dir`, `EStopLatch`, `DeviceRegistry`, `SessionStore`).
- Keep diffs scoped to one vertical domain slice per commit so any regression bisects cleanly.

## Before Declaring the Slice Complete (Mandatory Mechanical Proof)
- [ ] Extracted file is `< 800 LOC` and passes `ruff check --no-cache --select E9,F63,F7,F82 .`.
- [ ] Unit + regression + acceptance tests pass (`PYTHONDONTWRITEBYTECODE=1`).
- [ ] Behavioral Consistency Eval Suite passes (`>= 95%` across all 3 phrasings per ask) if tools/routing/prompts changed.
- [ ] `dev/tests/test_package_layering.py`, `test_personal_data_hygiene.py`, and `test_ci_hygiene.py` pass with zero `__pycache__` / `.pytest_cache` left in repo.
- [ ] If HTTP/WS/SSE events or UI changed: run `tsc --noEmit`, Vite build, and `/Users/matthewjenkins/GitHub/jaeger-devtools/scripts/verify_event_contract.py`.
- [ ] Review `git diff --stat` and confirm zero unintended files or leftover compat shims.

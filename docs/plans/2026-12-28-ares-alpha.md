# Ares and Alpha Implementation Plan

> **For Claude:** Use `${SUPERPOWERS_SKILLS_ROOT}/skills/collaboration/executing-plans/SKILL.md` to implement this plan task-by-task.

**Goal:** Keep Ares primary and Alpha operational peer without granting either owner powers.

**Architecture:** Keep identity separate from permissions. Validate provenance at dispatch and enforce mission ownership in the ledger.

**Tech Stack:** Python, SQLite, pytest, native roster.

---

### Task 1: Configure and verify identities
1. Preserve Ares as primary. Save leadership_charter and register alpha via create_worker. Verify list_workers returns only alpha. Do not set is_chief to confer permissions.
2. Check approval defaults against dev/tests/test_grokbot_permission_system.py. Review full_access before operational delegation.

### Task 2: Regression baseline
1. Create packages/jaeger-orchestration/tests/test_leadership_stop.py. Start an assignment for each peer, cancel it, reopen the temporary ledger, then attempt start_execution as the other peer. Expect cancelled.
2. Run `python3 -m pytest -q packages/jaeger-orchestration/tests/test_leadership_stop.py dev/tests/test_grokbot_permission_system.py` (7 passes). This checks existing behavior, not identity verification.

### Task 3: Remaining authority controls
1. Extend packages/jaeger-orchestration/tests/test_leadership_stop.py with owner redirect, spoofed owner text, peer reassignment, duplicate enqueue and unrelated mission cases. Confirm failures before implementation.
2. Trace authenticated callers in packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/assignment_coordinator.py. Reject self-declared authority; bind trusted principal and mission to each mutation.
3. In packages/jaeger-orchestration/src/jaeger_orchestration/assignment_runtime.py enforce one lead per mission and transactional owner holds across new assignments and retries. Preserve existing safety checks.
4. Repeat tests and verify directly with both chats using inert tasks before enabling unattended coordination.

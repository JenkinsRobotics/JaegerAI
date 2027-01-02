---
name: jaeger-split-approval
version: 1.0.0
author: Jaeger AI
license: MIT
description: Verify independent approvals and stops in split chats.
triggers: [split chat, independent approvals, stopping one agent, concurrent agents, split view]
metadata:
  hermes:
    tags: [jaeger, verification]
    related_skills: [verification-before-completion]
---

# Split chat isolation

## When to Use

Use for two live chats, parallel agents or a report that cancelling one task affected another. Keep all test work reversible and local.

## Verify routing and independence

1. Confirm the owner authorized live usage. Prefer replaying existing receipts and deterministic tests. If live checks are required, create two disposable chats with separate empty folders and no background tasks. Record each session, agent, request, selected subscription, effective model and initial permissions privately.
2. Request an identical tiny local edit in each folder. Use distinct marker values. Arrange a session-scoped approval gate for one request only. Never change global policy, use paid fallback, weaken safeguards or use emergency stop as a session stop.
3. Verify the pending prompt identifies the correct request. Check that the peer continues. Resolve only an explicitly authorized request. Inspect the actual folder and resulting diff. A request to test approvals is not permission to approve unrelated work.
4. With both requests active, stop one by its own request control. Confirm its terminal cancellation and no later writes. Verify the other request continues and retains its original approvals and model. If it finished before cancellation, record inconclusive overlap.
5. Reload both panes. Compare session identity, draft, active model and final files against the baseline. Restore test-only overrides. Report evidence for each assertion separately and count real calls.

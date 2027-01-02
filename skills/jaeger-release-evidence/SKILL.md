---
name: jaeger-release-evidence
version: 1.0.0
author: Jaeger AI
license: MIT
description: Compare a release candidate with the installed build.
triggers: [release candidate, rollback plan, running build, deployment mismatch, regression delta, qualification battery]
metadata:
  hermes:
    tags: [jaeger, verification]
    related_skills: [verification-before-completion]
---

# Release evidence and rollback

## When to Use

Use for release readiness, regressions or a report that a deployed app behaves differently from a tested change.

## Keep an evidence trail

1. Establish the baseline with read-only Git status, worktree list, revision and changed-file list. Preserve unrelated changes. Compare source revision, generated assets, installed service path, active process and the exact bundle loaded by the client. Report any unknown link.
2. Reproduce the failing case first. Record input, expected output, actual output and machine-checkable evidence. Separate test harness, model, framework, transport and deployment causes. Keep inconclusive cases open.
3. Use one isolated change and commit per cause. Run the smallest discriminating test and an adjacent regression case. Compare identical task IDs and limits before and after. Never silently discard timeouts or switch providers. Check actual outputs and builds independently of agent prose.
4. Before an authorized rollout preserve the prior build, private configuration and compatible state backup. Define the rollback trigger and restore procedure. Stop if migrations would make recovery unsafe. Respect the repository's verification and merge rules.
5. After an authorized switch verify the served build and a real client workflow, including saved login and restart. Report passed, failed, blocked and untested cases, evidence paths and rollback revision. A build or health check alone cannot qualify a live feature.

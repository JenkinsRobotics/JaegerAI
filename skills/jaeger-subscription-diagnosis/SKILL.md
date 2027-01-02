---
name: jaeger-subscription-diagnosis
version: 1.0.0
author: Jaeger AI
license: MIT
description: Diagnose model routing, quota and subscription errors.
triggers: [model routing, wrong model, quota reset, allowance exhausted, subscription provider, silent fallback]
metadata:
  hermes:
    tags: [jaeger, verification]
    related_skills: [verification-before-completion]
---

# Subscription route diagnosis

## When to Use

Use when the selected model differs from the served model or a subscription route returns a quota, sign-in or availability error.

## Isolate the failure without burning allowance

1. Start with the existing request receipt. Identify requested and actual provider, model, effort, timestamp, endpoint family and sanitized status. Keep account details, raw tokens, credentials and private payloads out of output.
2. Compare the chat override, agent default and Gateway default separately using the existing authenticated routing client. Compare the model selector after reload. A matching display label proves only a UI selection.
3. Check status, provider error code, retry headers, reset timestamp and timezone together. Distinguish monthly exhaustion from temporary throttling. Stop at a confirmed exhausted allowance. A 404 alone cannot establish entitlement, a missing model or quota exhaustion.
4. For an authorized comparison hold the account, model, endpoint and short no-tool prompt constant. Keep each application's own OAuth grant isolated. Do not import credentials or enable billed fallback. If live use is unnecessary, compare existing evidence only.
5. Verify the actual response and served model from run records. Record changed variables, remaining uncertainty, safe next retry time and the number of calls. Restore only the chat override changed for this test.

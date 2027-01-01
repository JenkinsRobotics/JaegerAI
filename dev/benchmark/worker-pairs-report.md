# Jaeger AI worker pairing

## Live subscription smoke test • 2026-12-31

Each configuration got the same stock reconciliation and half-open interval review tasks, once per task. Every worker produced the correct JSON and every final answer matched the expected object. No worker used a Jaeger tool. The timing columns show seconds. Token counts sum the two tasks, including planning and review where applicable.

| Configuration | Correct | Inventory | Intervals | Total | Input tokens | Output tokens |
|---|---:|---:|---:|---:|---:|---:|
| GPT-6.3 Astra | 2/2 | 6.21 | 1.27 | 7.48 | 1,014 | 68 |
| Antigravity Pro Orchestrator Neon | 2/2 | 12.50 | 16.01 | 28.51 | 52,060 | 3,088 |
| Astra → Gemini Helium | 2/2 | 17.19 | 13.18 | 30.37 | 50,768 | 1,974 |
| Astra → Gemini Neon | 2/2 | 19.89 | 19.66 | 39.55 | 50,758 | 2,322 |
| Gemini Neon → Grok 4.7 | 2/2 | 48.21 | 59.49 | 107.70 | 145,496 | 11,382 |

The two single-route runs invoke the selected subscription once per case. Antigravity owns any internal routing on its Orchestrator route. The other runs call the planner for a short plan, delegate to a real Gateway worker, and ask the planner to check the draft. The harness drives these phases explicitly and grades the worker and final results separately. It uses temporary state and a read-only worker with an empty tool list. It never changes the owner's saved model defaults.

Provider-reported usage includes different amounts of context and may include cached tokens. These totals cannot measure subscription charges or allowance consumption. The sample is too small to rank general model quality, reliability or performance on long tasks. Prefer a single model for simple requests. Use pairing when a separate executor and review are valuable.

## Reproduction

From the repository root with the external Jaeger environment and signed-in subscription CLIs, run the following command. Each live run consumes subscription capacity. Use --case inventory or --case boundary and --profile astra, orchestrator, astra-helium, astra-neon or neon-grok to narrow it.

    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$(printf '%s:' "$PWD"/packages/jaeger-*/src)" "$HOME/.jaeger/venv/bin/python" -B dev/benchmark/worker_pairs.py --live

## Chat behavior

Open a chat, then its model selector and **Pair models for this chat**. Select the planner and executor, set supported reasoning efforts and worker limits, then save. Reopen the panel to turn pairing off. The setting belongs to this chat. A named specialist's explicit model has priority. Both providers can receive context. Local-only restrictions, approvals and E-Stop remain in force.

A worker returns for planner review after repeated tool failures or eight model calls. The call limit and reported token threshold apply per worker. A response can cross the token threshold. Provider retries, unreported usage and the planner's own calls are outside those counters. The planner decides whether to revise the plan, resume or ask the owner. A verified output contract establishes only the requested JSON shape or workspace file checks. Test evidence is reported separately.

After a Gateway restart, pending review notes can resume on the original route for up to 30 minutes when automatic recovery is enabled and the session, project, routing and stop checks still match. This recovers a completed worker's pending review. It does not replay an interrupted side effect.

## Browser acceptance check

A separate run used a temporary profile in Chromium on the local Gateway. The picker saved Astra and Neon with separate effort settings across reload. One manual approval admitted a read-only worker with zero tools and an object schema requiring the answer field. Neon returned the product of 41 and 17 as JSON. The automatic follow-up was served by Astra and rendered REVIEWED 697 in the originating chat. No real user chat was needed. A separate layout run checked save, reload and removal plus control bounds at widths of 390, 768, 1024 and 1440 CSS pixels.

The browser test exposed problems the scripted phase sequencing misses. An empty optional batch was misread as a multi-worker request, the subscription transport reduced a user-defined output schema to an empty object, and the handoff wrapper contained a credential-like substring. The fixes preserve explicit empty tool scopes, allow open worker schemas on the Codex route and reword the fixed review prompt. The privacy classifier still rejects a report containing a secret marker.

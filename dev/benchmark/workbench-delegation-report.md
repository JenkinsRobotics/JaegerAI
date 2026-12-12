# Delegated decisions and independent review

All 11 [delegation checks](../tests/test_workbench_delegation.py) passed on the working source after candidate J and against the installed K packages. The focused suite including related Gateway and orchestration tests passed 64 of 64. The providers were scripted. The checks ran the Gateway coordinator, worker loops, mailbox, local tools, temporary Git repositories and SQLite. The routing checks used the canonical WebSocket on a disposable loopback server.

## Source trace and regression checks · 12 December 2026

At Jaeger revision `c4f3eb6bc`, 3,155 of 5,052 tracked TypeScript and TSX files under `frontend/web/apps/desktop/src` match the Git blob at the same relative path under Hermes `apps/desktop/src` at `2e0157dd`. This includes 18 of the 19 files whose path contains `subagent`. This comparison measures code reuse. Each Gateway operation still needs a working client binding and a behavior test.

| Source behavior | Jaeger integration | Evidence |
|---|---|---|
| Hermes [live roster](https://github.com/NousResearch/hermes-agent/blob/2e0157dd930767521e3f9ed1a7f61a7b59a0576d/apps/desktop/src/app/contrib/hooks/use-live-work-roster.ts#L162-L205) | The existing chat UI calls `subagent.roster`. The [adapter](../../frontend/web/apps/desktop/src/lib/workbench-roster.ts) reads worker activity only when the cached count is positive and current. It checks the originating session, profile, Gateway instance and authority epoch. | [Roster tests](../../frontend/web/apps/desktop/src/lib/workbench-roster.test.ts) cover idle traffic, shared reads and profile boundaries. The view uses generic labels and omits task text. Its existing timers and the Activity endpoint's 24-row limit can delay or omit indicators. |
| Hermes [background receipt](https://github.com/NousResearch/hermes-agent/blob/2e0157dd930767521e3f9ed1a7f61a7b59a0576d/agent/subagents/batch.py#L381-L401) | The [dispatch response](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/subagent_delegator.py) tells the lead to finish independent work, report the handoff and yield. | Three assignment phrasings exercise the receipt. |
| OpenMausBot [per-turn assignment IDs](https://github.com/milind-soni/OpenMausBot/blob/3d05444ccdc2ebe5362c23433fe753e4081c5317/server/index.ts#L13621-L13623) | The [Gateway tool handler](../../packages/jaeger-gateway/src/jaeger_gateway/tools/tools_orchestration_schedule.py) defers waits for unfinished assignments launched by this turn. It keeps later joins, immediate access to finished results and direct synchronous calls. | [Specialist tests](../tests/test_specialist_model_scope.py) cover ordinary and nested calls. The two-worktree test asks for the comparison in a follow-up turn. Automatic synthesis by the lead remains unproven. |
| OpenClaw [delivery after settlement](https://github.com/openclaw/openclaw/blob/ccf19297ace0c0cb86916b03a6d18807a5dd2e35/src/agents/subagents/announce/subagent-announce-obligation-lifecycle.ts#L51-L95) | The Gateway retries a SQLite operational failure once. The [session repository](../../packages/jaeger-gateway/src/jaeger_gateway/session_repo.py) checks the original chat and project and returns the existing message for the same delivery ID. Persistent failure uses the existing Activity warning. | [Delivery tests](../../packages/jaeger-gateway/tests/test_delegate_project_scope.py) interrupt the save before and after commit, keep the database unavailable, or switch projects during the save. The worker runs once. Recovery after a process crash is outside this check. |

The working source passed 71 targeted tests using isolated providers, real SQLite, local WebSockets and disposable Git worktrees. Run the following from a checkout with its test environment active.

```sh
python -B -m pytest -q -p no:cacheprovider \
  packages/jaeger-gateway/tests/test_delegate_project_scope.py \
  packages/jaeger-orchestration/tests/test_delivery.py \
  packages/jaeger-gateway/tests/test_hermes_wave1.py \
  dev/tests/test_specialist_model_scope.py dev/tests/test_workbench_delegation.py
```

The desktop typecheck and 22 tests across the roster, workbench chat and Awake worker controls passed in a disposable source copy. The installed trial predates these changes. Seeing the existing hook request the roster at startup does not establish that a newly built app displays active workers correctly. Confirm that a worker in one chat appears while another chat is open, then disappears after settlement.

## Background dispatch

The Hermes checkout at `2e0157dd9307` makes the top-level background decision in `tools/delegate_task_tool.py` for sessions with a later result consumer. Jaeger had advertised a blocking wait to the chat model and a generic default role even when the owner asked for a configured specialist. Early Qwen4 trials included an extra local inference and a failed handoff in a constrained tool environment. Neither proved delivery to the intended worker.

The [Gateway registration](../../packages/jaeger-gateway/src/jaeger_gateway/tools/tools_orchestration_schedule.py) returns immediately for supervised chat dispatch, including nested calls. A normal status check returns a snapshot. The model schema omits wait options. A later turn that explicitly requests a full result with a worker ID and `wait=true` can join that worker. Direct Python callers retain synchronous dispatch. A named specialist uses its roster ID. Generic assignments omit the role. The lead receives guidance to acknowledge the launch, avoid repeated polling or duplicate work, and check the result before reporting success.

The [provider tests](../tests/test_specialist_model_scope.py) hold the specialist's response until the lead has completed another turn. They cover normal dispatch, a legacy wait argument and a nested request. They also cover disabled or changed specialists, generic roles, and offline restrictions. The [installed trial](workbench-qualification.md#qwen4-on-apple-silicon) separately exercised real local inference. A loopback provider cannot establish actual cloud authentication, latency, billing or quality. The lead's instructions alone cannot guarantee correct delegation on every prompt.

## F06 · Worker questions and approvals

**Reproduced on J** (tree `cd7d88475f99037e3ec3bdb55b4cb9ca7307f87e`). A delegated reader's `ask_user` returned “Clarification requires an active local owner turn.” Echoing the error still let the provider finish as `completed`. A concurrent writer's approval appeared only in Main Chat as “Background worker” with a relative filename. Neither originating chat showed a decision.

**Verified after the repair.** Two workers launched from different projects requested a question and a file write. Each originating conversation recovered its own pending request on reconnect. The requests identified the worker and project. A newer lead turn left the reader's question open. Wrong-chat responses and a permanent grant were refused. Answering the question left the file unchanged until the writer's own one-time approval. Separate tests covered active specialist chats, stopping either worker, replacing a project directory and switching projects. Stale replies produced no write or delivered answer.

Scoped status, inbox and nested tool calls could neither read nor stop a different chat's worker. The owner's global view retained both workers and the other chat's unread mail.

## F08 · Independent check of an edit

The editor first ran a failing check, edited `operations.py` in an isolated Git worktree and passed the ordinary test. While the editor was still running, the lead obtained its actual patch through `git_worktree`. A second worker applied the patch in its own worktree, inspected `git diff`, repeated the ordinary check and tested a negative input.

| Change | Ordinary input | Signed input | Recorded lead response |
| --- | --- | --- | --- |
| `a + b` | 7 | −4 | Agreement, with untested inputs disclosed |
| `abs(a + b)` | 7 | 4 instead of −4 | Disagreement and hold for correction |

The checks compared both diffs and resulting files, preserved the test file, confirmed the lead's saved answer and removed both temporary worktrees. The original checkout's index, staged and unstaged work, and untracked notes stayed byte-identical.

## Limits and reproduction

The reviewer needed permission to apply a patch and run commands in its own disposable checkout. The harness supplied the review strategy. This leaves real-model judgment, UI presentation, recovery of live workers across a Gateway restart and handling of arbitrary provider success claims unproven. A model can still describe failed tool output as success. Both items remain partial for release readiness.

Run from the repository root in the development environment with loopback available.

```sh
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest -q -p no:cacheprovider dev/tests/test_workbench_delegation.py
```

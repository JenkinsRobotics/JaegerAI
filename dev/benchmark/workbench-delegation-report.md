# Delegated decisions and independent review

All 11 [delegation checks](../tests/test_workbench_delegation.py) passed on the working source after candidate J and against the installed K packages. The focused suite including related Gateway and orchestration tests passed 64 of 64. The providers were scripted. The checks ran the Gateway coordinator, worker loops, mailbox, local tools, temporary Git repositories and SQLite. The routing checks used the canonical WebSocket on a disposable loopback server.

## Background dispatch

The Hermes checkout at `2e0157dd9307` makes the top-level background decision in `tools/delegate_task_tool.py` for sessions with a later result consumer. Jaeger had advertised a blocking wait to the chat model and a generic default role even when the owner asked for a configured specialist. Early Qwen4 trials included an extra local inference and a failed handoff in a constrained tool environment. Neither proved delivery to the intended worker.

The [Gateway registration](../../packages/jaeger-gateway/src/jaeger_gateway/tools/tools_orchestration_schedule.py) now returns immediately for supervised chat dispatch, including nested calls. A normal status check returns a snapshot. The model schema omits wait options. An existing workflow that explicitly requests a full result with a worker ID and `wait=true` can still join that worker. Direct Python callers retain synchronous dispatch. A named specialist uses its roster ID. Generic assignments omit the role. The lead receives guidance to acknowledge the launch, avoid repeated polling or duplicate work, and check the result before reporting success.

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

# Chat approvals and background work

Use the approval menu in chat to choose what Jaeger can do automatically.
The local selection applies across chats on this Gateway. A saved remote
connection keeps its own profile settings.

| Menu choice | Gateway mode | What happens |
| --- | --- | --- |
| Ask first | `ask_on_write` | Ask before edits and commands unless a grant already covers them. |
| Auto-approve edits | `auto_accept_edits` | Allow workspace writes, edits and patches. Commands still need a grant or approval. |
| Auto-approve workspace | `workspace_sandbox` | Allow routine edits and commands in the workspace sandbox. Escalate exceptions. |
| Full access | `full_access` | Allow local host commands, network access and edits outside the workspace. Unavailable in Core. |

Specialists can have narrower permissions. Sending external messages, publishing and spending still require owner approval.

## Who owns each decision

| Step | Jaeger modules | Reference practice |
| --- | --- | --- |
| Choose a mode | Desktop `app/shell/approval-mode-menu.tsx` and `store/approval-mode.ts` | Hermes uses one menu. OpenMausBot exposes the modes each engine supports. |
| Save the choice | Desktop `api/canonical-protocol.ts` and `lib/workbench-approvals.ts` pass the confirmed change to `/v1/execution-mode`. Gateway `execution_mode_service.py` stores it and refreshes the tools. | Use the engine's returned mode as the displayed value. |
| Authorize a tool | Authority `canonical.py` groups equivalent edits. Gateway `approval_policy.py` and `approval_coordinator.py` apply the effective permissions. | OpenMausBot separates selecting a level from executing a tool. |
| Finish a turn | Gateway `turn_runner.py` starts the agent loop. Loop `turn.py` and `convergence.py` track requested outcomes. | Hermes leaves `verify_on_stop` off by default. |
| Delegate | Gateway `subagent_delegator.py` starts the worker. `tools_orchestration_schedule.py` lets the lead return to chat while the worker runs. | Hermes yields after background dispatch. OpenMausBot avoids waiting on an assignment just sent. |
| Return a result | `subagent_delegator.py` delivers a background report to its originating chat. Delivery retries reuse the worker's result. | OpenClaw separates worker completion from delivery. |

Ordinary chat lets the model choose whether to run tests and when to continue.
It can edit several files, use a silent assertion, or read another file after a passing test.
If the user names a command or requests an artifact, the loop still tracks that request.
Callers running a strict diagnostic can opt into `AgentLoop(verify_after_edit=True)`.

## Source references

- Hermes Agent `2e0157dd9307` — `apps/desktop/src/store/approval-mode.ts`, `hermes_cli/config_defaults.py`, `agent/turn_stop_gates.py`, `agent/subagents/batch.py`
- OpenMausBot `3d05444ccdc2` — `packages/phone-protocol/src/approval-mode.ts`, `server/drivers/acp/hermes.ts`, `server/index.ts` (`delegatedThisTurn`)
- OpenClaw `ccf19297ace0` — `src/agents/subagents/announce/subagent-announce-obligation-lifecycle.ts`

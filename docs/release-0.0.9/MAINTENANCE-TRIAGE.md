# 0.0.9 maintenance: Gateway available, room silent

Treat host availability, room authorization and reply delivery as separate checks. A green health endpoint cannot close a missing-reply incident.

## Reproduce without changing state

1. Run `./jaeger status` and `./jaeger doctor`. Compare the listener to the active app or service owner. Record the installed revision and frontend receipt separately from the checkout. A missing service label alone does not establish downtime; do not start a second instance.
2. On the host of the affected discussion, correlate the user event with the member's driver task and terminal event. Record only sequence, status and reason. Do not export prompts, grants, private messages or account data.
3. For `turn.deferred` / `member_unavailable`, check the member link before debugging inference. If `needs_reauthorization`, use the supported owner reauthorization flow for the existing member and room. Do not edit databases, extend grants manually, recreate the room or replay old turns. If the cause of invalidation is unknown, keep it open.
4. After authorized recovery, use one fresh, harmless addressed turn. Require the intended member's reply exactly once in the original room, a settled task, and no duplicate after reconnect. A response from another member is not a pass.

## Patch and handoff criteria

- Reproduce each defect on a recorded base. Commit the regression and minimal fix together. Use isolated state for expiry, revocation, restart, duplicate and E-Stop tests. A revoked link must stay blocked.
- Verify startup recovery separately from room recovery. Do not restart an active installation to reproduce a fault without owner coordination.
- Before promotion, review the diff against the current release branch, run `./jaeger verify ci` on the candidate, record failures and provide a tested rollback. Keep deployment and publication separate from local commits.
- Transfer maintenance only after Jaeger can independently detect a fault, reproduce it, propose a bounded patch, run tests, demonstrate rollback and report a deliberately blocked case honestly. Independent review and owner release approval still apply.

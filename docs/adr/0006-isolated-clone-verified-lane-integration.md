# 0006. Isolated-clone, verified-lane integration

- **Status:** Accepted as working practice
- **Date:** Lane merges on `0.0.9-dev` are dated 2026-12-28; the Live Work integration is dated 2026-12-28.
- **Sources:** root [`ARCHITECTURE.md`](../../ARCHITECTURE.md) §4; [`AGENTS.md`](../../AGENTS.md) Golden Rule 7; git history; handoff `live-work-view-2026-12-28/final-golive.md`.

## Context

Several agents work on Jaeger at the same time. Editing the shared checkout directly risks mixing unfinished work and losing someone else's changes.

## Decision

Each lane works in its own isolated clone or worktree on `0.0.9-dev`, without new branches and without pushing. A lane is integrated only after it is verified, for example with `./jaeger verify ci`. Integration happens onto `0.0.9-dev` from the verified lane commits, and nothing is pushed or merged to `master` without the owner's OK.

## Consequences

- The shared checkout stays untouched while lanes work.
- Lanes must not edit files another lane owns, or approval and security policy.
- Example: the Live Work View was built by two lanes against one contract and cherry-picked onto `0.0.9-dev` with zero conflicts, ending at `9db5c2a91` after integration fixes.
- Git history shows lane merges such as "Merge macapp lane" and "integrate verified projects lane" on 2026-12-28.

## Evidence in the code

- [`scripts/verify.sh`](../../scripts/verify.sh)
- [`scripts/check_health.py`](../../scripts/check_health.py)

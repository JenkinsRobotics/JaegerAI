# Group execution and recovery

The agent loop owns execution limits and synthesis. The Gateway owns the room, speaker selection, permissions and persistence. The WebUI displays the resulting transcript.

## 1. Reliable outcomes

A client can narrow the tool budget down to one call. Each speaker's verdict travels with the group message and the request. An unfinished speaker prevents a successful group verdict. A paused speaker's attributed SQLite transcript row is the checkpoint. Its ID points to the speaker, original request and bounded progress. The checkpoint contains no tool output or private prompt. It is acknowledged only after persistence. Model-written progress is a report, not independent proof.

The group execution regression uses SQLite and the real tool registry to exercise a one-call pause alongside a completed reply.

Chat disables tools, Plan permits only reads and an unavailable mode fails closed. Room preferences cannot elevate session authority. Regression tests try a write in Plan and check Chat tool availability.

## 2. Focused investigation

The current request and each teammate answer enter the model history once. Routing, skills and completion checks use the current assignment. An unaddressed verifier following a mutation gets a read-only verification assignment. Direct no-tools requests bypass the tool loop. Identical adjacent reads in one proposal consume a single call, while different pages, invalid IDs and reads after edits are preserved.

The focused group suite passed 37 tests including an actual write followed by a separate verification read.

## 3. Coordination

A request to divide a review assigns explicit file targets in speaker order when sharing is enabled. These are model instructions, never additional permissions. Named verification tasks stay separate. The ledger includes successful read basenames and counts without file contents. Independent reviews omit current-round peer replies and ledger entries. Neither case suppresses similar mandatory conclusions. Prior edits still constrain the next speaker.

Primary memory uses the memory service only on eligible owner turns with explicit room sharing and recall enabled. Tests cover the opt-ins, privacy, file division, and suppression of peer context. The focused group suite passed 38 tests and all 13 execution tests passed after adding the memory regression.

## 4. Owner-directed recovery

An authenticated owner can say “Continue” immediately after an unfinished review. The session stores request references, room, workspace, speakers and restrictions. The Gateway looks up the original task within the last 100 visible records after the context reset. The transcript supplies durable speaker receipts. A fresh runtime can continue only unfinished members, link to prior checkpoints, and require new successful tool evidence before marking completion. A successful tool call alone does not prove a model's conclusion.

The recovery path is read-only and preserves disabled tools and offline scope. It never inherits approvals. Unknown outcomes and interrupted write-capable runs require reconciliation. A read-only interruption can recheck work not yet committed to the transcript. This is explicit continuation, with no background polling or automatic restart of a stopped agent.

Regression checks cover reopening SQLite, incomplete results, changed permissions, uncertain outcomes, and recovering the remaining reviewer. The group, loop, parity and hygiene sweep passed 594 tests. The follow-up group, memory, controls and hygiene suite passed 323 tests after cleaning up type and lint findings in touched files.

## Closing a divided file review

For explicit divided file checks, the Gateway compares assigned workspace paths with successful read receipts. Missing reads or an unavailable required speaker prevent completion. Once every reviewer finishes, one text-only follow-up lets the selected lead reconcile the reported facts, credit peers and explain conflicting evidence. The room's discussion, sharing, turn and token limits still apply. With follow-ups disabled, the last reviewer is asked to summarize in their normal turn. Blind reviews remain separate.

Three phrasings and a missing-read case failed before this correction. In an isolated live two-member test the lead replaced a provisional hold with GO after the second speaker checked the 9/9 result. Two file reads and no extra tool calls were recorded. This exercises a sample review, not release acceptance.

## Unattended file checks

Start the owner message with “Review unattended.”, “Run unattended.” or “Continue automatically.” followed by the reviewers and file assignment. The active request is restricted to the existing read_file permission. A new slice requires fresh evidence, the same owner request, room and workspace, a saved checkpoint and no stop. The loop retains its conversation and call counter. The read ceiling is 32, narrowed by the client and effort limits. No polling, approval replay, writes or background restart jobs are created. After a process restart the owner explicitly continues the review.

A regression checks 17 sequential files, two saved boundaries, and a single owner turn. Other tests cover narrower budgets, wrong request IDs and a model ending a review with missing evidence. The first live attempt exposed a premature synthesis instruction after eight distinct reads. In this file-only mode the instruction is deferred to the read ceiling. The per-file limits and repeat detectors remain in force.

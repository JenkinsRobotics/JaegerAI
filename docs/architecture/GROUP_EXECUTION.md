# Group execution and recovery

The agent loop owns execution limits and synthesis. The Gateway owns the room, speaker selection, permissions and persistence. The WebUI displays the resulting transcript.

## 1. Reliable outcomes

A client can narrow the tool budget down to one call. Each speaker's verdict travels with the group message and the request. An unfinished speaker prevents a successful group verdict. A paused speaker's attributed SQLite transcript row is the checkpoint. Its ID points to the speaker, original request and bounded progress. The checkpoint contains no tool output or private prompt. It is acknowledged only after persistence. Model-written progress is a report, not independent proof.

The group execution regression uses SQLite and the real tool registry to exercise a one-call pause alongside a completed reply.

Chat disables tools, Plan permits only reads and an unavailable mode fails closed. Room preferences cannot elevate session authority. Regression tests try a write in Plan and check Chat tool availability.

## 2. Focused investigation

The current request and each teammate answer enter the model history once. Routing, skills and completion checks use the current assignment. An unaddressed verifier following a mutation gets a read-only verification assignment. Direct no-tools requests bypass the tool loop. Identical adjacent reads in one proposal consume a single call, while different pages, invalid IDs and reads after edits are preserved.

The focused group suite passed 37 tests including an actual write followed by a separate verification read.

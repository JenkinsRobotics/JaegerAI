# Jaeger AI 0.0.9 — product scope and acceptance checklist

24 Dec 2026 · Development: `0.0.9-dev`. Core feature expansion: **FROZEN** for release handoff. This is a requirements record, not a list of shipped features. The [beta plan](../../RELEASE-PLAN-0.0.9.md) controls qualification; see [0.0.9 Handoff Sign-Off](HANDOFF_SIGN_OFF.md) for the consolidated branch inventory and sign-off checklist. [Release decision](RELEASE_DECISION_REPORT.md) and [evidence](EVIDENCE_LEDGER.md) remain separate from design intent.

## Final release scope clarification — core freeze & workspace extensions

**Core feature expansion is frozen.** The product we are releasing is the **foundation for a continuously extensible personal AI**, not a fixed collection of every conceivable application.

- **Not mandatory core release blockers:** Project Presence, the workout companion, Apple Fitness+ coordination, exercise coaching, specialized personal workflows, and similar domain experiences are **optional workspace extensions / reference implementations** that Jaeger should be capable of developing and evolving during ordinary daily use. Do **not** delay the release to complete them.
- **Preserve all existing work in place:** Retain existing specialized modules (`workout_session.py`, `routes_presence_workout.py`, `tools_workout.py`, `skills/workout-companion/SKILL.md`, `jaeger-worldview`, Mail Steward, Apple PIM, etc.) as optional extensions, reference implementations, or starter modules. Do **not** introduce destabilizing architectural refactors during the release freeze merely to relocate existing code.
- **Foundational priority:** Jaeger must reliably **discover capability gaps in conversation**, offer to build the missing capability in the user's workspace, and independently **create, test, register (with owner approval), operate, maintain, upgrade (with snapshotting), disable, and roll back** modular Python workspace extensions (`<state_dir>/plugins/<id>/`) without modifying or rebuilding the shared Jaeger AI core. See [Extension Guide](../EXTENSION_GUIDE.md).

## Identity contract — decided

Jaeger AI is the platform. **Jaeger** is the primary Agent’s default name. Dispatcher is its role, not another worker. The owner can change its name and assign a Character. A fresh install contains no previous owner’s persona, enrollment, chats or credentials.

| Term | Boundary |
|---|---|
| Agent | Persistent worker with stable ID, role, scoped tools, permissions, memory, task ownership and model policy. “Bot” is a compatibility synonym. Do not build a second registry. |
| Subagent | Temporary assignment with parent, deadline, narrower or equal scope and result. A resumable checkpoint is not a permanent roster entry. |
| Character | Optional reusable personality, voice, avatar, gestures and style. No credentials, independent jobs or authority. A second independent droid needs its own Agent, not just another skin. |
| Session | A conversation owned by an Agent; changing names, Character or model must not fork history. |
| Skill / module / model | Procedure / replaceable capability / inference engine. None implicitly creates a worker. Hardware access is authorized separately from appearance. |

**Open:** permanent specialist names and number. Engineering, verification and operations are possible roles, not approved default profiles. Never infer a migration or deletion from this decision.

## First integration slice — one identity across clients

Source inspection on `4f765c6af`: `jaeger_cognition/characters.py` has distinct CharacterCard and SpecialistAgent types. Gateway `runtime_modules/character_catalog_service.py` resolves a character and a built-in specialist separately but can fall back to the active identity character. `routes_agent_profiles.py` persists Nexus profiles separately; `phone_profiles.py` projects enabled agent rows and understands legacy bot metadata. `runtime_modules/subagent_delegator.py` still binds SpecialistBot. These are not proof of one consistent lifecycle.

- [ ] Trace one stable ID from creation through Nexus, phone, worker admission, task receipts and restore. Map existing IDs explicitly; detect collisions, preserve old `bot_id` reads and wire names. Keep Office roles, peers and temporary workers out of the permanent roster unless explicitly eligible.
- [ ] Rename the dispatcher, attach a character, swap it, remove it, restart and reconnect. Verify same main thread, side chats, task owner, memory, model pin, permissions, approvals and E-Stop. Verify a second agent sharing the character cannot read the first agent’s history. An imported character must not change tool scope.
- [ ] Disable a specialist during assignment; reject stale dispatch. Resume an authorized child once, retain evidence and retire it without creating a permanent phone chat. Test upgrade from old IDs and rollback without data loss.

## Beta blockers — prove on the same release candidate

| ID | What the customer must be able to do | Required proof |
|---|---|---|
| B1 Mac | Install by double-click, onboard without a developer setup, open, quit and recover. | Signed/notarized package, clean Mac, menu item and gateway agree; no orphan capture or duplicate workers. Upgrade, backup, restore and rehearse rollback to a distinct known-good build. |
| B2 Intelligence | Connect one qualified subscription, select an available model and complete a real tool task. | Verify actual responder, usage, limits, receipts, expiry and recovery. No silent conversion to paid API or IDE use. Unknown capacity blocks automatic use. |
| B3 Phone | Connect the unchanged Hermes iOS app privately to Jaeger as an independent server. | With Hermes unavailable, exercise discovery, Jaeger login/refresh, socket negotiation, roster, home, paged history including `api_content`, model selection, send/stream, interruption, Wi-Fi ↔ cellular resume and revocation. Reject foreign tokens; no borrowed chats or credentials. |
| B4 Saved work | Correct a plan, deny a write, then approve once and reopen it after restart. | Run the [day-plan scenario](../plans/2026-12-19-jaeger-009-beta.md). Verify no denied write, corrected file, one receipt, matching run, approval and session on both clients. |
| B5 Release | Trust the installed build, not a demo. | Full clean suite and CI, installed 27-task evaluation, workday soak, interruption/privacy checks, independent novice walkthrough. Reconcile broader 80-journey regression inventory separately. Inspect packaged bytes, dependencies and checksums. Invalidate affected evidence on change; match claims to proof. Owner sign-off before publication or cutover. |

## 0.0.9 workstreams and fixes — not all beta promises

| Area | Work to preserve or finish | Acceptance check |
|---|---|---|
| API compatibility | One inventory by operation, role and owning capability. Reference snapshot: 429 HTTP, 271 RPC, 82 events, 21 server requests. Aliases separate. | Record schema, errors, auth, effects and event order. Reconcile candidate map against current source. No success credit for stubs, denials, empty placeholders, source matches or desktop-only results on phone. |
| Nexus | One typed client, same gateway data as phone. Permanent chats, independent side threads, group chats, tabs, attachments, model picker and settings in place. | Fix nested app launch, dialog focus/Escape, clipping, conflicting login indicators, duplicate empty states and sluggish compose. Verify reload, mobile width, attachment recovery and no cross-agent leakage. |
| Tasks and peers | Owner-scoped Kanban, clear assignment, progress, comments, retries, recovery and independent review. Separate external peers from native agents. | Check paired access with explicit scope, not owner elevation. No duplicate handoff, stale success or lost task after restart. Verify selected peer resumes the right conversation. |
| Modular intelligence | Swap providers, local models, specialist networks and deterministic solvers behind capability interfaces. | Run the same task after swapping. Exercise offline compaction in the real loop with network denied. Rank by role quality and cost after checking shared windows, reserves and reset; test reversed model order, exhausted pools and outage. |
| Reliability | Scoped approvals, bounded retries, stuck-loop stop, delivery ledger, worktree isolation, supervised browsing, backup and recovery. | No repeat effects after reconnect, lost acknowledgement or cancellation. Measure response delays, preserve conversation context and distinguish a browser tool from a working WebUI. |
| Droid | Safety and E-Stop first; two-way voice, local speaker isolation, presence, real camera/eye, deck and lighting as adapters. | Capture off by default. Demonstrate stop, release, reopen, one audible reply, interruption without truncation, visible reason for muted turns, real frame and key action. Require sustained 60-minute proof before promoting live media. Experimental features may stay off. |
| Perception | Fast local detection, tracking and prediction separate from slower language reasoning. | Measure latency, misses, thermal load and dropped frames on target hardware. Target ~30 updates/s, compact observations ~1/s; not a performance claim. One heavy resident model at a time on 32 GB. |
| Knowledge | Local provenance, retrieval, corrections, session continuity and opt-in notes/media intake. | Distinguish fact, prediction and proposed action. Retrieve the right source after restart. Verify capture and linked actions before any authorized source cleanup; no automatic history deletion. |
| Optional add-ons | Editable settings, visible state, start/stop and no dependency on an open chat. Mail Steward: local advisory labels, protected mail, exact approved same-account filing with undo. | Save → reload → observe worker → disable. Fix missing client binding, rule category loss, mapping loss and numeric input. Validate with fictional data before any live filing. No model move authority. |

## Not a release commitment

Full parity is a tracked target, not inferred from the beta scenario. Extra web tabs, another external server, finance pilots, CAD automation, custom hardware sizing and channel production are separate backlog items. No required Hermes runtime, modified phone client, hard-coded personal identity or new legacy runtime. Keep [retained features](FEATURE_RECONCILIATION.md) and [known limitations](../../KNOWN-LIMITATIONS.md) under review. Record each result against its exact build and client, with a separate reviewer and rollback path.

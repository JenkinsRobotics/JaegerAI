# Jaeger autonomy roadmap

Objective — become the strongest local-first assistant at completing authorized work without supervision and proving the outcome. This is a product objective, not a current ranking. Keep one Gateway as task owner, in-process workers, SQLite WAL, and the existing package boundaries.

| Stage | Scope and package ownership | Acceptance gate |
|---|---|---|
| 1. Correct completion and handoff | Orchestration handles required children, pending questions, and settlement. Gateway verifies declared artifacts, records results, and delivers to the owner’s chat. Existing Contracts and Evals carry and check the receipt shape. | Missing artifacts, failed required children, interrupted and inconclusive outcomes cannot pass as verified. Inject a stop after the persisted result and verify one receipt and one handoff, without executing the work again. |
| 2. Reliable routines | Extend the existing Gateway scheduler and Orchestration DAG. Define when to run once, skip stale runs, or replay bounded occurrences. Add event triggers that deduplicate by event identity, repair abandoned leases, and preserve provenance. Harden existing Checkpoints, Reliability and Models paths for resume, bounded fallback and owner-first scheduling. | Repeated interrupts, stale or duplicate triggers, provider failures and paused series never cause an extra execution, strand a dependency, or silently skip an authorized occurrence. |
| 3. Team controls and proactive work | Improve reusable workflow templates, required and optional handoffs, pause, redirect, cancel, resume, scoped approvals and revocation. Use Cognition, Memory and Skills for check-backs and maintenance proposals. Keep real action admission in Authority and Gateway. | Exercise an actual tool workflow from scheduled activation through an owner question, answer and revocation. E-Stop, budgets and resource limits hold across restart. |
| 4. Observable work | Make task and delivery receipts visible in the existing run history. Distinguish execution, result verification, delivery, and unknown external effects. Extend the existing Channels delivery lane and let eligible failed handoffs retry without redoing work. | Delivery failure and ambiguous external outcomes are distinguishable. Retries do not duplicate externally visible effects. |
| 5. One Office behavior model | Route real task and presence states through Realtime. Use the existing Office package and Avatar for a shared activity/room policy with per-agent overrides, separate from 2D and 3D renderers. Extend Gateway presets with preview, approval and rollback for layout and asset authoring, including Blender when available. | The same task drives the same behavior in both views. Switching views does not start work. A chat-authored draft can be previewed, validated, applied and rolled back without affecting task ownership. |
| 6. Comparative qualification | Evals runs the same jobs against local Jaeger, OpenClaw, Hermes Agent and OpenMausBot, using pinned revisions and matched model/tool capabilities when possible. Capture actual artifacts, receipts, runtime versions, interruption points, approval outcomes and handoffs. | Publish the raw outcomes and scorecard. Claim first place only if measured on the suite. Distinguish local code, test instances and shipped/runtime versions. |

## Qualification suite

Pass/fail checks include scheduled work while idle, dependency handling, operator approval and re-entry, cancellation, provider unavailability, crash before execution, crash after a persisted result, no duplicate effects or deliveries, and an independently verified final artifact. Measure successful completion, operator interventions, time to verified result, and recovery across repeated trials. An unauthorized action or false-completion claim fails that scenario regardless of timing.

Use isolated runtime state, no production accounts or live external deliveries, and no deployment as part of these trials. For external effects, use an instrumented test receiver that counts stable delivery identities.

## Implementation order

Land the completion and recovery path before enabling additional autonomous triggers. Then add routine policies and team controls, receipts and Office behavior, and qualify the integrated product. Build replacement packages only if a truly independent capability warrants one. Do not import donor runtimes into the Gateway.

## Development interfaces

- Scheduled jobs and Task Board items may declare `completion: {"artifacts": ["report.md"]}`. A receipt validates readable, nonempty files and stores their SHA-256 hashes. Optional `checks: [{"path":"report.json","pointer":"/tax_total","equals":62.4}]` inside a contract compares values in a declared JSON file to reviewed expectations. A file-only receipt does not grade the contents or prove when the files were created. Older jobs still run and are marked unverified when they have no completion contract.
- In local Main Chat, `propose_work_plan` can draft requested long-running work or suggest an inferred opportunity. The Gateway binds the plan to the stored chat message. Inferred plans require initiative in balanced or proactive mode. The idle fallback reviews eligible priority-one legacy cards at most once per 30 minutes. Neither path dispatches a suggestion, and old keyword-generated goals no longer queue implicitly.
- Under **Assignments & autonomy → Work plans**, review the source, dependencies, output files, and any JSON expectations, then approve or dismiss. Approval atomically enqueues the steps on the existing DAG. The local-owner API lists plans at `GET /v1/autonomy/board/plans` and accepts `{"move":"run"}`, `pause`, `resume`, or `dismiss` at `POST /v1/autonomy/board/plans/{id}`. Pausing prevents new steps and check-backs, but lets active work settle. Before a dependent starts, the Gateway rechecks its inputs against the receipts. Plans do not grant permission for external effects.
- Scheduled jobs support `missed_runs` with `{"mode":"run_once"}` (default), `{"mode":"skip","grace_seconds":120}`, or cron-only `{"mode":"catch_up","max_runs":3}`. Late skipped occurrences do not execute. The failure behavior is unchanged for genuinely failed recurring executions.
- Owner-local integrations can configure a fixed prompt through `PUT /v1/autonomy/event-routines/{id}` and POST `{"event_id":"unique-id"}` to `/v1/autonomy/event-routines/{id}/events`. Event bodies never supply instructions. An identical event ID is deduplicated across restart. Disabling a routine cancels pending occurrences and fences claimed occurrences that have not started. It does not rewind one already running.
- Owners can save, list, and run templates under `/v1/autonomy/board/templates`. Templates accept symbolic dependencies and optional artifact contracts. Standalone assignments support pause and resume through the existing assignment message endpoint. A running worker must acknowledge a pause. Possible external effects are held for review.
- Owner-chat handoff is committed with the scheduled result. The Channels approval endpoint accepts `{"retry":true}` once for a transport that explicitly reports it never attempted the send. An uncertain delivery cannot be replayed with that flag.
- Office can preview draft **motion** locally and undo an owner’s last preset activation. It uses the same motion rules for both render views. Chat can already save an inactive preset and validate PNG/GLB handoff assets. Full layout/asset rendering preview and an end-to-end Blender authoring session are separate acceptance work.

## Evidence and open qualification

The current development tests exercise the actual RunCoordinator, Task Board dispatcher, local event-routine admission, approvals, and persistence. One test exits a child process inside the delivery transaction after the turn result was already committed. Reopening the database preserves the run ID, independently verifies the file, and produces one chat delivery receipt. Tests also cover false completion, failed required children, check-back deduplication, provider error classification, and the distinction between known-not-sent and uncertain delivery.

Artifact receipts support file and declarative JSON value checks, not general semantic grading or arbitrary build/test commands. Standalone assignments can pause and resume, but this does not add equivalent running worker pause to the Office inspector. The comparative scorer exists. Treat live trial rankings as scoped to the measured workloads and builds, with unavailable competitors left unranked.

### Live scheduled handoffs

The Gateway commits the scheduled result and the chat message together. It then emits a separate `scheduled.result` session event using the existing session generation, without opening a run, settling an active turn, or attaching the notice to its streamed reply. Both clients deduplicate by the persisted message ID. A restart uses history as the durable recovery path.

The regression suite checks a connected SSE client during an active foreground turn, reconnect from just before and just after the notice, competing settlement calls, missed and recovered occurrences, and an actual process exit before handoff. Compare correct work artifacts independently of notification delivery and independently of the agent's success prose.

## Evidence still required

The repository tests cover Gateway mechanics with deterministic fixtures, including a failure injected between result persistence and handoff. These tests are not trials of competing assistants or evidence from an installed release. Remaining qualification includes actual matched-model runs with the competing runtimes, a live provider-outage and recovery exercise, an operator-facing test of all controls, checking the quality of real generated deliverables, and a live Blender-to-Office render round trip. These are required for a comparative ranking claim.

## Owner modeling and prediction

**Settings → Profile & Identity → Owner profile** keeps a private, editable
`owner_profile.json` beside the existing identity file in the Gateway state directory.
Turning on learning records clear first-person statements from authenticated local Main Chat
with the source message ID. These are reports, not diagnoses, standing orders, or
confirmed facts. You can confirm, correct, or remove them, and edit goals, values, routines,
skills, interests, constraints, support preferences, and decision patterns directly.
A confirmed entry stays out of model context unless you individually share it with
Main Chat. The selected model can be a cloud provider. Removing a profile entry does
not erase the source conversation, prior model outputs, or the Work Plans ledger.

Agent directive: predict to help the owner make and carry out their own decisions,
not to capture attention. Consider capability, opportunity, and motivation separately.
Distinguish uncertainty, a contrary observation, and what action would still help
if the prediction is wrong. Existing owner instructions, approvals, and the resource
governor always take precedence.

The first forecast concerns the next decision on an inferred plan over 24 hours:
approve, dismiss, or no decision within the window. Only completed windows in the last
90 days enter the baseline. There are no numeric probabilities before 12 samples.
A smoothed base rate is not a calibrated general-purpose user model. Compare future
time-ordered predictions against a simple baseline with Brier scores and reliability
plots before expanding to finer contexts. The resource governor permits at most two
illustrative preparation units when idle and pressure is nominal, one under elevated
pressure, and none under high or unknown pressure, while busy, or on E-Stop. This
ranks advisory branches only. It does not enqueue work, change permissions, or run
another model.

Reference patterns, not new runtime dependencies:

- [Letta MemFS](https://github.com/letta-ai/letta-docs-md/blob/main/concepts/memfs/index.md)
  separates editable human memory from the agent persona and keeps deeper evidence out of active context.
- [Mem0](https://github.com/mem0ai/mem0) is a reference for selective extraction and persistent memory.
  Jaeger uses its existing source messages and its own local, reviewable projection.
- [COM-B](https://discovery.ucl.ac.uk/id/eprint/1305716/1/1748-5908-6-42.pdf) separates skills and
  circumstances from motivation. Jaeger adapts this as a guard against mind-reading.
- [scikit-learn probability calibration](https://scikit-learn.org/stable/modules/calibration.html)
  provides a reference for scoring and calibration if and when enough real outcomes are collected.

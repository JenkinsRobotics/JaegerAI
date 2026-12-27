# JaegerAI 0.1.0 qualification framework

Baseline 2026-12-26 · 66bca550d + working edits · release status: NOT QUALIFIED

This is a coverage map, not a pass report. FAIL = observed defect; PARTIAL = narrower prior evidence; OPEN = no end-to-end receipt on this baseline. Every row needs a named owner, exact source/build and environment, fixture, expected vs observed outcome, test exit and redacted evidence path before marking PASS. Record blocked hardware separately. Reopen dependent rows after changes. A skipped, interrupted or stale run cannot close a gate.

## Donor evidence → design choice

Paths relative to ../donor-repos. Read source, not live donor runs. Adapt contracts, not donor runtime dependencies.

- OpenClaw ccf19297ace: `src/media/image-ops.ts` exposes JPEG resizing; `scripts/test-ios-chat-attachments.sh` exercises a native client against loopback without a provider. Split device/transport proof from actual vision proof.
- OpenCode 68ea328d: `packages/app/src/composer/retry.test.ts` distinguishes changed images from restored drafts; `packages/app/src/session/composer/queue-machine.ts` tracks attempts and ambiguous timeouts. Retry the full immutable message, not its text.
- Hermes Agent 646c982ea7: `tests/conformance/persistence/test_cell5_delivery_outbox_exactly_once.py` counts observable deliveries across crash windows. Uncertain sends can duplicate; reconcile or visibly label recovery. Never promise exactly-once external delivery on a timeout.

## P0: photo delivery contract (partially implemented)

**Working tree, not installed proof:** `frontend/nexus/src/chat/controller.ts` now passes `retryImages` on retry. `frontend/nexus/src/gateway/index.ts` runs `fitPhotos` but still sends inline images and generates a fresh `input_id` per send. A lost acknowledgement followed by retry could duplicate an accepted turn. Test reconciliation separately from intentional regeneration. Gate 01 remains unclosed.

**Pre-repair baseline:** Nexus `frontend/nexus/src/chat/Composer.tsx:46,240–280` accepts four 6 MiB images and drains before confirmation. `controller.ts:570–598` sends images initially but retries text alone. Gateway `packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py:1404` inherits the [aiohttp WebSocket default](https://docs.aiohttp.org/en/stable/web_reference.html#aiohttp.web.WebSocketResponse) of 4 MiB. `server.py:392` sets 40 MiB for HTTP bodies, not socket messages. A 3 MiB binary already becomes 4 MiB base64 before JSON. Check each phone transport separately.

1. Stage an immutable session-bound draft with a stable message ID and ordered media. Check counts, total bytes, type, dimensions and decoded pixel budget. Normalize orientation; bound preview size; offer resize or explicit rejection without silently stripping images. Handle HEIC explicitly.
2. Evaluate extending the authenticated session attachments route in `routes_document_uploads.py:134` for binary images. Do not assume document support implies vision. Stream under quotas, validate actual content, isolate by owner/session, return opaque IDs. Expire abandoned uploads; pin media while referenced. No raw photos in logs.
3. Send text + IDs over the socket, revalidate access and vision capability, reject unsupported routes visibly. Keep old clients bounded; advertise limits. Persist acceptance and deduplicate by owner/session/message ID in one SQLite transaction before acknowledging. Reject different payloads under the same ID.
4. Draft → uploading → pending → accepted → completed. Remove from outgoing queue only on durable acceptance. On rejection retain draft; on lost acknowledgement reconcile by ID before replay. Changed payload = new ID. Track downstream failure separately from intake. Cancel must not silently resend.
5. Prove with synthetic JPEG/PNG/HEIC, rotated and corrupt files, one and four photos, image-only, 3 MiB and 6 MiB ±1 byte and aggregate overflow. Interrupt upload, drop acknowledgement, restart, retry twice, switch sessions and expire media. Assert exact attachment order/content, one accepted turn, no cross-session leakage, no lost draft. Test real Nexus and iPhone against loopback, then a vision model reading a random visual token absent from text/filename. Require explicit rejection on text-only fallback.

## System gates

Package names omit `jaeger-`. Each gate needs normal operation, a forced failure, and recovery. P0 first; P1 before daily use; P2 before claiming that integration supported.

|Gate|Priority/status|Packages and surfaces|Observable acceptance test|
|---|---|---|---|
|01|P0 FAIL|gateway, protocols, channels, vision, Nexus, iPhone|Run photo contract above plus offline reconnect and queued text after a failed image.|
|02|P0 OPEN|authority, contracts, tools, mcp, acp|Allow scoped fixture; deny expired or wrong-session grants; cancellation and restart produce zero unapproved effects.|
|03|P0 PARTIAL|reliability, checkpoints, events|Crash before/after commit; restart twice; compare event order, claims, terminal receipts and visible effects. Check integrity plus restore from backup.|
|04|P0 PARTIAL|macos, standalone installation, CI|Fresh isolated install, upgrade, rollback and reboot without donor paths. Match running commit and authenticated bundle. Require clean `./jaeger verify ci` exit 0; interrupted CI and a single artifact regression pass do not qualify.|
|05|P0 OPEN|hardware, droid, satellite, choreography|Simulator first: stop, timeout and reconnect prevent stale movement; verify camera/mic release. Physical motion only in an approved supervised run.|
|06|P1 PARTIAL|models, orchestration, Dispatch|Switch local/remote and unavailable specialist; cancel, timeout, reclaim once, report one result. Verify only one heavy resident model under contention on 32 GB.|
|07|P1 PARTIAL|memory, cognition, loop, worldview|Resume after restart; verify remembered preference, corrected and deleted facts, session boundaries, idle disabled and owner preemption.|
|08|P1 PARTIAL|design-tokens, Nexus desktop/mobile|Authenticated Home, sidebar and transcript agree across devices after refresh; keyboard, narrow screen, offline and stale bundle checks.|
|09|P1 OPEN|realtime, wake, whisper-stt, kokoro-tts, avatar|Permission denied, wake, interrupt speech, unplug input and resume; no capture after stop or stuck speaking indicator.|
|10|P1 OPEN|browser, lsp, skills, IDE and files|Use isolated profile/workspace; edit, diagnose, undo, attach artifact, reject outside paths, survive browser disconnect and verify final disk state.|
|11|P1 OPEN|evals, performance and diagnostics|Record idle and sustained latency, peak RAM, disk growth and leaked tasks; set thresholds before run. Validate redaction and complete exit receipts.|
|12|P2 OPEN|business, finance, shopping, travel, youtube|Sandbox fixtures: preview, deny, approve once, interrupt and reconcile; count effects and quota use. No real spend or publication.|
|13|P2 OPEN|embodiment-minecraft|Isolated world: pause, reconnect and stop; verify no stale commands or duplicated actions.|

Close in order: reproduce on unchanged baseline → add failing regression → fix → focused tests → real route → installed client/device → recovery → full CI on the same revision. Keep live external actions separate from simulated proof. Record residual exclusions, not a blanket all-bugs-cleared claim.

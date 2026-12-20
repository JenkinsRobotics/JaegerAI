# Release decision · JaegerAI 0.0.9 beta

**HOLD on 19 December 2026.** The release branch is suitable for internal qualification. Keep the current public release and site unchanged.

## What the audit changed

Gemini preserved both Git histories, provided useful interfaces and built archives with valid checksums. The original acceptance report overstates what those checks prove. The customer install, verified cloud routing and independent phone connection still needed implementation. The follow-up builds on that work. See the [audit evidence](EVIDENCE_LEDGER.md).

## Conditions for a release decision

| Gate | Owner | Pass condition | State |
|---|---|---|---|
| Source and CI | Release engineer | Current master and dev included, clean full run and required hosted jobs green | Histories present, final CI open |
| Distribution | Mac engineer | Signed and notarized download, novice Finder setup, login, upgrade and recovery on clean Mac | Developer smoke passed, public trial open |
| Intelligence | Provider engineer | One qualifying plan used through the actual installed chat and tools with billing and limit evidence | Experimental connector, zero qualified |
| Phone | Gateway engineer | Stock App Store client completes the same task privately over Wi-Fi and cellular, with revocation | Simulated client only |
| Acceptance | Independent tester | Corrected task persists, 27-task results reviewed, workday soak passes, privacy verified | Open |
| Marketing | Product owner | Claims, media and public links match the accepted build | Preview only |
| Publication | Release owner | Recorded authorization, protected merge, draft checks, beta and site validation | No approval or publication |

## Stop and rollback

Stop for a wrong route, uncontrolled charge, leaked data, lost work, unauthorized operation or failed customer journey. Save redacted evidence and retain the prior known-good build. For a published failure disable the download, restore the previous site and mark the beta withdrawn. Follow the [recovery guide](INSTALL_AND_ROLLBACK.md). Keep historical tags intact.

The [execution plan](../plans/2026-12-19-jaeger-009-beta.md) defines the order. Before changing this decision, attach the reviewed SHA, signed artifact hashes, CI URLs, tested account class, device and OS versions, trace references, acceptance result, rollback target, reviewer and timestamp. Document post-release checks separately.

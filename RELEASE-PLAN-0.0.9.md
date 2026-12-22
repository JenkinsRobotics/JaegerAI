# JaegerAI 0.0.9 beta release plan

**Hold.** [Consolidated product scope, agent terminology and fixes](docs/release-0.0.9/PRODUCT_SCOPE.md). Develop on `0.0.9-dev`; the 19 December `release/0.0.9` audit is historical evidence. The beta succeeds when a new Mac user can install by double-click, connect one verified subscription, start work in the stock Hermes iPhone app on Wi-Fi and cellular and complete an approved guided task that survives restart.

[Master 0.0.9 → 0.1.0 Roadmap](docs/ROADMAP.md) · [803-API Registry](docs/api/README.md) · [Agent implementation plan](docs/plans/2026-12-19-jaeger-009-beta.md) · [Independent audit](docs/release-0.0.9/EVIDENCE_LEDGER.md) · [Release decision](docs/release-0.0.9/RELEASE_DECISION_REPORT.md)

| Phase | What exists | Evidence still required |
|---|---|---|
| 1. Integration | Merge `6d01d1ef0` contains `edf7b17ad` and `740eee768`. [Inventory](docs/release-0.0.9/FEATURE_RECONCILIATION.md) | Refresh both tips before PR. Retest retained behavior on the installed build. |
| 2. Engineering | 0.0.9 version and local checks. Added root tests to CI. | Full clean suite on the final revision and hosted CI across supported platforms. |
| 3. Cloud default | Experimental ChatGPT sign-in, tool probe, model dispatch and usage accounting. [Provider matrix](docs/release-0.0.9/PROVIDER_QUALIFICATION_MATRIX.md) | Any one plan passes live sign-in, tools, receipts, limits, billing and recovery. No preferred provider. |
| 4. Local media | Consent controls and experimental labels. [Prior model observations](docs/release-0.0.9/MODEL_BENCHMARK_REPORT.md) | Check default-off behavior across capture paths. Require 60 minutes of sustained evidence before promoting live features. |
| 5. Mac | Built wheels, precompiled UI, managed Python bootstrap, onboarding and task starters. [Test guide](docs/release-0.0.9/INSTALL_AND_ROLLBACK.md) | Signed and notarized download, clean Mac Finder run, logout, upgrade and rollback. |
| 6. Phone | Dedicated loopback listener sharing the existing Gateway. Simulated client tests. | Stock App Store build on a real iPhone, same session on both networks, guided private setup and revocation. |
| 7. Positioning | [Claim rules](docs/release-0.0.9/MARKETING_CLAIMS_MATRIX.md) | Match every promise to evidence from that build. |
| 8. Launch material | [README](README.md), [site preview](docs/website/index.html), [notes](RELEASE-NOTES.md), [limitations](KNOWN-LIMITATIONS.md) | Capture final Mac and phone proof with sample data. Test download and links. |
| 9. Product acceptance | Component, client and transport checks | Installed 27-task run, workday soak, interruption tests and one independent novice walkthrough. |
| 10. Packaging | Mac and portable Core builders, extracted smoke and SHA256SUMS | Inspect the exact signed bytes, nested wheels, permissions, history and clean install. |
| 11. Publish | Draft-only release workflow | Obtain release-owner authorization after gates pass. Merge, tag, verify draft assets, publish beta, then website. |
| 12. Record | [Readiness](docs/architecture/MAIN_READINESS.md) and decision record | Record final SHAs, receipts, sign-off, public checks and rollback target. |

Any blocker in the install → plan → phone → saved task path holds the beta. Experimental perception may remain off and clearly labelled without delaying that path, provided privacy and stability checks pass. A new release build invalidates affected evidence.

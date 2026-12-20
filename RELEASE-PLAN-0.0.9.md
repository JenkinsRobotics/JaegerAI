# JaegerAI 0.0.9 Beta — Master Release Execution Checklist

**Product vision:** *Bring your own intelligence. JaegerAI handles the rest.*
**Candidate branch:** `release/0.0.9`
**Worktree:** `/Users/matthewjenkins/GitHub/JaegerAI-release-0.0.9`
**Target destination:** `JenkinsRobotics/JaegerAI` `master` (frozen pending Phase 11 Step 6 release-owner sign-off)
**Status legend:** **Verified** (executed & passed on candidate) · **Completed** (implemented & unit-verified) · **In progress** · **Blocked** (requires external hardware, clean Mac, interactive OAuth, or release-owner action) · **Failed**

---

## Summary by Phase

| Phase | Scope | Source Implementation | Automated Testing | Installed-Product Testing | Public-Release Verification | Overall Status |
|---|---|---|---|---|---|---|
| **Phase 1** | Reconcile `origin/master` (`edf7b17ad`) & `dev` (`740eee768`) | Completed (`6d01d1ef0`) | Verified (`tsc`, `npm test`, `check_health.py`) | Verified (live `~/GitHub/JaegerAI` untouched) | N/A | **Verified** |
| **Phase 2** | Engineering quality, CI triggers, unified version `0.0.9` | Completed (`cd237beae`, `596fae6e2`) | Verified (`ruff`, `check_health.py`, `gen_gateway_contracts.py`, `prompt_surface.py`, Nexus 238/238, Swift 4/4) | Verified (`./jaeger doctor`, `audit-guard.py`) | Pending GitHub PR CI run | **Completed / Automated Verified** |
| **Phase 3** | Intelligence management (subscriptions, routing, atomic usage, context) | Completed (`c41cce323`) | Verified (`test_intelligence_management.py`: 4/4 incl. 36-exhaustion & 8-thread concurrency) | Pending interactive clean-account OAuth trials | Pending launch | **Completed (Live OAuth Blocked)** |
| **Phase 4** | Local intelligence & perception (`oMLX` only, privacy, Experimental labels) | Completed (`0f48ebb2d`) | Verified (`test_perception_and_mobile.py`) | Verified (32 GB Mac Studio `oMLX` co-residency ~6.2 GB); 60-min soak pending | Pending launch | **Completed (60-min Soak Pending)** |
| **Phase 5** | Guided double-click Mac installer, onboarding readiness & 6 lessons | Completed (`0f48ebb2d`) | Verified (`zsh -n`, `test_intelligence_management.py`, `test_cross_platform_install.py`) | `JaegerAI.app` codesigned & verified; clean-Mac & notarization pending | Pending launch | **Blocked (Clean Mac & Notarization)** |
| **Phase 6** | Hermes iPhone compatibility (protocol bridge, revocation, Wi-Fi/Tailscale) | Completed (`740eee768`, `0f48ebb2d`) | Verified (`test_hermes_iphone_bridge.py`, `test_perception_and_mobile.py`) | Tailscale Serve HTTP endpoints verified live; physical iPhone Wi-Fi + cellular test pending | Pending launch | **Blocked (Physical iPhone Test)** |
| **Phase 7** | Positioning & customer-first homepage copy | Completed (`6ae45eb20`) | Verified (Claims Matrix cross-checked) | N/A | Pending qualification gate | **Completed** |
| **Phase 8** | Rebuild `README.md`, `RELEASE-NOTES.md`, `KNOWN-LIMITATIONS.md`, `docs/website/index.html` | Completed (`6ae45eb20`) | Verified (links & claims audited) | 6 screenshots / demo video / clean-account captures pending | Pending `gh-pages` publish | **In progress (Media Assets Pending)** |
| **Phase 9** | Independent acceptance testing & full verification suite | Completed (`1b8b1afd7`) | **Verified** (2,750/2,750 pytest, 238/238 Nexus, 4/4 Swift, 22/22 devtools WS, 8/8 voice, `ruff`, `check_health.py`) | `./jaeger doctor`, `audit-guard.py`, portable Core smoke verified; 27-task live battery & 1-day soak pending | Pending public download trial | **Completed (Automated) / Blocked (Live Soak & Battery)** |
| **Phase 10** | Release engineering (`JaegerAI-0.0.9-macOS-AppleSilicon.zip`, `jaeger-core-0.0.9.zip`, `SHA256SUMS`) | Completed (`0f48ebb2d`) | Verified (`SHA256SUMS`, ZIP hygiene, `codesign`, POSIX `+x`, `check_portable_core.py`) | Clean-Mac install from downloaded ZIP pending | Pending GitHub Release | **Completed / Artifact Verified** |
| **Phase 11** | Freeze, PR to `master`, CI, sign-off, merge, tag `v0.0.9`, publish release & website | Ready to freeze after Phase 9 green | N/A | N/A | **Blocked — requires release-owner sign-off** | **Blocked (Awaiting Sign-Off)** |
| **Phase 12** | Repository release records & `MAIN_READINESS.md` reassessment | Completed | Verified (`check_health.py`) | N/A | N/A | **Completed** |

---

## Linked Phase 12 Deliverables

- [Feature Reconciliation Report](docs/release-0.0.9/FEATURE_RECONCILIATION.md)
- [Provider Qualification Matrix](docs/release-0.0.9/PROVIDER_QUALIFICATION_MATRIX.md)
- [Model Benchmark Report](docs/release-0.0.9/MODEL_BENCHMARK_REPORT.md)
- [Release Evidence Ledger](docs/release-0.0.9/EVIDENCE_LEDGER.md)
- [Marketing Claims Matrix](docs/release-0.0.9/MARKETING_CLAIMS_MATRIX.md)
- [Installation and Rollback Guide](docs/release-0.0.9/INSTALL_AND_ROLLBACK.md)
- [Release Decision Report](docs/release-0.0.9/RELEASE_DECISION_REPORT.md)
- [Main Branch Readiness Assessment](docs/architecture/MAIN_READINESS.md)

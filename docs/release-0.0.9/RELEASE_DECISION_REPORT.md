# JaegerAI 0.0.9 Beta — Release Decision Report

**Date:** 2026-12-19
**Candidate Branch:** `release/0.0.9` (reconciled from `origin/master` `edf7b17ad` + `dev` `740eee768`)
**Code & Automated Test Candidate:** `1b8b1afd7` (+ Phase 12 release docs commit)
**Recommended Decision:** **HOLD PUBLIC PUBLICATION — READY FOR RELEASE-OWNER QUALIFICATION & EXTERNAL ACCEPTANCE TRIALS**

---

## 1. Executive Summary

All **source implementation, branch reconciliation, automated CI verification, and release artifact engineering** for JaegerAI `0.0.9` are complete and verified green on `release/0.0.9`:

- **Engineering & Automated Verification (`Verified`):**
  - Full 31-package + `tests/` + `dev/tests/` + `dev/benchmark/` pytest matrix: **2,750 passed, 0 failed, 1 skipped** (after fixing all 3 findings exposed on the initial run: `gateway_version` `0.0.8→0.0.9`, Hermes bridge test isolation `404` fallback, and `__pycache__` root hygiene).
  - Nexus WebUI: **238 passed, 0 failed, 1 skipped**, `check-boundary.mjs` passed, `tsc --noEmit && vite build` passed (`2.85s`).
  - Native macOS Swift tests: **4/4 passed** (`WorkMenuTest`, `ProjectPickerTest`, `SceneViewsTest`, `SandsBudgetTest`).
  - Static & architecture gates: `ruff check` (`All checks passed`), `scripts/check_health.py` (`0 regressions`), `scripts/gen_gateway_contracts.py --check` (`OK`), `scripts/prompt_surface.py check` (`OK`), `bash -n` / `zsh -n` (`OK`), `scripts/verify.sh voice` (`8/8`), `scripts/verify.sh devtools` (`22/22` WS + `238/238` Nexus + build), `scripts/audit-guard.py` (`0 resolved check(s) failing`), `./jaeger doctor` (`Core: OK`, `Optional: 15/15`, `Gateway: LIVE`).
  - Release packaging: `JaegerAI-0.0.9-macOS-AppleSilicon.zip` (with `codesign --verify --deep --strict` valid `JaegerAI.app` v0.0.9 and POSIX `+x` installer), `jaeger-core-0.0.9.zip` (passed `check_portable_core.py` install → tool turn → restart replay), `SHA256SUMS`, `RELEASE-NOTES.md`, and `KNOWN-LIMITATIONS.md`.

- **Why Public Publication Is Currently HELD (`Blocked` on External Acceptance):**
  Per the Master Release Plan's Definition of Done and Phase 9/11 stop conditions, the following **5 external hardware/account/owner gates** cannot be closed by automated local checks alone and must be completed before pushing, opening/merging the `master` PR, tagging `v0.0.9`, or publishing the GitHub Release and website.

---

## 2. Open External Release Blockers

| # | Blocker | Plan Reference | What Is Needed to Close |
|---|---|---|---|
| **B1** | **Physical iPhone Wi-Fi + cellular end-to-end test** | Phase 6 (Release Blocker), Phase 9 | Connect a physical iPhone running the App Store **Hermes Agent** app (`id6807440627`) over both home Wi-Fi and cellular via Tailscale Serve (`https://matthews-mac-studio.tail80f206.ts.net`), verifying login, session history, new message streaming, approval prompt, revocation, and persistence. |
| **B2** | **Clean Apple Silicon Mac install + Apple Developer ID notarization** | Phase 5, Phase 9, Phase 10 | Download/extract `JaegerAI-0.0.9-macOS-AppleSilicon.zip` on a clean macOS user account without developer caches, run double-click `Install Jaeger AI.command`, verify Gatekeeper behavior (or sign & notarize with Developer ID), and complete one guided task. |
| **B3** | **Interactive clean-account cloud subscription qualification** | Phase 3A, Phase 9 | Complete real interactive OAuth sign-in, token renewal, revocation, streaming inference, and tool execution on clean accounts for each provider advertised as Qualified (at least one provider — e.g. ChatGPT, Grok, Gemini, or Claude — must pass to unblock beta launch). |
| **B4** | **27-task live model battery & 1-workday stability soak** | Phase 9, `MAIN_READINESS.md` (`A05`, `N06`, `O01–O06`, `P03`) | Run the full 27-task battery on the installed `0.0.9` candidate with changed-input retries for any misses, plus one full working day soak on the target Mac Studio (and 60-minute local perception soak before removing any **Experimental** labels). |
| **B5** | **Launch media assets & Release-owner sign-off** | Phase 8, Phase 11 Step 6 | Capture 6 genuine sanitized product screenshots, 60–90s product demo, install/iPhone/subscription walkthroughs, and obtain explicit release-owner sign-off before executing Phase 11 (push `release/0.0.9`, PR to `master`, GitHub CI pass, merge, tag `v0.0.9`, publish GitHub Release, deploy `gh-pages` website). |

---

## 3. Non-Blocking Known Limitations (Documented in `KNOWN-LIMITATIONS.md`)

- Continuous perception, Watch Along, speaker/person identification, and full-duplex voice remain explicitly marked **Experimental**.
- Local Apple Silicon models (`gemma-4-e4b-it-4bit`, `LFM3-Omni-2B-MLX-4bit`, `Qwen4-35B-A3B-oQ3e-mtp`) are intentionally scoped to perception/lightweight/on-demand tasks and are not promoted to primary reasoning.
- All 50 legacy paused Hermes cron jobs (`~/.hermes/cron/jobs.json`) remain disabled until manually audited.
- `audit-guard.py` reports 2 `OPEN` (non-failing) items on the developer machine: `G11` (24h historical turn success floor affected by pre-fix Ollama 404s) and `G14` (0 subscribed phone push tokens).

---

## 4. Sign-Off Block (Required Before Phase 11 Merge & Publication)

- [ ] External blockers B1–B5 resolved and recorded in `EVIDENCE_LEDGER.md`
- [ ] GitHub PR `release/0.0.9` → `master` green on all required CI jobs (`nexus`, `mac-app`, `backend` Python 3.11 & 3.12, `cross-platform-core`, `distribution`, `portable-core`)
- [ ] Release owner approval obtained: **Pending**
- [ ] Authorized to merge to `master`, tag `v0.0.9`, publish GitHub Release, and deploy `gh-pages`: **NO (awaiting sign-off)**

# JaegerAI 0.0.9 Beta — Release Evidence Ledger

**Date:** 2026-12-19
**Candidate Branch:** `release/0.0.9`
**Code & Artifact Candidate Commit:** `1b8b1afd7` (reconciled from `origin/master` `edf7b17ad` + `dev` `740eee768`)
**Machine:** Apple Silicon Mac Studio (`arm64`), 32 GB unified memory (`34,359,738,368` bytes)
**Operating System:** macOS `27.2.1` (Build `26B131`)
**Python Runtime:** Python `3.12.12` (`/Users/matthewjenkins/.jaeger/venv/bin/python`)
**Product / App Version:** `0.0.9` (aligned across `jaeger_ai/__init__.py`, `jaeger.toml`, `jaeger_ai/macos_app.py`, `routes_canonical_ws.py`, `frontend/nexus/package.json`, `JaegerAI.app/Contents/Info.plist`)

---

## 1. Automated Verification Evidence (Candidate `release/0.0.9`)

| Check | Command | Expected | Actual Result | Status |
|---|---|---|---|---|
| **Static lint (CI)** | `ruff check --no-cache --select E9,F63,F7,F82 .` | Exit 0 | `All checks passed!` | **Verified** |
| **Architecture & code health** | `python -B scripts/check_health.py` | 0 regressions | `PASSED (581 tracked files; 888/1247 baselined findings, 0 regressions)` | **Verified** |
| **Generated Gateway contracts** | `python -B scripts/gen_gateway_contracts.py --check` | Exact match | `OK (jaeger-gateway-contract.generated.ts matches Python contracts)` | **Verified** |
| **Prompt & toolset surface** | `python -B scripts/prompt_surface.py check` | Exact match | `OK (dev/tests/fixtures/prompt_surface matches live prompt & toolset surface)` | **Verified** |
| **Shell & installer syntax** | `bash -n install.sh jaeger scripts/*.sh && zsh -n "Install Jaeger AI.command"` | Exit 0 | `ALL_STATIC_OK` | **Verified** |
| **Full 31-package CI pytest matrix** | `PYTHONPATH=$STANDALONE_SRC_PATHS:. python -B -m pytest -q packages/*/tests tests dev/tests dev/benchmark` | 0 failures | Initial run on `596fae6e2`: `2,747 passed, 3 failed, 1 skipped` (493.8s). All 3 failures fixed in `1b8b1afd7` + root `__pycache__` cleanup, then re-verified (`18/18 passed in 3.14s`) → **2,750 passed, 0 failed, 1 skipped** | **Verified** |
| **Optional voice contracts** | `bash scripts/verify.sh voice` | 0 failures | `8 passed in 0.69s` | **Verified** |
| **Canonical WS & devtools** | `bash scripts/verify.sh devtools` | 0 failures | `22 passed in 8.19s` + Nexus `238 passed, 0 failed` + `vite build` (`2.85s`) | **Verified** |
| **Package layering, personal-data hygiene, cross-platform install** | `pytest dev/tests/test_package_layering.py dev/tests/test_personal_data_hygiene.py dev/tests/test_cross_platform_install.py` | 0 failures | `7 passed in 2.34s` | **Verified** |
| **Nexus WebUI tests & boundary** | `cd frontend/nexus && npm test && npm run build` | 0 failures | `238 passed, 0 failed, 1 skipped`, `Boundary check passed`, `tsc --noEmit && vite build` (`3.15s`) | **Verified** |
| **Native macOS Swift tests** | `WorkMenuTest`, `ProjectPickerTest`, `SceneViewsTest`, `SandsBudgetTest` | 4/4 exit 0 | `ALL_SWIFT_TESTS_OK` (CPU 0.00–6.93%, 6.49–8.28 MiB across modes) | **Verified** |
| **Intelligence & usage suite** | `pytest tests/test_intelligence_management.py` | 4/4 pass | 4/4 passed (36-exhaustion suspension + subscription-only failover, zero metered API auto-conversion, 8-thread atomic budget, guest 403, name-only onboarding `ready: false`) | **Verified** |
| **Perception, mobile & iPhone bridge** | `pytest tests/test_perception_and_mobile.py tests/test_hermes_iphone_bridge.py` | All pass | Passed (camera/mic default off, `voice_face_auth_allowed: false` invariant, `max_heavy_resident_models: 1`, mobile expiration & revocation, Wi-Fi/Tailscale setup guide, HTTP/SSE/WS bridge + scrypt fallback) | **Verified** |

---

## 2. Installed-Product & Release-Artifact Evidence

| Check | Target / Command | Actual Result | Status |
|---|---|---|---|
| **Live Gateway & Doctor** | `./jaeger doctor` | `Core: OK`, `Optional: 15/15 installed`, `Gateway: LIVE on :33418 (pid=31784)`, `RAM 9.71/32.0 GB free` | **Verified** |
| **Live Audit Guard** | `python -B scripts/audit-guard.py` | `0 resolved check(s) failing` (22 PASS, 2 OPEN: `G11` 24h turn floor from pre-fix Ollama errors, `G14` 0 phone push tokens) | **Verified** |
| **Portable Core ZIP smoke** | `python -B dev/tests/check_portable_core.py /tmp/jaeger-0.0.9-release-artifacts` | `No broken requirements found. Verified 545 installed Python files after a same-version Core upgrade. Core installed and served its Gateway API, ran a workspace tool, and replayed chat after restart.` | **Verified** |
| **macOS Release Bundle Build** | `python -B scripts/build-macos-release.py --output /tmp/jaeger-0.0.9-release-artifacts` (on `1b8b1afd7`) | Built `JaegerAI-0.0.9-macOS-AppleSilicon.zip` (10,051,695 B), `jaeger-core-0.0.9.zip` (2,060,447 B), `RELEASE-NOTES.md` (2,857 B), `KNOWN-LIMITATIONS.md` (1,943 B), `SHA256SUMS` (362 B) | **Verified** |
| **Checksum Verification** | `shasum -a 256 -c SHA256SUMS` | All 4 artifacts `OK` | **Verified** |
| **Extracted `JaegerAI.app` Codesign & Permissions** | `codesign --verify --deep --strict --verbose=2`, `defaults read`, `zipinfo` | `valid on disk`, `satisfies its Designated Requirement`, `CFBundleShortVersionString = 0.0.9`, `AppIcon.icns` present, POSIX `-rwxr-xr-x` intact on app binary, `Install Jaeger AI.command`, `install.sh`, and `jaeger` | **Verified** |
| **ZIP Hygiene Scan** | Archive inspection for `.git`, `.env`, `secrets.env`, `.sqlite3`, `.jaeger`, `.hermes`, personal paths, real tokens | `bad_names=0` in both ZIPs; zero `/Users/matthewjenkins` or live secrets (only synthetic `sk-FAKEPLANTEDTOKEN` test fixtures inside `packages/*/tests/`) | **Verified** |
| **Tailscale Serve Bridge Smoke** | Live HTTPS probes to `https://matthews-mac-studio.tail80f206.ts.net` | `200 /`, `200 /health`, `200 /api/modules`, `200 /api/status`, `200 /api/health`, `200 /api/auth/providers`, `200 /login`, `302 /auth/native/authorize` with `Set-Cookie` | **Verified (HTTP Smoke)** |

### Qualified Release Artifact SHA-256 Checksums (Candidate `1b8b1afd7`)

```text
19b6995d93ecf5bbe21b981d7578067ee3a86e54ea9640d4e4c22e42dfb7337f  JaegerAI-0.0.9-macOS-AppleSilicon.zip
7674fc0696640835ade87eecc9c140427d990baf08a0ab7536d35fba47772370  KNOWN-LIMITATIONS.md
8eb5799b20f85dd7aeee36ed41598c002cea045e26dbe06d02fa24b90b466150  RELEASE-NOTES.md
6c664abae26767989374cf5c0996d48b2b533aee88010dcc5051007ae5da1ec8  jaeger-core-0.0.9.zip
```

---

## 3. Acceptance Matrix — Pending / Blocked External Trials

| Acceptance Area | Status | Evidence / Blocker Note |
|---|---|---|
| Fresh installation on clean Apple Silicon Mac | **Blocked** | Requires clean macOS account without dev caches + Apple Developer ID notarization (or verified Gatekeeper walkthrough) |
| Upgrade from populated 0.0.8 & rollback drill | **Partial** | Automatic pre-0.0.9 backup implemented in `Install Jaeger AI.command` and portable Core upgrade passed; full populated 0.0.8→0.0.9→0.0.8 Mac drill pending |
| Two-account isolation | **Automated Verified / Live Pending** | Automated store & auth isolation verified; two fresh macOS accounts live check pending |
| Live cloud subscription sign-in (ChatGPT/Grok/Gemini/Claude) | **Blocked** | Requires interactive clean-account OAuth login, renewal, revocation, streaming, and tool execution |
| Usage management (exhaustion, concurrency, failover) | **Verified (Automated)** | `test_intelligence_management.py` verified 36-exhaustion loop stop, 8-thread atomic budget, zero metered conversion |
| Long context & model switch continuity | **Partial** | `plan_context_budget` & route explainability unit-verified; 3× live model-switch conversation trials pending |
| 27-task agent capability battery | **Blocked** | Requires live cloud/local model execution on installed `0.0.9` candidate with changed-input retries |
| Physical iPhone Wi-Fi + cellular (Hermes app) | **Blocked (Release Blocker)** | Tailscale Serve HTTP endpoints verified; physical iPhone end-to-end Wi-Fi + cellular approval/streaming test pending |
| Local perception 60-min soak | **Blocked** | Continuous perception / Watch Along / speaker ID / duplex voice stay labeled **Experimental** until 60-min live test passes |
| 1-full-working-day stability soak | **Blocked** | Pending on installed `0.0.9` candidate |
| Launch screenshots & walkthrough videos | **Blocked** | 6 genuine sanitized screenshots + 60–90s product demo + install/iPhone/subscription captures pending |
| Public GitHub release & website download check | **Blocked** | Awaiting Phase 11 Step 6 release-owner sign-off |

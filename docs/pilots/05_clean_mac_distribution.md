# Wave 4 Pilot 05 — Signed/Notarized Mac Distribution, Clean-Mac Onboarding & Headless Recovery

- **Priority:** 5 (Wave 4 Owner-Gated Pilot — Public Release & Distribution Track)
- **Registry IDs Covered:** `A-10` (Signed/notarized Apple Silicon Mac distribution, clean-Mac Finder onboarding & headless recovery)
- **Qualification Track:** `public_distribution`
- **Evidence Directory (outside repo):** `~/.jaeger/pilots/05_clean_mac_distribution/`
- **Safety Posture:** Preflight commands are **strictly read-only** (inspecting local signing config, bundle artifacts, and scripts without publishing releases, uploading to Apple, or mutating your daily Mac state). Clean-Mac walkthrough runs on a fresh macOS user account or clean Apple Silicon VM/Mac.

---

## 1. Preconditions & Owner Gate

1. Apple **Developer ID Application** certificate installed in login Keychain and Apple notarization profile configured (`notarytool`) — see [docs/macos-signing.md](../macos-signing.md) and [docs/release-0.0.9/INSTALL_AND_ROLLBACK.md](../release-0.0.9/INSTALL_AND_ROLLBACK.md).
2. A **clean Apple Silicon Mac or fresh macOS user account / VM** with zero pre-existing `~/.jaeger/`, zero pre-installed Homebrew Python/Node overrides, and zero developer credentials.
3. No release artifact is pushed or tagged publicly until every row in Section 4 passes and the owner gives explicit release sign-off.

---

## 2. Read-Only Preflight Verification Script (Zero Live Mutations / Zero Uploads)

```bash
set -euo pipefail
OUT="$HOME/.jaeger/pilots/05_clean_mac_distribution"
mkdir -p "$OUT"
TS="$(date -u +%Y%m%dT%H%M%SZ)"

# 1. Read-only signing identity check (does NOT modify keychain or config)
"$HOME/.jaeger/venv/bin/python" -B scripts/setup-macos-signing.py \
  | tee "$OUT/preflight_signing_identities_${TS}.log"

# 2. Read-only Gatekeeper / codesign inspection if a local .app bundle already exists
for app_path in "/Applications/JaegerAI.app" "$HOME/Applications/JaegerAI.app"; do
  if [ -d "$app_path" ]; then
    echo "=== Inspecting $app_path ===" | tee -a "$OUT/preflight_codesign_${TS}.log"
    codesign --verify --deep --strict --verbose=2 "$app_path" 2>&1 | tee -a "$OUT/preflight_codesign_${TS}.log" || true
    spctl --assess --type execute -vv "$app_path" 2>&1 | tee -a "$OUT/preflight_codesign_${TS}.log" || true
  fi
done

# 3. Read-only doctor & package layering check on current checkout
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$(printf '%s:' packages/*/src)$PWD" \
  "$HOME/.jaeger/venv/bin/python" -B -m pytest -p no:cacheprovider -q \
  dev/tests/test_package_layering.py \
  | tee "$OUT/preflight_pytest_${TS}.log"
```

---

## 3. Owner-Executed Distribution & Clean-Mac Pilot Protocol

### Part A — Signed & Notarized Apple Silicon Build

1. Select Developer ID certificate with `python3 scripts/setup-macos-signing.py --use <40_HEX_FINGERPRINT> --replace`.
2. Build release DMG/app bundle locally with `scripts/build-macos-release.py` (do NOT publish to GitHub Releases yet).
3. Submit for Apple notarization (`xcrun notarytool submit ... --wait`) and staple the ticket (`xcrun stapler staple ...`).
4. Verify Gatekeeper acceptance cleanly:
   ```bash
   codesign --verify --deep --strict --verbose=2 /path/to/JaegerAI.app
   spctl --assess --type execute -vv /path/to/JaegerAI.app
   xcrun stapler validate /path/to/JaegerAI.app
   ```

### Part B — Clean-Mac Finder First-Run Walkthrough (Zero Terminal Needed)

On a fresh Apple Silicon Mac / VM / clean macOS account:
1. Copy the stapled DMG/app bundle and double-click in **Finder** (verify zero Gatekeeper *"unidentified developer"* warnings).
2. Drag `JaegerAI.app` to `/Applications` and double-click to launch.
3. Verify zero personal names, zero pre-loaded credentials, zero Tailscale hostnames, and default-off robotics adapters on first launch (Golden Rule #5 & #6).
4. Complete guided onboarding: connect a local oMLX model OR a single cloud subscription route, send a first prompt, and verify Gateway starts, responds, and persists the session in `~/.jaeger/`.

### Part C — Headless Boot & FileVault Recovery Proof

1. Reboot the test Mac / VM without manually opening Terminal.
2. Verify whether LaunchAgent / login item auto-starts cleanly after login, and document exact FileVault pre-unlock behavior honestly.
3. Simulate a clean headless recovery (stop Gateway, restart via `JaegerAI.app` or `./jaeger start`, verify existing SQLite WAL session history recovers intact with zero corruption).
4. Execute clean uninstall / rollback (`INSTALL_AND_ROLLBACK.md`) and verify no orphaned background daemons remain.

---

## 4. Objective Pass / Fail Acceptance Checklist

| # | Criterion | Target | Pass / Fail | Evidence Path / Notes |
|---:|---|---|---|---|
| 1 | Read-only preflight (`setup-macos-signing.py`, layering) clean | 0 errors | `[ ]` | `preflight_*` |
| 2 | `codesign --verify --deep --strict` passes on `JaegerAI.app` | Exit code 0 | `[ ]` | `codesign` output |
| 3 | Apple notarization + `xcrun stapler validate` passes | Ticket stapled | `[ ]` | Notarization ID |
| 4 | `spctl --assess --type execute -vv` accepts `JaegerAI.app` | `accepted` | `[ ]` | `spctl` output |
| 5 | Clean-Mac Finder launch opens with zero Gatekeeper block | 0 warnings | `[ ]` | Screenshot |
| 6 | Fresh install has zero leaked personal identity/secrets & robotics default-off | Verified clean | `[ ]` | Onboarding screenshot |
| 7 | First prompt completes & persists across restart on clean Mac | Session survives reboot | `[ ]` | Screenshot |
| 8 | Headless / FileVault recovery + clean rollback verified | Zero orphaned daemons | `[ ]` | Recovery log |

---

## 5. Rollback & Registry Update

- **Rollback:** Revert local signing config to ad hoc (`python3 scripts/setup-macos-signing.py --ad-hoc --replace`) and delete the unverified local DMG artifact. Never tag or publish a GitHub Release until all 8 rows pass.
- **Registry Promotion:** Update `A-10` in `docs/requirements/master_registry.json` with notarization receipt ID and clean-Mac verification notes, then run `"$HOME/.jaeger/venv/bin/python" -B scripts/score_readiness.py`.

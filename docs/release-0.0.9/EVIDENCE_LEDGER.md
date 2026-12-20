# Independent release audit · 19 December 2026

**Result — hold.** This record replaces the original report for `976794f41`. The tested implementation is `6b9645256d3f83cb0f0aa061a4f14770c30d405c` on `release/0.0.9`. Later documentation and CI changes have their own checks. Preserve these distinctions when retesting.

## What Gemini delivered

| Original claim | Independent observation | Follow-up |
|---|---|---|
| Both branches reconciled | Confirmed. Merge `6d01d1ef0` contains master `edf7b17ad` and dev `740eee768`. The actual divergence at these tips was 18 and 80 commits. Both remain ancestors. | Refresh before PR. Ancestry cannot establish behavior. |
| 2,750 backend tests passed | A clean copy of `976794f41` ran 2,751 tests on Python 3.12 in 37m52s. **2,749 passed, 1 failed, 1 skipped**. The handoff extrapolated from a rerun of 18 tests. | The previously failing test passed on the revised build under the same options. A complete rerun of the revised candidate remains open. |
| Mac bundle ready | Original four checksums matched. Ad hoc app signature. The source-oriented installer expected build inputs absent from the archive, including the UI lockfile. Foreground startup could block progression to app launch. | Package compiled UI and wheels, bootstrap managed Python, check the process and onboarding endpoint before login-item installation. |
| Connected plan and usage | The original client could assert qualification. The ledger alone did not establish actual model dispatch or cap enforcement. | Require Gateway proof, invalidate legacy assertions, account for the verification and actual plan requests, and stop exhausted retries. Real plan trial pending. |
| Hermes on iPhone | The old bridge could forward to another Hermes service. In the independent suite, `GET /api/nothing` returned upstream 401 instead of 404 at `test_nexus_ui_serving.py:105`. | Make upstream forwarding opt-in. Add a separate paired listener using Jaeger's session dispatcher and test revocation. Stock iPhone compatibility remains open. |
| Perception and marketing complete | Settings and written claims exceeded observed media and device behavior. A private hostname appeared in test and documentation files. | Keep advanced perception experimental, remove private examples from current release materials, review earlier Git objects before public push. |

## Follow-up verification

| Surface | Result | Boundary |
|---|---|---|
| Focused Python | **284 passed** with 3 warnings in the latest isolated run, covering root tests, models, selected Gateway tests, installer, CI and hygiene. | Earlier run had a synthetic hostname mismatch and a 5-second WebSocket timeout. Corrected the hostname to exercise private HTTPS. Repeated the whole selection without extending the socket timeout. |
| Original failure | `test_existing_routes_health_and_websockets_keep_working` passed separately on the clean implementation checkout with no headless or no-attach overrides. | The full untouched baseline failed this test. Keep it as regression coverage. |
| Web and contracts | Clean `scripts/verify.sh devtools` passed 22 Gateway event/WebSocket cases, 238 Nexus tests with 1 skip, boundary check and production build. All 17 compiled UI files matched the packaged bytes. | No external developer QA checkout was run. Build emitted bundle-size and dependency directive warnings. |
| Final handoff checks | Ruff critical checks, generated Gateway contracts, prompt surface, health (584 tracked files and zero regressions) and six CI hygiene, privacy and layering checks passed. Both workflow files parsed. | Hosted Actions and cross-platform CI remain open. |
| Native Mac and voice | Four compiled Swift checks passed for menu, project picker, scene views and resource budget. Eight voice contract tests passed. | No sustained live microphone or video test. |
| Installer | Extracted Apple Silicon ZIP. Ran `--check-install` with isolated HOME and system PATH. Verified a separate managed Python environment, installed Gateway PID, exact UI, onboarding response and executable mode. The first bootstrap used the network. The repeat used its isolated cache. | Existing Apple Silicon host. The smoke mode skips login registration, Finder launch, profile changes and upgrade. Signature is ad hoc. |
| Browser | A staged Gateway and Chromium in a temporary profile passed first visit, name save, default-off camera/mic, phone guide, all six task starter selections, editable requests and narrow layout. | No sign-in, task dispatch or phone login. An initial harness using the home directory as workspace received 403. The intended separate workspace passed with zero failed responses. |
| Phone transport | Simulated device login, single-use ticket, shared Gateway session, prompt with fixture executor and live revocation. | No physical device, production network or real provider. |
| Provider | Simulated OAuth and model responses, challenge, usage settlement, quota pause, duplicate and media/context guards. A simulated limit stopped 36 further dispatches. | No personal credentials, billing trial, true quota or live API completion. |
| Portable Core | Disposable installation, same-version upgrade with 548 Python files verified, real Gateway workspace tool and chat replay after restart. | Fixture model. This does not qualify the desktop app or plan. |
| Packaging | All four SHA256SUMS entries matched. Scanned Mac and Core archives including 32 and 30 nested wheels for selected profile paths, private names and disallowed files. No matches in that scan. | Narrow automated scan. Review history, full artifacts and final signed bytes independently. |
| Site | Desktop and 390 px preview passed navigation, FAQ, images and overflow checks. No premature release download. | Local page only. No hosted deployment. |

## Reproduce the focused run

Use a private disposable HOME, Python 3.12, the repository root and all package src directories on PYTHONPATH. Install the verification requirements. Set JAEGER_TEST_HEADLESS and JAEGER_NO_ATTACH to 1. The full run is described in the [implementation plan](../plans/2026-12-19-jaeger-009-beta.md).

```bash
python -B -m pytest --disable-warnings --tb=short -q -p no:cacheprovider tests \
  $(git ls-files | grep -E '/test_(ci_hygiene|personal_data_hygiene|package_layering|cross_platform_install|nexus_ui_serving|install_manifests|gateway|architecture_fitness|grokbot_wave1|grokbot_wave2_rooms|stale_specialist_dispatch|workbench_delegation)\.py$') \
  packages/jaeger-models/tests packages/jaeger-gateway/tests/test_hermes_parity_apis.py \
  packages/jaeger-gateway/tests/test_canonical_ws.py packages/jaeger-gateway/tests/test_flagship_coworker_ready.py
```

## Internal test artifacts

| Asset from 6b9645256 | SHA-256 |
|---|---|
| JaegerAI-0.0.9-macOS-AppleSilicon.zip | `7bcbd9835f76858d5bd4bfca055a85d4bda8609678498a4c03f6cbae83bb7e8e` |
| jaeger-core-0.0.9.zip | `b8c452a68d00643d53779e739b4bf21b8a400f801d9f5d7957517dd341fa40b1` |

## Next receipt

Record exact revision, artifact digest, date, platform, test account class, command or user steps, expected and observed behavior, run and receipt IDs, sanitized evidence location, reviewer and status. For a failed test retain the original output and identify the revisions on both sides of the fix. Do not commit raw sessions, local addresses or authentication material.

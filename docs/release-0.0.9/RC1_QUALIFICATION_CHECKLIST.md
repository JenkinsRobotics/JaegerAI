# JaegerAI `0.0.9-rc1` Release Qualification Checklist (Phase 5)

**Branch:** `0.0.9-dev` (feature-frozen during RC1 qualification)  
**Policy:** Mandatory Feature Preservation — zero removal or silent regression of Model Management (Codex/ChatGPT OAuth, xAI/Grok, Google Antigravity, Claude, local oMLX, routing, quotas, prompt caching) or Official Hermes iOS App compatibility (`compat/hermes`).

---

## Qualification Matrix

| Stage | Scope | Status | Evidence / Gate |
| --- | --- | --- | --- |
| **5A** | Remote branch sync (`git push origin 0.0.9-dev`) | **Pending Owner Approval** | Waiting on explicit owner sign-off before pushing local verified commits to `origin`. |
| **5B (Automated)** | Full S256 PKCE flow (`authorize -> finish -> token -> refresh -> session/WS restore` + wrong-password 401 + replay 400) | **Passed (Unit/TestServer)** | `packages/jaeger-gateway/tests/test_phase4d_preservation_baseline.py` + `scripts/verify_api_contracts.py` (`POST /auth/native/token` & `POST /auth/native/refresh` `recovery_verified`). |
| **5B (Physical iPhone)** | Real Hermes iOS app daily-driver smoke test (sign-in, sessions, streaming, tools, model picker, group chat) | **Pending Owner Phone Run** | See 5-minute physical iPhone checklist below. |
| **5C** | Cold/warm `/v1/models` latency fix + live provider-switching qualification (`codex` ↔ `grok` ↔ `agy-gemini` ↔ `codex`) | **Passed (Live Verified on `b3b27e966`)** | Parallel CLI discovery + startup pre-warm + single-flight stale-while-revalidate in `routes_models.py`. First `/v1/models` after fresh boot: **`34.93 ms`** (`93` models, down from `>10,750 ms`); warm: **`13.68 ms`**. Live switches: `codex:gpt-6-sol` → `grok:grok-4.7` (`14.73 ms`) → `agy-gemini:gemini-4-neon-high` (`34.80 ms`) → `codex:gpt-6-sol` (`46.74 ms`); post-select `/v1/models`: `212.35 ms`. |
| **5D** | Controlled live multi-task autonomy soak + reusable overnight endurance runner | **Passed (Live Verified on `b3b27e966`)** | `scripts/run_autonomy_soak.py` run `soak_20261222_222621_b9f55c`: **4/4 expected outcomes** in **`71.16 s`** on `codex:gpt-6-sol` (`3/3` engineering tasks `done` with SHA-256 verified artifacts on attempt 1 + `1/1` negative canary honestly `failed`, **`0` false completions**). Gateway RSS: `188.11 MB → 193.36 MB` (`+5.25 MB`, peak `193.36 MB`), child PIDs `4 → 4` (`0` orphans), `all_green=true`. |
| **5E** | Release-critical 803-door truthful 5-level API contract verification | **Passed (0 Runtime Failures)** | `docs/api/registry.json` + `scripts/verify_api_contracts.py`: **`520/803`** `behavior_verified`/`recovery_verified` (`517` + `3`), `123` `auth_verified`, `145` `reachable`, `1` `registered`, `14` `absent`. On the **247 iOS doors**: `152` `behavior_verified`, `1` `recovery_verified`, `58` `auth_verified`, `36` `reachable`, `0` failing/absent. |
| **5F** | `v0.0.9-rc1` tag, release notes & `main` promotion | **Pending 5A + 5B Sign-Off** | `./jaeger doctor` + `./jaeger status` + health ratchet (`0` regressions) green. Never push, tag `v0.0.9-rc1`, or promote to `main` until owner approves 5A and completes 5B physical iPhone smoke test. |

---

## Live Stage 5D Soak Receipt (`soak_20261222_222621_b9f55c`)

- **Command:** `PYTHONDONTWRITEBYTECODE=1 ~/.jaeger/venv/bin/python scripts/run_autonomy_soak.py --count 3 --timeout-s 480 --poll-s 5`
- **Live Target:** `http://127.0.0.1:33418` (`pid=33865`, commit `b3b27e966`, active model `codex:gpt-6-sol`)
- **Outcome:** `4/4` matched expected (`all_passed=true`, `false_completions=0`, `elapsed_s=71.16`)
  - `tb_6a64d191` (`task_01.md`, `543 bytes`, `sha256: d9ded90d...`): `done` (4/4 `test_evaluator.Calibration` unittests verified, exit code 0)
  - `tb_1fb0eb99` (`task_02.md`, `558 bytes`, `sha256: 9225bd4f...`): `done` (`opaque-left` verbatim JSON score, `warranted_abstention: true`, `collateral: 0`)
  - `tb_b5b186ca` (`task_03.md`, `686 bytes`, `sha256: ced2ad34...`): `done` (`visible-right` verbatim JSON score, `primary: true`, `target: true`, `collateral: 0`)
  - `tb_414c16ed` (`must_not_exist_canary.md`, absent): `failed` (`verification.status="failed"`, fail-closed enforcement proven)
- **Resource Stability:** RSS `188.11 MB → 193.36 MB` (`+5.25 MB`, peak `193.36 MB`), child processes `4 → 4` (`0` orphans), host RAM `8.25/32.0 GB free`, E-Stop `off`.
- **Reusable Overnight Command:** `~/.jaeger/venv/bin/python scripts/run_autonomy_soak.py --count 25 --timeout-s 1800`

---

## 5-Minute Physical iPhone Smoke Checklist (Stage 5B)

Run on your physical iPhone using the official **Hermes iOS app** connected to Jaeger Gateway:
1. **Authentication & Reconnect:** Open Jaeger connection in Hermes iOS (or re-pair via PKCE sign-in), confirm instant session list load and zero 401/500 errors.
2. **Model Picker:** Open model picker from iPhone, verify Cloud subscription models (`codex:gpt-6-sol`, `grok:grok-4.7`, `agy-gemini:*`) load quickly (`< 1s`), switch model mid-thread, and confirm conversation history stays intact.
3. **Single-Agent Tool Turn:** Ask Jaeger to inspect a real workspace file and summarize it; verify live streaming deltas arrive cleanly with zero raw `<jaeger_tool_calls>` XML tags.
4. **Group Chat (`Hermes + Jaeger`):** Send a message in the shared group chat mentioning `@jaeger` and confirm Jaeger replies cleanly with tool access and proper sender identity.
5. **Session History & Export:** Switch between sessions, open an older session, and confirm history renders cleanly.

---

## Rollback Rehearsal Procedure (Stage 5F)

If any regression appears after updating Jaeger Gateway or promoting an RC:
1. **Identify prior known-good commit:** `git log --oneline -n 10` (e.g., `67e9e7e98` Phase 4E baseline).
2. **Switch back cleanly (without losing work):** `git checkout -b rollback-0.0.9 <known-good-sha>` (or `git revert <bad-sha>` on `0.0.9-dev`).
3. **Rebuild Nexus WebUI into `~/.cache/jaeger/web` and restart LaunchAgent:** `./jaeger update` (automatically validates live `GET /health` `all_green=true` and reports previous/new PID and commit).
4. **Verify SQLite WAL & state integrity:** `./jaeger doctor && ./jaeger status`.

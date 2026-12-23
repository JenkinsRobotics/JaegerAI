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
| **5C** | Cold/warm `/v1/models` latency fix + live provider-switching qualification (`codex` ↔ `grok` ↔ `agy-gemini` ↔ `codex`) | **In Progress / Verifying Live** | Parallel CLI discovery + startup pre-warm + single-flight stale-while-revalidate in `routes_models.py`. |
| **5D** | Controlled live multi-task autonomy soak + reusable overnight endurance runner | **In Progress / Verifying Live** | `scripts/run_autonomy_soak.py` (tracks completion quality, SHA-256 artifacts, fail-closed canary, RSS delta, child PIDs). |
| **5E** | Release-critical 803-door truthful 5-level API contract verification | **Passed (0 Runtime Failures)** | `docs/api/registry.json` + `scripts/verify_api_contracts.py` (honest 5-level taxonomy: `behavior_verified` / `recovery_verified` / `auth_verified` / `reachable` / `registered` / `absent`). |
| **5F** | `v0.0.9-rc1` tag, release notes & `main` promotion | **Pending 5A + 5B Sign-Off** | Never promote to `main` or tag `v0.0.9-rc1` until owner completes physical iPhone test and approves. |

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

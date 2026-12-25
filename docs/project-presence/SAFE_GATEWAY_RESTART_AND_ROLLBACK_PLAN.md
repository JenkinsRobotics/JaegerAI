# Safe Production Gateway Restart & Rollback Plan

**Status:** Pending explicit owner approval (DO NOT execute restart until approved).
**Current Live Production Process:** `com.jenkinsrobotics.jaeger-gateway`, PID `72366`, started `2026-12-24 12:34:06 PST`, listening on `http://127.0.0.1:33418` (Tailscale `:8445`), loaded from `670e6c66d`.
**Rollback Reference Commit:** `670e6c66d` (known-running production baseline).

---

## 1. Critical Dirty-Tree Contamination Finding (Why a Naive Restart Is Unsafe)

A direct `launchctl kickstart` or `./jaeger start` from `/Users/matthewjenkins/GitHub/JaegerAI` **would accidentally load untested concurrent development changes** because both:

1. `~/.jaeger/venv/lib/python3.12/site-packages/__editable__.jaeger_gateway-0.1.0.pth` points directly to `/Users/matthewjenkins/GitHub/JaegerAI/packages/jaeger-gateway/src`, **and**
2. `~/Library/LaunchAgents/com.jenkinsrobotics.jaeger-gateway.plist` sets `WorkingDirectory` and `PYTHONPATH` directly to `/Users/matthewjenkins/GitHub/JaegerAI/packages/*/src`.

Meanwhile, the main working tree currently holds concurrent uncommitted work that must remain untouched until explicit handoff:
- Modified backend files that **would be imported immediately on reload**:
  - `packages/jaeger-gateway/src/jaeger_gateway/prompt_composer.py` (+32 lines)
  - `packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_runner.py` (+3 lines)
  - `packages/jaeger-gateway/tests/test_prompt_architecture_hygiene.py` (+26 lines)
- Modified/untracked frontend & portal files:
  - `frontend/nexus/package.json`, `frontend/nexus/src/chat/{Composer,ConversationRail,Markdown,ChatSurface}.tsx`, `frontend/nexus/src/standard/*`, `frontend/nexus/src/gateway/standard*`, `packages/jaeger-gateway/src/jaeger_gateway/standard_{auth,chats,page,phone,portal}.py`, `packages/jaeger-gateway/tests/test_standard_*.py`.

**Rule enforced:** Never restart production from a dirty working tree.

---

## 2. Two Safe Deployment Options (Owner Choice Required)

### Option A — Isolated Clean-Worktree Candidate Deployment (Recommended Now)
Deploy the exact verified candidate commit `<CANDIDATE_SHA>` from a **clean detached git worktree** (zero concurrent dirty files), leaving `/Users/matthewjenkins/GitHub/JaegerAI` completely untouched for the concurrent session:

1. **Create clean candidate + rollback worktrees:**
   ```bash
   git worktree add --detach "$HOME/.jaeger/releases/rollback-670e6c66d" 670e6c66d
   git worktree add --detach "$HOME/.jaeger/releases/candidate-<CANDIDATE_SHA>" <CANDIDATE_SHA>
   ```
2. **Pre-restart idle & backup check:**
   - Verify 0 `running` or `queued` rows in `~/.jaeger/modular_gateway.sqlite3` (`requests` table).
   - Take a portable SQLite WAL snapshot (`sqlite3 ... ".backup ..."` or Jaeger backup helper) under `~/.jaeger/backups/pre-reload-<timestamp>.sqlite3`.
   - Back up `~/Library/LaunchAgents/com.jenkinsrobotics.jaeger-gateway.plist` to `~/.jaeger/backups/com.jenkinsrobotics.jaeger-gateway.plist.<timestamp>`.
3. **Switch plist `WorkingDirectory`, `ProgramArguments`, and `PYTHONPATH` to `$HOME/.jaeger/releases/candidate-<CANDIDATE_SHA>`** (including all 35 discovered package paths, keeping `JAEGER_VOICE_REAL_DUPLEX=0` and `JAEGER_VOICE_ALWAYS_ON=0` unchanged unless separately authorized for Pilot 04).
4. **Clean reload via launchd:**
   ```bash
   launchctl bootout "gui/$(id -u)/com.jenkinsrobotics.jaeger-gateway" || true
   launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.jenkinsrobotics.jaeger-gateway.plist"
   launchctl kickstart -k "gui/$(id -u)/com.jenkinsrobotics.jaeger-gateway"
   ```

### Option B — Wait for Concurrent Session Handoff
Keep PID `72366` running untouched until the concurrent multiuser/Nexus session commits or stashes its working-tree edits cleanly, then reload from a verified clean checkout of `0.0.9-dev`.

---

## 3. Mandatory Post-Restart Verification Checklist (Stop on Any Mismatch)

Run immediately after reload before any iPhone or desk Droid owner pilot:

1. **Process & Revision Identity:** Confirm new PID is listening on `127.0.0.1:33418`, `lsof`/`PYTHONPATH` resolves exclusively to `$HOME/.jaeger/releases/candidate-<CANDIDATE_SHA>` (zero imports from dirty `/Users/matthewjenkins/GitHub/JaegerAI`), and `/health` returns `{"ok": true, "sign_in_required": true}`.
2. **Auth Boundary:** Unauthenticated `GET /v1/sessions`, `GET /api/sessions`, `GET /api/cron/jobs`, and `GET /v1/droid/status` all return `HTTP 401`.
3. **Hermes iOS Fixes Verified Live (Authenticated):**
   - `GET /api/cron/jobs?profile=all` returns `1` collapsed interval routine (`minutes: 10`, `repeat.completed: 763`), NOT `764` duplicate ticks.
   - `GET /api/sessions` and `GET /api/profiles/sessions` emit `billing_base_url` and the full Hermes Swift `Codable` schema.
   - WS `model.options` exposes clean authenticated providers, 7-stop Thinking slider (`minimal`..`ultra` without `"none"`), and `can_disable_reasoning: true`.
4. **Project Presence P0 Route Mounted (Fail-Closed):**
   - Authenticated `GET /v1/presence/workouts` returns `200`, camera capture stays `false` by default, and no microphone/camera/speaker hardware is activated.
5. **Existing Hermes Coexistence:** Confirm Hermes Agent (`127.0.0.1:9120`, PID `73755`) is completely untouched and Tailscale `:8445` still proxies to `127.0.0.1:33418` with zero silent redirect to Hermes.

---

## 4. Instant Rollback Procedure (< 15 Seconds)

If any post-restart verification check fails:

```bash
cp "$HOME/.jaeger/backups/com.jenkinsrobotics.jaeger-gateway.plist.<timestamp>" \
   "$HOME/Library/LaunchAgents/com.jenkinsrobotics.jaeger-gateway.plist"
# Or repoint PYTHONPATH/WorkingDirectory directly to $HOME/.jaeger/releases/rollback-670e6c66d
launchctl bootout "gui/$(id -u)/com.jenkinsrobotics.jaeger-gateway" || true
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.jenkinsrobotics.jaeger-gateway.plist"
launchctl kickstart -k "gui/$(id -u)/com.jenkinsrobotics.jaeger-gateway"
curl -sf http://127.0.0.1:33418/health
```

If SQLite schema rollback is ever needed (note: P0 `workout_*` tables are purely additive and backwards-compatible with `670e6c66d`), stop the gateway and restore `~/.jaeger/backups/pre-reload-<timestamp>.sqlite3`.

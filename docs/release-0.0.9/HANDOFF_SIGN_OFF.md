# Jaeger AI `0.0.9` — Handoff & Sign-Off Packet

**Prepared:** 24 December 2026  
**Target Release Branch:** `0.0.9-dev` → `master` (core feature expansion **frozen**)  
**Reviewer / Sign-Off:** John Jenkins

---

## 1. Release Posture (Core Freeze + Continuously Extensible Foundation)

We are freezing core feature expansion and handing off Jaeger AI `0.0.9` as a **stable, continuously extensible personal AI foundation**:

- **Core foundation shipped & verified:** Local-first Gateway (`SQLite WAL` + `asyncio`), Nexus Workbench UI (light/dark design tokens, keyboard-accessible split panels, LSP diagnostics, review hunks, active context drawer), multi-provider cloud subscription & local Apple Silicon `oMLX` routing, official Hermes iOS app compatibility (`compat/hermes`), multi-user standard portal (`standard_*`), honest capability self-assessment (`compose_self_assessment`), and the full **modular Python workspace extension lifecycle** (`create → test → owner-approve → operate → upgrade → disable → roll back`).
- **Specialized personal workflows preserved (non-blocking):** Project Presence / P0 workout companion (`workout_session.py`, `routes_presence_workout.py`, `tools_workout.py`, `skills/workout-companion/SKILL.md`), Worldview, Mail Steward, Apple PIM, and Droid/Avatar adapters are **retained intact** as optional extensions / reference implementations — zero code discarded, zero destabilizing relocation during freeze.
- **How Jaeger grows after release:** When a user asks for a specialized workflow Jaeger doesn't have yet (e.g., exercise form coaching or Apple Fitness+ coordination), Jaeger identifies the capability gap, offers to build a modular Python extension in `<state_dir>/plugins/<id>/`, tests it in isolation, and presents it for explicit owner approval — without modifying Jaeger AI core.

---

## 2. Branch & Session Consolidation Audit (Zero Lost Work)

All active development branches and uncommitted session deliverables were audited and folded in before freeze:

| Source | Status | What Was Folded / Verified |
| :--- | :--- | :--- |
| `0.0.9-dev` (`549a74016`) | **Consolidated** | Already contains `master`, `dev`, `release/0.0.9`, and all 10 Wave 2/3, Governance, IDF Skill Retrieval, and Project Presence P0 subagent branches (`0` unmerged commits remaining). |
| Stream A (`standard_*` multi-user portal) | **Folded & Tested** | `standard_auth.py`, `standard_chats.py`, `standard_page.py`, `standard_phone.py`, `standard_portal.py` + 4 backend test suites + Nexus `standard.html` / `src/standard/` / `ChatSurface.tsx` / `standard.test.ts`. |
| Stream B (`awareness-01` self-assessment) | **Folded & Tested** | `compose_self_assessment()` in `prompt_composer.py` + `turn_runner.py` + hygiene tests. |
| Stream C (`p2-nexus-audit` workbench a11y) | **Folded & Tested** | Keyboard Tab reachability on Close Tab (`PanelGroup.tsx`) and Home/End 15%/85% splitter bounds (`SplitHandle.tsx`, `split-keyboard.ts`) + `accessibility.test.ts`. |
| Workspace Extension Lifecycle Foundation | **Built & Tested** | `workspace_extensions.py`, `tools_workspace_extensions.py`, callable `PluginContext.register_tool()`, HTTP `/v1/plugins/*` lifecycle routes, `skills/workspace-extension-builder/SKILL.md`, and full E2E test suite. |
| Standalone Website (`JaegerAI-Website` @ `8dec048`) | **Clean & Intact** | Standalone IGNITION v2 site (`main`, 0 dirty files) with 4 visual previews + 8-chapter unified flagship concept. In-repo preview synced at [docs/website/index.html](../website/index.html). |

---

## 3. Quickstart & Verification Instructions for Sign-Off

### Step 1 — Install & Start (zero in-repo runtime junk)

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI
./install.sh --profile full
./jaeger web-password        # Configure local portal login
./jaeger start               # Starts Gateway on http://127.0.0.1:33418 and serves Nexus WebUI
./jaeger doctor              # Verify packages, WebUI artifact, and live Gateway health
./jaeger status              # Check Gateway, 32 GB RAM budget, and runtime state
```

### Step 2 — Run Full Local CI Preflight

```bash
./jaeger verify ci           # Stage-0 health/lint/layering + isolated-HOME pytest + Core wheels + WebUI build/tests
./jaeger verify frontend     # Nexus TypeScript check, 324+ unit tests, boundary check, and production build
```

### Step 3 — Verify Workspace Extension Lifecycle

```bash
PYTHONDONTWRITEBYTECODE=1 ~/.jaeger/venv/bin/pytest -q \
  packages/jaeger-gateway/tests/test_workspace_extension_lifecycle.py \
  packages/jaeger-gateway/tests/test_plugin_runtime.py
```

In chat, ask Jaeger a capability-gap question (for example: *"Can you watch me work out and help me improve my form?"*) and confirm Jaeger acknowledges its underlying primitives and offers to build, test, and present a workspace extension for approval.

### Step 4 — 5-Minute Physical iPhone Check (Hermes App)

Follow the 5-step checklist in [RC1_QUALIFICATION_CHECKLIST.md](RC1_QUALIFICATION_CHECKLIST.md) (login/reconnect, model picker, single-agent tool turn, group chat, session history).

### Step 5 — Instant Rollback Procedure (If Anything Regresses)

```bash
git log --oneline -n 10
git checkout -b rollback-0.0.9 <prior-known-good-sha>
./jaeger update
./jaeger doctor && ./jaeger status
```

---

## 4. Key Links

- **Repository Overview:** [README.md](../../README.md)
- **Product Scope & Core Freeze:** [PRODUCT_SCOPE.md](PRODUCT_SCOPE.md)
- **Workspace Extension Guide:** [EXTENSION_GUIDE.md](../EXTENSION_GUIDE.md)
- **Release Plan & RC1 Checklist:** [RELEASE-PLAN-0.0.9.md](../../RELEASE-PLAN-0.0.9.md) · [RC1_QUALIFICATION_CHECKLIST.md](RC1_QUALIFICATION_CHECKLIST.md)
- **Install & Rollback Guide:** [INSTALL_AND_ROLLBACK.md](INSTALL_AND_ROLLBACK.md)
- **Known Limitations & Release Notes:** [KNOWN-LIMITATIONS.md](../../KNOWN-LIMITATIONS.md) · [RELEASE-NOTES.md](../../RELEASE-NOTES.md)
- **Web Preview (In-Repo):** [docs/website/index.html](../website/index.html)

---

## 5. Sign-Off Checklist (John)

- [ ] `./jaeger verify ci` passes cleanly on the merged `master` / `0.0.9-dev` commit.
- [ ] `./jaeger start && ./jaeger doctor` reports all green on Apple Silicon macOS.
- [ ] Nexus WebUI opens cleanly in light & dark mode with working chat, model switcher, and settings.
- [ ] Workspace extension create → test → approve → call → upgrade → disable → rollback verified.
- [ ] Physical iPhone Hermes app smoke check passes (sign-in, streaming, model switch, history).
- [ ] Approved for public `0.0.9` release tag & website update.

**Signed off by:** ___________________________  **Date:** _______________  **Commit SHA:** _______________

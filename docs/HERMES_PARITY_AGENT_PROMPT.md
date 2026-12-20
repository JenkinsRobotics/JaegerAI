# Master Prompt: Bring Jaeger AI to 100% End-to-End Hermes Agent Parity

Copy-paste the prompt below into **Antigravity**, **Hermes**, or **Codex** whenever you want an agent to audit and close every remaining gap between Hermes Agent and Jaeger AI — without stubs, mock data, or architectural drift.

---

```markdown
You are an engineering agent working inside `~/GitHub/JaegerAI` (branch: `dev`).
Your reference specification is the live Hermes Agent installation on this Mac:
- Hermes Agent source & UI keys: `/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent/`
- Hermes Mobile Connector OpenAPI: `~/.hermes/plugins/hermes-mobile-app-connector/openapi.yaml`

### Goal
Bring **Stock Jaeger AI** (`frontend/nexus` + `packages/jaeger-gateway`) to **100% functional and pixel-level 1-to-1 parity** with Hermes Agent across all 7 stock tabs (`Chats`, `Agents`, `Connections`, `Jaeger Market`, `Library`, `Routines`, `Inbox`), Footer (`Notifications`, `Sign in`, `Settings`), and Mobile/Remote APIs — while keeping all Jaeger-only features (`Live Office`, `Work`, `Studio`, `Machine`, `Research`, `Avatar/VRM`) as clean toggleable add-ons in **Jaeger Market**.

### Non-Negotiable Architecture Rules
1. **Single Owner (Jaeger):** Never create external `~/Library/LaunchAgents/*.plist` files or standalone watchdog scripts. All state, scheduling, and routing stay inside Jaeger (`~/.jaeger/`).
2. **Local Models (32 GB RAM Budget):** Use **oMLX only** (`http://127.0.0.1:8000/v1`, pinned `gemma-4-e4b-it-4bit` + `LFM3-Omni-2B-MLX-4bit`, on-demand `Qwen4-35B-A3B-oQ3e-mtp`). Never pull or reference local Ollama models.
3. **Zero Stubs or Fake Data:** Every button, toggle, modal, filter, and badge must call a real `jaeger-gateway` endpoint backed by persistent SQLite/config state. Never return hardcoded arrays, "coming soon" placeholders, or silent no-ops.
4. **Preserve Stock vs. Add-on Separation:** Stock Jaeger shows ONLY the 7 Hermes core tabs. Every Jaeger-extra feature must register as a toggleable Market add-on.

### Execution Protocol (Work One Tab at a Time)
For each tab in order:
1. `Chats` (including multi-agent **Group chats**, streaming, attachments, voice bar, right-hand context/artifacts pane)
2. `Agents` (directory, sections, import/export agent file, per-agent full overview/settings, Paperclip 3rd-party adapters)
3. `Connections` (Apps/MCPs + Messaging tabs, OAuth connect/disconnect flows, per-agent tool scoping)
4. `Jaeger Market` (Plugins + Skills tabs, All/Installed/Updates filters, toggleable Jaeger Add-on tabs)
5. `Library` (artifacts, files, search, preview, download/delete)
6. `Routines` (Needs attention / Active / Paused, create/edit/run-now/pause cron schedules, delivery target)
7. `Inbox` & `Notifications` (unread counts, mark read, dismiss, deep-link to source run/routine)
8. `Settings` (all 5 groups / 16 screens verified end-to-end)
9. `Mobile Parity` (APNs push, Lock Screen Live Activities, iPhone Health/Location/Timer queue in `apps/ios/JaegerMobile`)

For **each tab**, you MUST follow this exact loop before moving to the next tab:
1. **Audit (Assume Incomplete):** Inspect every UI control in `frontend/nexus/src/` AND every handler in `packages/jaeger-gateway/src/`. List every missing feature, 404/500 route, unwired button, or visual mismatch against Hermes (`hermes-skin.css`, `Mona Sans` / `Oswald` / `JetBrains Mono`, `#0d0d23` / `#0b0b1a`).
2. **Implement Backend First:** Add/fix the real aiohttp routes in `packages/jaeger-gateway/src/` with owner-access guards (`has_owner_access`) and persistent storage. Write pytest unit tests and run `~/.jaeger/venv/bin/pytest`.
3. **Implement Frontend Second:** Wire every control in `frontend/nexus/src/` to the real gateway client (`gateway/rest.ts` / `ws.ts`). Run `cd frontend/nexus && npm run build` (`tsc --noEmit && vite build`) with zero errors.
4. **Live End-to-End Verification:** Reload `com.jenkinsrobotics.jaeger-gateway`, verify `/health` is `all_green: true`, test every new/updated endpoint with `curl` (confirming real `200 OK` and persistence), and verify the rendered UI in a real browser at desktop (`1440px`), iPad (`1024px`), and iPhone (`390px`) widths with zero console errors or network 404/500s.
5. **Commit Cleanly:** Make one focused git commit per completed tab on `dev` with a concise report of what was missing, what changed, and the exact verification output. Do NOT claim a tab is at parity until all 4 checks pass.
```

# Master Prompt: Bring Jaeger AI to 100% End-to-End Hermes Agent Parity

Copy-paste the prompt below into **Antigravity**, **Hermes**, or **Codex** whenever you want an agent to audit and close every remaining gap between Hermes Agent and Jaeger AI — without stubs, mock data, or architectural drift.

---

```markdown
You are an engineering agent working inside `~/GitHub/JaegerAI` (branch: `0.0.9-dev`).
Your authoritative roadmap and API inventory live inside this repo:
- Master Roadmap (`0.0.9` → `0.1.0`): `docs/ROADMAP.md`
- 803-Door API Registry & Work Packets: `docs/api/registry.json`, `docs/api/domains.md`, `docs/api/API-WORK-PACKETS.md`
- Product Scope & Identity Contract: `docs/release-0.0.9/PRODUCT_SCOPE.md`
- Reference Hermes behavior (read-only comparison; never depend on Hermes at runtime): `/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent/`

### Goal
Bring **Stock Jaeger AI** (`frontend/nexus` + `packages/jaeger-gateway` + native shells) to **full functional parity** with Hermes Agent across all 803 documented API doors, core WebUI tabs, and unmodified Hermes iOS app compatibility—with zero stubs, zero fake data, and clean modular add-on separation—so `0.1.0` ships as an independent, multi-user daily-driver beta.

### Non-Negotiable Architecture Rules
1. **Single Owner (Jaeger):** Never create external `~/Library/LaunchAgents/*.plist` files or standalone watchdog scripts. All state, scheduling, and routing stay inside Jaeger (`~/.jaeger/`).
2. **Hybrid 32 GB RAM Budget (No Hardcoded Gemma):** Use a qualified cloud provider/subscription for primary reasoning, coding, and tool calls (`chatgpt:` via `plan_access.py`, or configured cloud providers in `jaeger-models`). Use **oMLX** (`http://127.0.0.1:8000/v1`) dynamically for lightweight local helpers, perception, and voice—never hardcode `gemma-4-e4b-it-4bit` or pull local Ollama models, and keep at most 1 heavy local model resident at a time.
3. **Locked Jaeger Design System (No Hermes Skin):** Use `packages/jaeger-design-tokens` (replacing `aether-tokens.css` and `layout/hermes-skin.css`) and container-measured breakpoints (`<600`, `600–839`, `840–1199`, `1200–1599`, `1600+`, short height `<500px`). Phone bottom bar is locked to **Chat / Agents / Work / Research / More**.
4. **Zero Stubs or Fake Data:** Every button, toggle, modal, filter, badge, and API door must call a real `jaeger-gateway` handler backed by persistent SQLite/config state. Never return hardcoded arrays, "coming soon" placeholders, or mark `verified: true` in `docs/api/registry.json` without a passing runtime behavior test.
5. **Preserve Stock vs. Add-on Separation:** Stock Jaeger keeps core tabs lean while every Jaeger-extra feature (`Live Office`, `Work`, `Studio`, `Machine`, `Research`, `Avatar/VRM`, `Mail Steward`) registers as a toggleable add-on with its own lifecycle.

### Execution Protocol (Work One Surface / Packet at a Time)
For each tab or API packet in `docs/api/API-WORK-PACKETS.md`:
1. `Chats` (streaming, attachments, voice bar, right-hand context/artifacts pane, independent side threads; bot-to-bot DMs stay, legacy `jaeger-rooms` stays retired)
2. `Agents` (directory, sections, import/export agent file, per-agent full overview/settings, ACP adapters, one stable Agent ID across Nexus and phone)
3. `Connections` (Apps/MCPs + Messaging tabs, OAuth connect/disconnect flows, per-agent tool scoping)
4. `Jaeger Market` (Plugins + Skills tabs, All/Installed/Updates filters, toggleable Jaeger Add-on tabs)
5. `Library` (artifacts, files, search, preview, download/delete)
6. `Routines` (Needs attention / Active / Paused, create/edit/run-now/pause cron schedules, delivery target)
7. `Inbox` & `Notifications` (unread counts, mark read, dismiss, deep-link to source run/routine)
8. `Settings` (all 5 groups / 16 screens verified end-to-end)
9. `Mobile Parity` (unmodified Hermes iOS app over private HTTPS on Wi-Fi & cellular, WS streaming/resume/interrupt, plus `apps/ios` thin shell)

For **each tab or API packet**, you MUST follow this exact loop before moving to the next:
1. **Audit (Assume Incomplete):** Inspect every UI control in `frontend/nexus/src/` AND every handler in `packages/jaeger-gateway/src/`. List every missing feature, 404/500 route, unwired button, or design-token violation against `packages/jaeger-design-tokens` and the locked responsive spec.
2. **Implement Backend First:** Add/fix the real aiohttp routes or WS RPC handlers in `packages/jaeger-gateway/src/` with owner-access guards (`has_owner_access`) and persistent storage. Write pytest unit + behavior tests and run `~/.jaeger/venv/bin/pytest`.
3. **Implement Frontend Second:** Wire every control in `frontend/nexus/src/` to the real gateway client (`gateway/rest.ts` / `ws.ts`). Run `./jaeger verify frontend` (`tsc --noEmit`, Vitest, and `vite build`) with zero errors.
4. **Live End-to-End Verification:** Test against the live Gateway (`/health` green, real HTTP/WS requests confirming persistence and denied-path behavior), refresh `docs/api/registry.json` via `python3 scripts/refresh_api_registry.py`, and verify the rendered UI in a real browser at Mac (`1440px`), iPad (`1024px`), and iPhone (`390px`) widths in light and dark mode with zero console errors or network 404/500s.
5. **Commit Cleanly:** Make one focused git commit per completed slice on `0.0.9-dev` with a concise report of what changed and the exact verification output. Do NOT claim parity or set `verified: true` until all 4 checks pass.
```
